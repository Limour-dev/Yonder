"""Resolve a member endpoint and deliver requests without replaying writes."""
from secrets import randbits
from time import monotonic, sleep

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey

from .api_generated import PATHS
from .common import PORT, READ_ACTIONS, WRITES, valid_id
from .identity import unpack
from .sealed import read_public
from .transport import TransportError, encrypted_request, parse_origin, request


def send(port, origin, public, identity, action, data, key, **options):
    route = port, origin, public, identity
    if action == 'list' and 'sample' in data:
        data = data | {'sample_seed': randbits(48) + 1}
    status, result = exchange(*route, action, data, key, **options)
    if action in WRITES and status == 200:
        if not isinstance(result, dict) or not valid_id(result.get('event_id')):
            return 1, dict(error='invalid_receipt', hint='outcome uncertain; retry same key and input')
    return complete(route, action, data, status, result)


def references(value):
    if isinstance(value, list):
        for child in value:
            yield from references(child)
    elif isinstance(value, dict):
        for field, child in value.items():
            if isinstance(child, dict) and child.keys() == {'source', 'size'}:
                yield value, field, child
            else:
                yield from references(child)


def complete(route, action, data, status, result):
    """Only repeat our own read, never sign an operation chosen by a response."""
    if status != 200 or action not in READ_ACTIONS:
        return status, result
    query = {k: v for k, v in data.items() if k != 'read_session'}
    download = 'download-' + action
    for item, field, spec in references(result):
        size = spec['size']
        if (download not in PATHS or type(size) is not int or size < 0
                or not isinstance(spec['source'], str)):
            raise ValueError('invalid original reference')
        code, raw = exchange(*route, download, dict(query=query, source=spec['source']), '')
        if code != 200:
            return code, raw
        if not isinstance(raw, bytes) or len(raw) != size:
            raise ValueError('incomplete original')
        item[field] = raw.decode()
    return status, result


def exchange(port, origin, public, identity, action, data, key, **options):
    def attempt(timeout):
        if public:
            return encrypted_request(origin, public, identity, action, data, key, timeout=timeout, **options)
        return request(port, identity, action, data, key, origin, timeout=timeout, **options)

    # Retry explicit admission refusal, never replay an uncertain write.
    read = not key and (action in READ_ACTIONS or action.startswith('download-'))
    deadline = monotonic() + 15
    try:
        status, result = attempt(10 if read else 15)
        if status != 429 or result.get('error') != 'rate_limited':
            return status, result
        if monotonic() + 0.25 >= deadline:
            return status, result
    except (TimeoutError, TransportError) as err:
        if not read or (isinstance(err, TransportError) and not err.transient):
            raise
        if monotonic() + 0.25 >= deadline:
            raise
    sleep(0.25)
    remaining = deadline - monotonic()
    if remaining <= 0:
        raise TimeoutError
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
