"""Verified continuation from a private local prefix of a live transfer."""
from base64 import b64decode, b64encode
from contextlib import closing, contextmanager, suppress
from hashlib import sha256
import os
from pathlib import Path
import secrets
import stat
import sys
import ssl
from time import monotonic, sleep

from . import brief
from .common import RELAY_BLOCK, RELAY_KEY, hex_id
from .transport import RelayLink, TransportError, encrypted_request, request


def command(commands, *, skill=False):
    parser = commands.add_parser('relay', help='temporary file transfer between members (server readable)')
    ops = parser.add_subparsers(dest='operation', required=True)
    listing = ops.add_parser('list', help='files to and from me')
    put = ops.add_parser('put', help='send to a member; no conversation needed')
    put.add_argument('member_id')
    put.add_argument('--file', required=True, help='authorized local regular file')
    take = ops.add_parser('take', help='receive or resume a transfer')
    revoke = ops.add_parser('revoke', help='stop sending, even during download')
    if skill:
        listing.add_argument('guild_id')
        for page in (take, revoke):
            page.add_argument('parcel_id')
    else:
        take.add_argument('transfer')
        revoke.add_argument('transfer')
    dest = take.add_mutually_exclusive_group(required=True)
    dest.add_argument('--out', help='new private file; never overwrite or follow links')
    dest.add_argument('--resume', help='continue from this private, incomplete output file')
    dest.add_argument('--stream', action='store_true', help='pipe verified blocks to stdout; receipt on stderr')


class Refused(Exception):
    def __init__(self, status, result):
        self.reply = status, result


def ensure(condition, hint='invalid relay response, offset or checksum'):
    if not condition:
        raise Refused(400, dict(error='relay_failed', hint=hint))


