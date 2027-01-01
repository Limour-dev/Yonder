"""Shared authenticated operations, independent of JSON or encrypted transport."""

import asyncio
from collections import Counter
from dataclasses import dataclass, replace
from io import BytesIO
import os
import shutil
from tempfile import TemporaryFile

from cryptography.exceptions import InvalidTag

from . import access, mailbox, originals, rpc
from .channels import Channels
from .common import epoch_ms
from .domains import Access, Invocation
from .identity import verify_request
from .kernel import Call
from .limits import Buckets, client_address
from .parameters import STREAM_CHUNK_BYTES
from .service import Intent
from .sessions import ReadSessions
from .store import Problem, utc_now


@dataclass(frozen=True)
class Member:
    handle: str
    key: str = ''
    token: str | None = None


def preflight(reader, intent: Intent):
    """Check upload admission only. The write must authenticate again after streaming."""
    with reader() as db:
        mailbox.snapshot(db)
        now = epoch_ms(utc_now())
        actor, credential, registered = access.authenticate(db, access.fingerprint(intent.handle), intent.action, now)
        guild = dict(db.execute('SELECT * FROM setting').fetchone())
        call = Call(db, actor, credential, registered, guild, now, intent.action, intent.prepare(), intent.key)
        access.authorize(call)
        if mailbox.receipt(db, call.receipt_scope) is None:
            access.check_activity(call)
        return actor, mailbox.private_upload(db, intent.action, intent.data)


async def signature(auth, nonce, action, data, key):
    try:
        handle = await asyncio.to_thread(verify_request, auth, nonce, action, data, key)
    except ValueError:
        raise Problem('unauthorized', 'expected signed member request', 401) from None
    return Member(handle, key)


class Endpoints:
    def __init__(self, waits, receiver, *, https_proxy, outcome, directory, guest_read, reader):
        self.reader = reader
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
        intent = Intent(member.handle, action, data, member.key)
        actor, private = await asyncio.to_thread(preflight, self.reader, intent)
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
                upload = originals.Upload(file, size)
                # Cancellation cannot close a file still being read by SQLite's worker.
                task = asyncio.create_task(self._write(replace(intent, upload=upload)))
                try:
                    return await asyncio.shield(task)
                finally:
                    await task
        finally:
            self.uploads[actor] -= 1
            if not self.uploads[actor]:
                del self.uploads[actor]
            self.reserved -= cost

    async def call(self, invocation: Invocation, request, data, member):
        action, op = invocation.action, invocation.operation
        if op.readable:
            return await self._read(action, request, data, member)
        if op.writing:
            return await self._write(Intent(member.handle, action, data, member.key))
        if op.access is Access.SIGNAL:
            return await self._signal(action, request, data, member)
        if op.access is Access.RELAY:
            return await self.streams.admit(member.handle, data, member.key)
        raise AssertionError(op.access)

    async def _write(self, intent):
        self.write_limits.require(intent.handle)
        if 'candidate_proof' in intent.data:
            # Keep the signed input intact and randomized proofs out of the receipt hash.
            data = intent.data.copy()
            del data['candidate_proof']
            intent = replace(intent, data=data)
        return await self.outcome(intent)

    async def download(self, action, data, member):
        self.read_limits.require(member.handle)
        return await self.outcome(Intent(member.handle, action, data.query, source=data.source))

    async def _read(self, action, request, data, member):
        issue = 'read_session' in data
        if issue:
            if member.token or self.receiver is not None:
                raise Problem('invalid_fields', 'request a session on a signed JSON read')
            data = data.copy()
            del data['read_session']
        self.read_limits.require(member.handle)
        intent = Intent(member.handle, action, data, member.key)
        if intent.operation.access is Access.WAIT:
            result = await self._wait(intent, request, member.token)
        else:
            result = await self.outcome(intent)
        return result | self.sessions.issue(member.handle) if issue else result

    async def _signal(self, action, request, data, member):
        self.write_limits.require(member.handle)
        intent = Intent(member.handle, action, data, member.key)

        async def authorize(live=None):
            return await self.outcome(intent, live=live)

        return await self.waits.signal(request, action, data, authorize)

    async def _wait(self, intent, request, token):
        def check_session():
            if token and self.sessions.resolve(token) != intent.handle:
                raise Problem('invalid_token', 'sign a fresh read', 401)

        async def snapshot():
            check_session()
            reply = await self.outcome(intent)
            check_session()
            return reply

        lifetime = self.sessions.remaining(token) if token else None
        result = await self.waits.poll(request, intent.data, snapshot, token=token, lifetime=lifetime)
        check_session()  # Poll cleanup can yield after the final snapshot.
        return result
