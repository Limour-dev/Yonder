"""Shared authenticated operations, independent of JSON or encrypted transport."""
import asyncio
from dataclasses import dataclass
import shutil
import os
from io import BytesIO
from tempfile import TemporaryFile
from collections import Counter
from .kernel import Call
from .store import utc_now
from .common import epoch_ms
from cryptography.exceptions import InvalidTag

from . import access, codes, originals, rpc
from .channels import Channels
from .domains import OPERATIONS
from .identity import KEY_CHANGES, verify_request
from .limits import Buckets, client_address
from .parameters import STREAM_CHUNK_BYTES
from .sessions import ReadSessions
from .store import Problem, connect


@dataclass(frozen=True)
class Member:
    handle: str
    key: str = ''
    token: str | None = None


def preflight(directory, member, action, data):
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        now = epoch_ms(utc_now())
        actor, credential, registered = access.authenticate(db, access.fingerprint(member.handle), action, data, now)
        call = Call(db, actor, credential, registered, {}, now, action, data, member.key)
        access.authorize(call)
        if not db.execute('SELECT 1 FROM events WHERE actor=? AND action=? AND request_key=?',
                          (actor, codes.ACTION[action], member.key)).fetchone():
            access.check_write(call)
        # Retention can change until the transaction commits. Only an immutable
        # non-DM audience is safe to spool on disk. A live reply may have no main row.
        private = action == 'dm'
        if action == 'send':
            if 'room_id' in data:
                room = int(data['room_id'], 16)
                known = db.execute('SELECT kind FROM rooms WHERE id=?', (room,)).fetchone()
            else:
                mid = int(data['reply_to_id'], 16)
                known = db.execute('SELECT r.kind FROM messages m JOIN rooms r ON r.id=m.room_id WHERE m.message_id=?',
                                   (mid,)).fetchone()
            private = not known or known[0] == 1
        return actor, private


async def signature(auth, nonce, action, data, key):
    try:
        handle = await asyncio.to_thread(verify_request, auth, nonce, action, data, key)
    except ValueError:
        raise Problem('unauthorized', 'expected signed member request', 401) from None
    return Member(handle, key)


class Endpoints:
    def __init__(self, waits, receiver, *, https_proxy, outcome, directory, guest_read):
        self.outcome = outcome
        self.directory = directory
        self.guest_read = guest_read
        self.https_proxy = str(https_proxy) if https_proxy is not None else None
        self.waits = waits
        self.receiver = receiver
        self.challenges = rpc.Challenges()
        self.sessions = ReadSessions(waits.notify)
        self.challenge_limits = Buckets(128, 32)
        self.request_limits = Buckets(256, 64)
        self.read_limits = Buckets(64, 16)
        self.write_limits = Buckets(32, 4)
        self.streams = Channels(self.outcome, waits.limit)
        self.guest_limits = Buckets(24, 8)
        self.uploads = Counter()
        self.reserved = 0

    def source(self, request):
        peer = request.client.host if request.client else ''
        trusted = peer == self.https_proxy
        return client_address(peer, request.headers, trusted), trusted

    async def upload(self, action, request, data, member, stream, decryptor=None):
        field = OPERATIONS[action].upload
        digest = data[field]
        actor, private = await asyncio.to_thread(preflight, self.directory, member, action, data)
        # One worker and several buffers per stream. Keep workers available for
        # authentication and reads, and leave slots for other members.
        slots = max(2, min(32, (os.process_cpu_count() or 1) + 4) // 2)
        if self.uploads[actor] >= max(1, slots // 2) or self.uploads.total() >= slots:
            raise Problem('busy', 'retry after current uploads', 429)
        request.state.claim(8 * STREAM_CHUNK_BYTES)
        self.uploads[actor] += 1
        cost = size = 0
        try:
            with (BytesIO() if private else TemporaryFile(dir=self.directory)) as file:
                paragraphs = 0
                async for block in stream:
                    if decryptor is not None:
                        block = decryptor.update(block)
                    size += len(block)
                    if private:
                        request.state.claim(len(block))
                        file.write(block)
                        continue
                    if action in ('publish-article', 'write-draft'):
                        paragraphs += block.count(b'\n') + block.count(b'\r')
                    # Existing temp bytes are already charged to free disk. Allow
                    # SQLite pages for the body, paragraph rows and WAL checkpoint.
                    pages = (size + 4095) // 4096 + (paragraphs + 63) // 64
                    required = pages * (4096 + 4120) + len(block)
                    if required + self.reserved - cost > shutil.disk_usage(self.directory).free:
                        raise Problem('resource_unavailable', 'insufficient storage', 503)
                    self.reserved += required - cost
                    cost = required
                    await asyncio.to_thread(file.write, block)
                if decryptor is not None:
                    try:
                        file.write(decryptor.finalize())
                    except InvalidTag:
                        raise Problem('invalid_original', 'check encrypted original') from None
                if not size:
                    raise Problem(*originals.INVALID)
                data[field] = originals.Upload(file, size, digest)
                # Cancellation cannot close a file still being read by SQLite's worker.
                task = asyncio.create_task(self.member_post(action, request, data, member))
                try:
                    return await asyncio.shield(task)
                finally:
                    await task
        finally:
            self.uploads[actor] -= 1
            if not self.uploads[actor]:
                del self.uploads[actor]
            self.reserved -= cost


    async def member_post(self, action, request, data, member, *, source=None):
        if action in KEY_CHANGES:
            del data['candidate_proof']  # Never persist or hash randomized signatures.
        issue = data.pop('read_session', False)
        if issue and (member.token or self.receiver is not None or source):
            raise Problem('invalid_fields', 'request a session on a signed JSON read')
        handle = member.handle
        budget = self.read_limits if OPERATIONS[action].readable else self.write_limits
        if action == 'relay':
            status, result = await self.streams.admit(handle, data, member.key)
            if status != 200:
                raise Problem(result['error'], result.get('hint'), status)
            return result
        elif not budget.allow(handle):
            raise Problem('rate_limited', 'retry later', 429)
        elif source:
            return await self.outcome(handle, action, data, '', source=source)
        elif action == 'progress':
            result = await self.outcome(handle, action, data, member.key)
            self.waits.notify({('progress', int(data['room_id'], 16))})
            return result
        elif action == 'wait':

            def check_session():
                if member.token and self.sessions.resolve(member.token) != handle:
                    raise Problem('invalid_token', 'sign a fresh read', 401)

            async def snapshot():
                check_session()
                reply = await self.outcome(handle, action, data, member.key)
                check_session()
                return reply

            result = await self.waits.poll(request, data, snapshot, token=member.token,
                                           lifetime=self.sessions.remaining(member.token) if member.token else None)
            check_session()
        else:
            result = await self.outcome(handle, action, data, member.key)
        if issue:
            result = result | self.sessions.issue(handle)
        return result