@contextmanager
def local_file(value, output, *, resume=False):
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
        if resume:
            mode = os.O_RDWR | os.O_APPEND | os.O_NONBLOCK
        fd = os.open(path.name, mode | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        original = os.fstat(fd)

        def unchanged():
            current = os.stat(path.name, dir_fd=parent, follow_symlinks=False)
            return os.path.samestat(original, current) and (output or
                (current.st_size, current.st_mtime_ns, current.st_ctime_ns) ==
                (original.st_size, original.st_mtime_ns, original.st_ctime_ns))

        with os.fdopen(fd, 'r+b' if output else 'rb', buffering=0) as stream:
            ensure(stat.S_ISREG(original.st_mode), 'expected a regular file')
            if output:
                import fcntl
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                ensure(original.st_nlink == 1 and original.st_uid == os.geteuid() and
                       not original.st_mode & 0o077, 'expected a private output file')
            yield stream, original.st_size, unchanged
            ensure(unchanged(), 'local file changed')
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
        self.wait_offset = None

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
        raise Refused(408, dict(error='relay_timeout', hint='connection lost; outcome unknown, check the manifest and resume incomplete files with --resume'))

    def pause(self):
        self.progress('waiting for peer')
        if self.offset != self.wait_offset:
            self.wait_offset, self.delay = self.offset, .01
        sleep(self.delay)
        self.delay = min(.4, self.delay * 2)

    def put(self, peer, source, size, unchanged):
        stamp = self.call('prepare')
        secret = secrets.token_hex(32)
        info = self.call('create', peer_id=peer, size=size, secret=secret, boot=stamp['boot'], issued=stamp['issued'])
        self.binding = dict(transfer=info['transfer'], secret=secret)
        ensure(info['received'] == 0 and info['size'] == size and info['recipient'] == peer)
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

    def take(self, transfer, dest, unchanged=None):
        self.binding = dict(transfer=transfer, secret=secrets.token_hex(32))
        digest = sha256()
        if unchanged:
            while block := dest.read(RELAY_BLOCK):
                self.offset += len(block)
                digest.update(block)
        info = self.call('claim', offset=self.offset, prefix_hash=digest.hexdigest())
        size = info['size']
        ensure(info['transfer'] == transfer and type(size) is int and self.offset <= size)
        while True:
            result = self.call('pull', offset=self.offset)
            ensure(result['offset'] == self.offset and (not unchanged or unchanged()))
            if result.get('wait'):
                self.pause()
                continue
            if 'file_hash' in result:
                expected = digest.hexdigest()
                ensure(self.offset == size and result['file_hash'] == expected)
                if unchanged:
                    os.fsync(dest.fileno())
                    verify_output(dest, size, expected)
                ensure(self.call('complete', file_hash=expected)['complete'])
                self.binding.clear()  # A confirmed download can no longer be aborted.
                if unchanged:  # Waiting for the receipt can include a prolonged reconnect.
                    verify_output(dest, size, expected)
                return dict(transfer=transfer, size=size, complete=True)
            block = b64decode(result['block'], validate=True)
            ensure(block and len(block) == min(RELAY_BLOCK, size - self.offset) and
                   sha256(block).hexdigest() == result['block_hash'])
            ensure(dest.write(block) == len(block), 'short local write')
            if unchanged:
                os.fsync(dest.fileno())  # A subsequent pull frees this block at the node.
            else:
                dest.flush()
            digest.update(block)
            self.offset += len(block)
            self.deadline = monotonic() + 300
            self.progress('downloaded')

    def run(self, data):
        op = data['operation']
        if op == 'list':
            return dict(items=self.call(op)['items'])
        if op == 'revoke':
            return self.call(op, transfer=data['transfer'])
        try:
            if op == 'put':
                with local_file(data['file'], False) as args:
                    result = self.put(data['member_id'], *args)
            elif data['stream']:
                ensure(not sys.stdout.isatty(), 'pipe --stream to a trusted reader, not a terminal')
                result = self.take(data['transfer'], sys.stdout.buffer)
            else:
                resume = data.get('resume')
                with local_file(resume or data['out'], True, resume=bool(resume)) as (dest, _, unchanged):
                    result = self.take(data['transfer'], dest, unchanged)
        except (ValueError, OSError, Refused, KeyError, TypeError, KeyboardInterrupt) as err:
            if (op == 'put' and self.binding and not isinstance(err, TransportError) and monotonic() < self.deadline and
                    (not isinstance(err, Refused) or err.reply[1].get('error') == 'relay_failed')):
                with suppress(ValueError, OSError):
                    self.exchange(dict(operation='abort', **self.binding), 1)
            raise
        return result | dict(recoveries=self.recoveries)


def parcel_id(token):
    # Relay handles are 128-bit, ephemeral and not credentials. Resolve against
    # the live authorized manifest, never an address supplied as a filename.
    return hex_id((int.from_bytes(sha256(token.encode()).digest()[:8]) >> 1) or 1)


def parcels(member, connection, origin, data):
    data = data.copy()
    if ref := data.pop('parcel_id', None):
        status, listing = run(member, *connection, dict(operation='list'))
        if status != 200:
            return status, listing
        matches = [row for row in listing['items'] if parcel_id(row['transfer']) == ref]
        if len(matches) != 1:
            return 404, dict(error='relay_gone', hint='文件已不在收发清单中，不能再次领取。')
        if data['operation'] == 'inspect':
            return 200, metadata(matches[0]) | dict(node_id=hex_id(origin[0]), guild_id=hex_id(origin[1]))
        data['transfer'] = matches[0]['transfer']
    status, result = run(member, *connection, data)
    if status != 200:
        return status, result
    rows = result.get('items', [result])
    return status, brief.References(origin).shorten(dict(operation=data['operation'], items=[metadata(r) for r in rows]))


def metadata(row):
    info = {k: row[k] for k in ('size', 'claimed', 'uploaded', 'complete', 'expires_at') if k in row}
    for key in ('sender', 'recipient'):
        if key in row:
            info[key + '_id'] = row[key]
    if 'transfer' in row:
        info['parcel_id'] = parcel_id(row['transfer'])
    return info


def run(member, port, origin, public, data):
    if data['operation'] in ('put', 'take') and not getattr(ssl, 'HAS_PSK', False):
        return 1, dict(error='tls_psk_unavailable', hint='use Python 3.13+ with TLS 1.3 PSK support')

    def exchange(payload, timeout):
        if public:
            return encrypted_request(origin, public, member, 'relay', payload, RELAY_KEY, timeout=timeout)
        return request(port, member, 'relay', payload, RELAY_KEY, origin, timeout=timeout)

    try:
        with closing(RelayLink(exchange, origin, port, bool(public))) as link:
            return 200, Session(link).run(data)
    except Refused as err:
        return err.reply
    except TransportError as err:
        return 1, dict(error='relay_transport', reason=err.reason, hint='check connection and trust; use --resume for private partial files')
    except (ValueError, OSError, KeyError, TypeError) as err:
        return 1, dict(error='relay_failed', reason=type(err).__name__,
                       hint='check regular file, new target, no links and server response; use --resume for private partial files')
