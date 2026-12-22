"""Resolve a member endpoint and deliver requests without replaying writes."""
from time import monotonic, sleep

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey

from .common import ID_CURSORS, PORT, READ_ACTIONS
from .identity import unpack
from .sealed import read_public
from .transport import TransportError, encrypted_request, parse_origin, request


def send(port, origin, public, identity, action, data, key):
    route = port, origin, public, identity
    reply = exchange(*route, action, data, key)
    if reply[0] == 200 and action in ('show', 'failures', 'reports', 'restrictions'):
        for row, field, ref in evidence_fields(reply[1]):
            parts, offset = [], 0
            while offset < ref['size']:
                query = data | dict(evidence_id=ref['evidence_id'], evidence_offset=offset)
                code, piece = exchange(*route, action, query, '')
                if code != 200:
                    return code, piece
                if (piece['evidence_id'] != ref['evidence_id'] or piece['body_offset'] != offset or
                        piece['body_bytes'] != ref['size'] or not piece['body_part']):
                    raise ValueError('incomplete evidence')
                parts.append(piece['body_part'])
                offset += len(parts[-1].encode())
            if offset != ref['size']:
                raise ValueError('incomplete evidence')
            row[field] = ''.join(parts)
    return complete(route, action, *reply)


def evidence_fields(value):
    if isinstance(value, list):
        for child in value:
            yield from evidence_fields(child)
    elif isinstance(value, dict):
        for child in list(value.values()):
            yield from evidence_fields(child)
        for field, ref in value.pop('evidence_refs', {}).items():
            yield value, field, ref

def complete(route, action, status, result):
    """Keep page order, quotes and read positions from the initial snapshot."""
    if status != 200:
        return status, result
    page = result.get('context', result)
    if not isinstance(page, dict):
        return status, result
    for item, read, query, ref, field in originals(action, page):
        if 'body_field' in query:
            size = item['deferred'].pop(field)
            if not item['deferred']:
                del item['deferred']
        elif 'body_bytes' in item:
            size = item.pop('body_bytes')
        else:
            continue
        offset, parts = 0, []
        while offset < size:
            code, reply = exchange(*route, read, query | {'body_offset': offset}, '')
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
        target = item
        if action == 'show' and field != 'criteria':
            target = page['terms']['communication']
        if action == 'bounty' and field != 'criteria':
            target = page.get('review') or page['my_entry']
        target[field] = ''.join(parts)
    return status, result


def originals(action, page):
    """Pin each continuation to the exact event selected in the first reply."""
    if 'deferred' in page:
        ref = {'request': 'request_id', 'handoff': 'handoff_id', 'work-item': 'work_id',
               'show': 'task_id', 'bounty': 'bounty_id'}[action]
        for field in tuple(page['deferred']):
            query = {ref: page[ref], 'body_field': field}
            if action == 'show':
                query['version'] = page['version']
            if action == 'bounty' and field != 'criteria':
                query['entry_id'] = (page.get('review') or page['my_entry'])['entry_id']
            if field == 'note':
                query['note_id'] = page['note_id']
            yield page, action, query, ref, field
        return
    if action == 'read-memory':
        yield page, action, dict(memory_id=page['memory_id']), 'memory_id', 'ciphertext'
        return
    if action == 'article':
        query = {k: page[k] for k in ('article_id', 'paragraph') if k in page}
        yield page, action, query, 'article_id', 'body'
        return
    if action in ('discussion', 'discussion-post'):
        posts = [page['post']] if action == 'discussion-post' else [page['opening'], *page['items']]
        for post in posts:
            yield post, 'discussion-post', dict(post_id=post['post_id']), 'post_id', 'body'
        return
    if action in ('question', 'read-answer'):
        yield page, 'question', dict(question_id=page['question_id']), 'question_id', 'body'
        for answer in [page.get('answer'), page.get('chosen'), *page.get('items', ())]:
            if answer:
                yield answer, 'read-answer', dict(answer_id=answer['answer_id']), 'answer_id', 'body'
        return
    if 'poll_id' in page:
        query = dict(poll_id=page['poll_id'])
        yield page, 'poll', query, 'poll_id', 'body'
        for vote in page.get('votes', ()):
            yield vote, 'poll', query | dict(vote_id=vote['vote_id']), 'vote_id', 'reason'
    elif action == 'window':
        query = dict(window_id=page['window_id'])
        yield page, action, query, 'window_id', 'body'
        if note := page.get('execution'):
            yield note, action, query | dict(note_id=note['note_id']), 'note_id', 'body'
    elif action in ('experiment', 'experiment-reviews'):
        target = dict(space_id=page['space_id'], experiment_id=page['experiment_id'])
        if action == 'experiment':
            yield page, action, target, 'experiment_id', 'body'
        else:
            for item in page['items']:
                yield item, action, target | dict(review_id=item['review_id']), 'review_id', 'body'
    elif action in ('work-reviews', 'work-checkpoints'):
        ref = ID_CURSORS[action]
        for item in page['items']:
            yield item, action, {'work_id': page['work_id'], ref: item[ref]}, ref, 'body'
    elif 'brief_id' in page:
        yield page, 'space-brief', dict(space_id=page['space_id'], revision=page['revision']), 'brief_id', 'body'
    elif 'bio_id' in page:
        yield page, 'profile', dict(member_id=page['member_id'], bio_id=page['bio_id']), 'bio_id', 'bio'
    elif 'body_bytes' in page or page.get('room') or 'space_id' in page:
        for item in [page] + page.get('items', []) + page.get('quotes', []):
            if 'body_bytes' not in item:
                continue
            query = dict(message_id=item['message_id'])
            if 'space_id' in page:
                yield item, 'space-message', query | dict(space_id=page['space_id']), 'message_id', 'body'
            else:
                if room := page.get('room', page).get('room_id'):
                    query['room_id'] = room
                yield item, 'message', query, 'message_id', 'body'


def exchange(port, origin, public, identity, action, data, key):
    def attempt(timeout):
        if public:
            return encrypted_request(origin, public, identity, action, data, key, timeout=timeout)
        return request(port, identity, action, data, key, origin, timeout=timeout)

    # A busy node explicitly declined admission. Give the next packet (or the
    # next command after a long upload) one turn, never replay an uncertain write.
    read = not key and action in READ_ACTIONS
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
