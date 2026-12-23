"""Shared authenticated operations, independent of JSON or encrypted transport."""
import asyncio
from dataclasses import dataclass
import shutil
from tempfile import TemporaryFile

from cryptography.exceptions import InvalidTag
from pydantic import ValidationError

from . import access, contract, originals, rpc
from .channels import Channels
from .common import WRITES, original_field
from .identity import KEY_CHANGES, verify_request
from .limits import Buckets, client_address
from .sessions import ReadSessions
from .store import Problem, connect


@dataclass(frozen=True)
class Member:
    handle: str
    key: str = ''
    token: str | None = None


def active(directory, handle):
    with connect(directory, readonly=True) as db:
        access.authenticate(db, access.fingerprint(handle), 'me', {}, None)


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
        self.sessions = ReadSessions()
        self.challenge_limits = Buckets(128, 32)
        self.request_limits = Buckets(256, 64)
        self.read_limits = Buckets(64, 16)
        self.write_limits = Buckets(32, 4)
        self.streams = Channels(self.outcome)
        self.guest_limits = Buckets(24, 8)
        self.uploads = set()
        self.reserved = 0

    def source(self, request):
        peer = request.client.host if request.client else ''
        trusted = peer == self.https_proxy
        return client_address(peer, request.headers, trusted), trusted

    async def upload(self, action, request, data, member, decryptor=None):
        field = original_field(action)
        digest = data.get(field)
        try:
            contract.adapter(contract.Digest).validate_python(digest)
        except ValidationError:
            raise Problem('invalid_fields', 'supply SHA256 for the original') from None
        size = int(request.headers['Content-Length'])
        if not size:
            raise Problem(*originals.INVALID)
        if member.handle in self.uploads or len(self.uploads) >= 2:
            raise Problem('busy', 'retry after current upload', 429)
        # Temporary file, database, WAL, paragraph index and checkpoint headroom.
        cost = size * 6
        if self.reserved + cost > shutil.disk_usage(self.directory).free:
            raise Problem('resource_unavailable', 'insufficient storage', 503)
        self.uploads.add(member.handle)
        self.reserved += cost
        try:
            with TemporaryFile(dir=self.directory) as file:
                received = 0
                async with asyncio.timeout(30 + size / 16384):
                    async for block in request.stream():
                        received += len(block)
                        if received > size:
                            raise Problem('invalid_size', 'check Content-Length')
                        if decryptor is not None:
                            block = decryptor.update(block)
                        await asyncio.to_thread(file.write, block)
                if decryptor is not None:
                    try:
                        file.write(decryptor.finalize())
                    except InvalidTag:
                        raise Problem('invalid_original', 'check encrypted original') from None
                if received != size:
                    raise Problem('invalid_size', 'incomplete original')
                data[field] = originals.Upload(file, size, digest)
                # Cancellation cannot close a file still being read by SQLite's worker.
                task = asyncio.create_task(self.member_post(action, request, data, member))
                try:
                    return await asyncio.shield(task)
                finally:
                    await task
        finally:
            self.uploads.remove(member.handle)
            self.reserved -= cost


    async def member_post(self, action, request, data, member, *, source=None):
        if action in KEY_CHANGES:
            del data['candidate_proof']  # Never persist or hash randomized signatures.
        issue = data.pop('read_session', False)
        if issue and (member.token or self.receiver is not None or source):
            raise Problem('invalid_fields', 'request a session on a signed JSON read')
        handle = member.handle
        budget = self.write_limits if action in WRITES else self.read_limits
        if action == 'relay':
            status, result = await self.streams.admit(handle, data, member.key)
            if status != 200:
                error = contract.Error.model_validate(result)
                raise Problem(error.error, error.hint, status)
            return result
        elif not budget.allow(handle):
            raise Problem('rate_limited', 'retry later', 429)
        elif source:
            return await self.outcome(handle, action, data, '', source=source)
        elif action == 'wait':
            def check_session():
                if member.token and self.sessions.resolve(member.token) != handle:
                    raise Problem('invalid_token', 'sign a fresh read', 401)

            async def snapshot():
                check_session()
                reply = await self.outcome(handle, action, data, member.key)
                check_session()
                return reply

            result = await self.waits.poll(request, data, snapshot)
            check_session()
        else:
            result = await self.outcome(handle, action, data, member.key)
        if issue:
            result = result | self.sessions.issue(handle)
            self.waits.notify()
        return result
