"""Bounded, process-local continuation for one explicit DM upload or download."""
from base64 import b64decode, b64encode
from contextlib import contextmanager, suppress
from hashlib import sha256
import os
from pathlib import Path
import secrets
import stat
import sys
from time import monotonic, sleep

from .common import RELAY_BLOCK, RELAY_KEY
from .transport import TransportError, encrypted_request, request


def command(commands):
    parser = commands.add_parser('relay', help='one-time private file transfer (server readable)',
                                 description='put/list ROOM or take/revoke TRANSFER; automatic in-process resume only')
    parser.add_argument('operation', choices=('list', 'put', 'take', 'revoke'))
    parser.add_argument('target', metavar='ROOM_OR_TRANSFER')
    parser.add_argument('--file', help='put: authorized local regular file')
    parser.add_argument('--out', help='take: new private file; never overwrite or follow links')


class Refused(Exception):
    def __init__(self, status, result):
        self.reply = status, result


def ensure(condition, hint='invalid relay response, offset or checksum'):
    if not condition:
        raise Refused(400, dict(error='relay_failed', hint=hint))


@contextmanager
def local_file(value, output):
    # Pin each directory, not just the leaf. Do not fall back to unsafe opens.
    ensure(os.name == 'posix' and hasattr(os, 'O_NOFOLLOW'), 'relay files require POSIX no-follow support')
    # Path normalizes away a trailing slash or '/.'; neither names a file.
    ensure(os.path.basename(value) not in ('', '.', '..'), 'expected a local file path')
    path = Path(value)
    flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY
    parent = os.open(path.anchor or '.', flags)
    try:
        for component in path.parent.parts[bool(path.anchor):]:
            child = os.open(component, flags, dir_fd=parent)
            os.close(parent)
            parent = child
        mode = os.O_RDWR | os.O_EXCL | os.O_CREAT if output else os.O_RDONLY | os.O_NONBLOCK
        fd = os.open(path.name, mode | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        original = os.fstat(fd)

        def unchanged():
            current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            return os.path.samestat(original, current) and (output or
                (current.st_size, current.st_mtime_ns, current.st_ctime_ns) ==
                (original.st_size, original.st_mtime_ns, original.st_ctime_ns))

        try:
            with os.fdopen(fd, 'r+b' if output else 'rb', buffering=0) as stream:
                ensure(stat.S_ISREG(original.st_mode), 'expected a regular file')
                yield stream, original.st_size, unchanged
                ensure(unchanged(), 'local file changed')
        except BaseException:
            if output:
                with suppress(FileNotFoundError):
                    if unchanged():
                        os.unlink(path.name, dir_fd=parent)
            raise
    finally:
        os.close(parent)


def verify_output(dest, size, expected):
    # Read the pinned file, not the path or just the bytes received over the wire.
    dest.seek(0)
    digest, count = sha256(), 0
    while block := dest.read(65536):
        count += len(block)
        ensure(count <= size, 'local file changed')
        digest.update(block)
    ensure(count == size and digest.hexdigest() == expected, 'local file changed')


class Session:
    def __init__(self, exchange):
        self.exchange = exchange
        self.deadline = monotonic() + 300
        self.offset = self.recoveries = 0
        self.binding = {}

    def progress(self, state):
        if sys.stderr.isatty():
            print(f'relay: {state} ({self.offset} bytes)', file=sys.stderr)

    def call(self, operation, **values):
        data = dict(operation=operation, **self.binding, **values)
        deadline = min(self.deadline, monotonic() + 25)
        for delay in (0, .25, .5, 1, 2, 3, 4, 4):
            if delay:
                self.progress('reconnecting')
                sleep(min(delay, max(0, deadline - monotonic())))
            remaining = deadline - monotonic()
            if remaining <= 0:
                break
            try:
                status, result = self.exchange(data, min(5, remaining))
            except (TransportError, TimeoutError) as err:
                if isinstance(err, TransportError) and not (err.transient or err.offline):
                    raise
                if operation == 'push':
                    # An accepted block with a lost receipt costs only a probe, not another upload.
                    data = dict(data, operation='probe')
                    data.pop('block', None)
                continue
            if status == 429 and result.get('error') == 'rate_limited':
                continue
            if status != 200:
                raise Refused(status, result)
            if delay:
                self.recoveries += 1
                self.progress('reconnected')
            ensure(monotonic() < self.deadline, 'relay time limit reached')
            return result
        raise Refused(408, dict(error='relay_timeout', hint='connection lost; outcome unknown, do not reclaim'))

    def pause(self):
        self.progress('waiting for peer')
        sleep(.4)

    def put(self, room, source, size, unchanged):
        listing = self.call('list', room_id=room)
        secret = secrets.token_hex(32)
        info = self.call('create', room_id=room, size=size, secret=secret, boot=listing['boot'],
                         issued=listing['issued'], peer_id=listing['peer_id'])
        self.binding = dict(transfer=info['transfer'], secret=secret)
        ensure(info['received'] == 0 and info['size'] == size and info['recipient'] == listing['peer_id'])
        digest = sha256()
        full = False
        while self.offset < size:
            block = source.read(min(RELAY_BLOCK, size - self.offset))
            ensure(block and unchanged(), 'source changed')
            check = sha256(block).hexdigest()
            op = 'probe' if full else 'push'
            while True:
                ensure(unchanged(), 'source changed')
                payload = dict(block=b64encode(block).decode()) if op == 'push' else {}
                result = self.call(op, offset=self.offset, block_hash=check, **payload)
                if result['received'] == self.offset + len(block):
                    full = result.get('full', False)
                    break
                ensure(result['received'] == self.offset)
                op = 'probe' if result.get('wait') else 'push'
                if op == 'probe':
                    self.pause()
            digest.update(block)
            self.offset += len(block)
            self.deadline = monotonic() + 300
            self.progress('uploaded')
        ensure(unchanged() and not source.read(1), 'source changed')
        result = self.call('finish', file_hash=digest.hexdigest())
        ensure(result['uploaded'] and result['received'] == size)
        return result

    def take(self, transfer, dest, unchanged):
        self.binding = dict(transfer=transfer, secret=secrets.token_hex(32))
        info = self.call('claim')
        size = info['size']
        ensure(info['transfer'] == transfer and type(size) is int and 0 <= size)
        digest = sha256()
        while True:
            result = self.call('pull', offset=self.offset)
            ensure(result['offset'] == self.offset and unchanged())
            if result.get('wait'):
                self.pause()
                continue
            if 'file_hash' in result:
                expected = digest.hexdigest()
                ensure(self.offset == size and result['file_hash'] == expected)
                os.fsync(dest.fileno())
                verify_output(dest, size, expected)
                ensure(self.call('complete', file_hash=expected)['complete'])
                self.binding.clear()  # A confirmed download can no longer be aborted.
                # Waiting for the receipt can include a prolonged reconnect.
                verify_output(dest, size, expected)
                return dict(transfer=transfer, size=size, complete=True)
            block = b64decode(result['block'], validate=True)
            ensure(block and len(block) == min(RELAY_BLOCK, size - self.offset) and
                   sha256(block).hexdigest() == result['block_hash'])
            ensure(dest.write(block) == len(block), 'short local write')
            digest.update(block)
            self.offset += len(block)
            self.deadline = monotonic() + 300
            self.progress('downloaded')

    def run(self, data):
        op = data['operation']
        ensure((data['file'] is not None) == (op == 'put') and (data['out'] is not None) == (op == 'take'),
               'use put ROOM --file PATH, list ROOM, take NUMBER --out NEW or revoke NUMBER')
        if op == 'list':
            result = self.call(op, room_id=data['room_id'])
            return dict(items=result['items'], peer_id=result['peer_id'])
        if op == 'revoke':
            return self.call(op, transfer=data['target'])
        try:
            if op == 'put':
                with local_file(data['file'], False) as args:
                    result = self.put(data['room_id'], *args)
            else:
                with local_file(data['out'], True) as (dest, _, unchanged):
                    result = self.take(data['target'], dest, unchanged)
        except (ValueError, OSError, Refused, KeyError, TypeError, KeyboardInterrupt) as err:
            if (self.binding and not isinstance(err, TransportError) and monotonic() < self.deadline and
                    (not isinstance(err, Refused) or err.reply[1].get('error') == 'relay_failed')):
                with suppress(ValueError, OSError):
                    self.exchange(dict(operation='abort', **self.binding), 1)
            raise
        return result | dict(recoveries=self.recoveries)


def run(member, port, origin, public, data):
    def exchange(payload, timeout):
        if public:
            return encrypted_request(origin, public, member, 'relay', payload, RELAY_KEY, timeout=timeout)
        return request(port, member, 'relay', payload, RELAY_KEY, origin, timeout=timeout)

    try:
        return 200, Session(exchange).run(data)
    except Refused as err:
        return err.reply
    except TransportError as err:
        return 1, dict(error='relay_transport', reason=err.reason, hint='check connection and trust; do not reclaim')
    except (ValueError, OSError, KeyError, TypeError) as err:
        return 1, dict(error='relay_failed', reason=type(err).__name__,
                       hint='check regular file, new target, no links and server response; do not reclaim')
