"""Replay only fenced mail or durable writes, with the original identity, data and key."""
from codecs import getincrementaldecoder
from secrets import randbits
from tempfile import TemporaryFile
from time import monotonic, sleep

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey

from .api_generated import PATHS
from .common import BLOCK, PORT, READ_ACTIONS, WRITES, valid_receipt
from .identity import unpack
from .sealed import read_public
from .transport import TransportError, encrypted_request, parse_origin, request


def send(port, origin, public, identity, action, data, key, **options):
    route = port, origin, public, identity
    if action == 'list' and 'sample' in data:
        data = data | {'sample_seed': randbits(48) + 1}
    status, result = exchange(*route, action, data, key, **options)
    if action in WRITES and status == 200 and not valid_receipt(result):
        return 1, dict(error='invalid_receipt', hint='outcome uncertain; verify the write before retrying with the original operation key and input')
    if ('download-' + action not in PATHS or data.get('preview') or data.get('headers_only')
            or data.get('context_prefetch')):
        return status, result
    return complete(route, action, data, status, result)


def references(value):
    if isinstance(value, list):
        for child in value:
            yield from references(child)
    elif isinstance(value, dict):
        for field, child in value.items():
            if isinstance(child, dict) and child.keys() - {'owner'} == {'source', 'size'}:
                yield value, field, child
            else:
                yield from references(child)


def download(route, action, data, spec, **options):
    operation = 'download-' + action
    if (operation not in PATHS or not isinstance(spec, dict) or spec.keys() - {'owner'} != {'source', 'size'}
            or type(spec['size']) is not int or spec['size'] < 0 or not isinstance(spec['source'], str)):
        raise ValueError('invalid original reference')
    query = {k: v for k, v in data.items() if k != 'read_session'}
    return exchange(*route, operation, dict(query=query, source=spec['source']), '', **options)


def export(route, action, data, output):
    """Stage the sole requested body privately. Never retry a write to stdout."""
    status, page = exchange(*route, action, data, '')
    if status != 200:
        return status, page
    body = page.get('body')
    if body == {'faded': True}:
        return 404, dict(error='faded', hint='原文已消逝，无法导出。')
    if isinstance(body, str):
        raw = body.encode().replace(b'\0', b'')  # Plain export uses the printable {K:node:guild:id} form.
        if output.write(raw) != len(raw):
            raise OSError('short output')
    else:
        with TemporaryFile() as stage:
            code, error = download(route, action, data, body, stage=stage)
            if code != 200:
                return code, error
            if stage.tell() != body['size']:
                raise ValueError('incomplete original')
            stage.seek(0)
            decoder = getincrementaldecoder('utf-8')()
            while block := stage.read(BLOCK):
                decoder.decode(block)
            decoder.decode(b'', final=True)
            stage.seek(0)
            while block := stage.read(BLOCK):
                block = block.replace(b'\0', b'')
                if output.write(block) != len(block):
                    raise OSError('short output')
    output.flush()
    return 200, {}


def complete(route, action, data, status, result):
    """Only repeat our own read, never sign an operation chosen by a response."""
    if status != 200 or action not in READ_ACTIONS:
        return status, result
    for item, field, spec in references(result):
        # A list position isn't a letter identity. Recheck visibility of this exact
        # original, even if another device has already advanced the unread queue.
        owner = spec.get('owner')
        if owner is None or owner == action:
            code, raw = download(route, action, data, spec)
        elif owner == 'message' and field == 'body':
            code, raw = download(route, 'message', dict(message_id=item['message_id']), spec)
        elif owner == 'space-message' and field == 'body':
            query = dict(space_id=data['space_id'], message_id=item['message_id'])
            code, raw = download(route, 'space-message', query, spec)
        else:
            raise ValueError('invalid original owner')
        if code != 200:
            return code, raw
        if not isinstance(raw, bytes) or len(raw) != spec['size']:
            raise ValueError('incomplete original')
        item[field] = raw.decode()
    return status, result


