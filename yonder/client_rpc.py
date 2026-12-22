"""Resolve a member endpoint and deliver requests without replaying writes."""
from time import monotonic, sleep

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey

from .common import PORT, READ_ACTIONS
from .identity import unpack
from .sealed import read_public
from .transport import TransportError, encrypted_request, parse_origin, request


def send(port, origin, public, identity, action, data, key):
    route = port, origin, public, identity
    reply = exchange(*route, action, data, key)
    return complete(route, *reply)


def complete(route, status, result):
    """Keep page order, quotes and read positions from the initial snapshot."""
    if status != 200:
        return status, result
    page = result.get('context', result)
    if not isinstance(page, dict):
        return status, result
    if 'body_bytes' in page:
        items = [page]
    elif page.get('room') or 'space_id' in page:
        items = page.get('items', []) + page.get('quotes', [])
    else:
        return status, result
    for item in items:
        if 'body_bytes' not in item:
            continue
        if 'bio_id' in item:
            action, ref, field = 'profile', 'bio_id', 'bio'
            query = dict(member_id=item['member_id'], bio_id=item[ref])
        else:
            action, ref, field = 'message', 'message_id', 'body'
            query = dict(message_id=item[ref])
            if 'space_id' in page:
                action = 'space-message'
                query['space_id'] = page['space_id']
            elif room := page.get('room', page).get('room_id'):
                query['room_id'] = room
        size, offset, parts = item['body_bytes'], 0, []
        while offset < size:
            code, reply = exchange(*route, action, query | {'body_offset': offset}, '')
            if code != 200:
                return code, reply
            part = reply['body_part']
            if (reply[ref] != item[ref] or reply['body_offset'] != offset or
                    reply['body_bytes'] != size or not part):
                raise ValueError('incomplete original')
            offset += len(part.encode())
            parts.append(part)
        if offset != size:
            raise ValueError('incomplete original')
        item[field] = ''.join(parts)
        del item['body_bytes']
    return status, result


def exchange(port, origin, public, identity, action, data, key):
    def attempt(timeout):
        if public:
            return encrypted_request(origin, public, identity, action, data, key, timeout=timeout)
        return request(port, identity, action, data, key, origin, timeout=timeout)

    if key or action not in READ_ACTIONS:
        return attempt(15)
    # Keep a portion of the original budget for one fresh challenge on the same route.
    deadline = monotonic() + 15
    try:
        return attempt(10)
    except (TimeoutError, TransportError) as err:
        if isinstance(err, TransportError) and not err.transient:
            raise
        if monotonic() + 0.25 >= deadline:
            raise
        sleep(0.25)
        remaining = deadline - monotonic()
        if remaining <= 0:
            raise
    return attempt(remaining)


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