def exchange(port, origin, public, identity, action, data, key, **options):
    def attempt(timeout):
        if (stage := options.get('stage')) is not None:
            stage.seek(0)
            stage.truncate()
        if public:
            return encrypted_request(origin, public, identity, action, data, key, timeout=timeout, **options)
        return request(port, identity, action, data, key, origin, timeout=timeout, **options)

    if action in ('say', 'presence', 'hear', 'heard', 'quiet'):
        return attempt(15)  # Live only: never repeat a possibly accepted interruption.
    read = not key and (action in READ_ACTIONS or action.startswith('download-'))
    # Both upload transports rewind the same staged original. Never ask for
    # another window or reserve a second delivery while confirming this one.
    letter = action == 'send' and key and bool(data.keys() & {'public', 'space_id', 'describe', 'mail_epoch'})
    replayable = letter or (key and action in WRITES and action not in {
        'send', 'resolve-chat', 'read-chat', 'propose-record', 'approve-record', 'withdraw-record',
        'join', 'rotate', 'recover'})
    uncertain = False
    deadline = monotonic() + 15
    try:
        status, result = attempt(10 if read else 15)
        if status == 200 or result.get('recovery') != 'retry':
            return status, result
        uncertain = result.get('outcome') == 'unknown'
        if result.get('outcome') != 'rejected' and not (replayable and uncertain):
            return status, result
        if monotonic() + 0.25 >= deadline:
            return status, result
    except (TimeoutError, TransportError) as err:
        if not (read or replayable) or (isinstance(err, TransportError) and not err.transient):
            raise
        if monotonic() + 0.25 >= deadline:
            raise
        uncertain = bool(replayable)
    sleep(0.25)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
    status, result = attempt(remaining)
    if uncertain and status != 200 and result.get('error') != 'receipt_lost':
        # A refusal on the second connection says nothing about the first.
        return 1, dict(error='delivery_unconfirmed' if letter else 'write_unconfirmed', outcome='unknown')
    return status, result


def connection(paths, config, port=None, url=None):
    """Resolve the same saved endpoint and pin policy for CLI and host listeners."""
    saved = config.get('origin')
    try:
        target = url if url is not None else saved
        origin = parse_origin(target) if target is not None else None
        if saved and url and parse_origin(saved).scheme == 'https' and saved.rstrip('/') != url.rstrip('/'):
            raise ValueError('wrong origin')
    except (ValueError, TypeError, AttributeError):
        return 400, {'error': 'invalid_url', 'hint': 'use the saved site origin without credentials, path, query or fragment'}
    public = None
    if 'node_public_key' in config:
        public = MLKEM768PublicKey.from_public_bytes(unpack(config['node_public_key'], 1184))
    node_key = paths.home / 'node.pub'
    try:
        if not paths.explicit:
            node_key.lstat()  # Even a broken or inaccessible pin must not select the web API.
    except FileNotFoundError:
        node_key = None
    if not paths.explicit and node_key is not None:
        external = read_public(node_key)
        if public and public.public_bytes_raw() != external.public_bytes_raw():
            raise ValueError('node pin changed; verify with pin-node')
        public = external
    if public and origin is None:
        return 400, {'error': 'rpc_config', 'hint': 'use --url with the verified HOME/node.pub'}
    if not public and origin is not None and origin.scheme != 'https':
        return 400, {'error': 'rpc_config', 'hint': 'use https:// or configure encrypted RPC with a verified HOME/node.pub'}
    if port is None:
        port = config.get('port', PORT)
    if origin is None and (type(port) is not int or not 1 <= port <= 65535):
        return 400, {'error': 'invalid_url', 'hint': 'invalid loopback port'}

    endpoint = target.rstrip('/') if origin else f'loopback:{port}'
    return 200, (port, origin, public, endpoint)
