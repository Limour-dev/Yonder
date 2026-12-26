"""Typed original reads and independent batch operations on one identity."""
from http.client import HTTPException
import json
import secrets

from . import brief, cli_writes, text_refs
from .cli_request import InvalidRequest
from .common import encode, unique_fields, valid_id


HELP = '''stdin: JSON array of objects. Each has action and these fields:
read ref; chat body; dm member_id body; send room_id body; gift member_id amount_g;
publish-article title body (guild only). Independent, not atomic. Partial failure:
inspect items on stdout; retry identical input to skip confirmed writes.'''
FIELDS = {'read': {'ref'}, 'chat': {'body'}, 'dm': {'member_id', 'body'}, 'send': {'room_id', 'body'},
          'gift': {'member_id', 'amount_g'}, 'publish-article': {'title', 'body'}}
READERS = {
    'M': ('message', 'message_id'),
    'U': ('profile', 'member_id'), 'D': ('article', 'article_id'), 'I': ('issue', 'issue_id'),
    'S': ('space', 'space_id'), 'P': ('discussion-post', 'post_id'), 'C': ('discussion', 'discussion_id'),
    'V': ('promise', 'promise_id'), 'H': ('clause', 'clause_id'),
    'L': ('poll', 'poll_id'), 'R': ('messages', 'room_id'),
    'F': ('draft', 'draft_id'),
}
# A letter can cite public originals and a message from this same conversation.
LETTER_REFS = {kind: READERS[kind][1] for kind in 'UDIVH'} | {'M': 'message_id'}


def parse(raw):
    try:
        items = json.loads(raw.decode(), object_pairs_hook=unique_fields)
        if not isinstance(items, list):
            raise ValueError
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get('action'), str):
                raise ValueError
            fields = FIELDS.get(item['action'])
            if not fields or item.keys() != fields | {'action'}:
                raise ValueError
            if any(type(item[k]) is not (int if k == 'amount_g' else str) for k in fields):
                raise ValueError
        encode(items)  # Reject unpaired surrogates before dispatching anything.
        return items
    except (ValueError, RecursionError):
        raise InvalidRequest('invalid_batch', 'check UTF-8 JSON and fields; nothing sent') from None


def original(home, scope, expand, member, send, ref, after_output):
    if not (ref.startswith('⟬') or brief.STABLE.fullmatch(ref) or brief.SITE_REF.fullmatch(ref)):
        return 400, dict(error='ambiguous_reference', hint='use a local reference such as ⟬D5⟭ or a stable ref from resolve')
    stable = brief.resolve([ref])['refs'][0] if ref.startswith('⟬') else ref
    args = {'object_id': stable}
    if route := expand(args):
        home, scope, member, send = route
    reader = READERS.get(stable[0])
    if not reader:
        return 400, dict(error='unsupported_reference')
    action, field = reader
    data = {field: args['object_id']}
    status, result = send(member, action, data, '')
    if status == 200:
        cli_writes.observe(home, scope, action, result, after_output)
    return status, result | {'ref': stable}


class Batch:
    """A batch token fixes each slot's receipt, even across a crash before checkpointing."""
    def __init__(self, path, scope, items):
        self.path = path
        self.intent = cli_writes.index(scope, 'batch', items)
        with brief.private_database(path) as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('CREATE TABLE IF NOT EXISTS batches (intent BLOB PRIMARY KEY, token TEXT, done BLOB)')
            db.execute('INSERT OR IGNORE INTO batches VALUES (?,?,?)', (self.intent, secrets.token_hex(16), b'{}'))
            self.token, done = db.execute('SELECT token,done FROM batches WHERE intent=?', (self.intent,)).fetchone()
            self.done = json.loads(done)

    def clear(self):
        with brief.private_database(self.path) as db:
            db.execute('DELETE FROM batches WHERE intent=? AND token=?', (self.intent, self.token))

    def write(self, slot, item, expand, member, send):
        if slot in self.done:
            return 200, self.done[slot] | {'skipped': True}
        data = item.copy()
        action = data.pop('action')
        expand(data, action)
        if action == 'publish-article':
            data['share_with_guild'] = True
        status, result = cli_writes.dispatch(self.path, send, member, action, data, f'batch:{self.token}:{slot}')
        result.pop('retry', None)
        if status != 200:
            return status, result
        if not valid_id(result.get('event_id')):
            return 1, dict(error='invalid_receipt')
        # Merge progress from concurrent callers. Persist pointers only, not bodies or balances.
        with brief.private_database(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT done FROM batches WHERE token=? AND intent=?', (self.token, self.intent)).fetchone()
            if row:
                done = json.loads(row[0])
                done[slot] = {k: v for k, v in result.items() if k.endswith('_id') and valid_id(v)}
                db.execute('UPDATE batches SET done=? WHERE intent=?', (encode(done), self.intent))
        return status, result


def execute(home, scope, expand, member, send, items, after_output):
    if not items:
        return 400, dict(error='invalid_batch', hint='expected a nonempty list')
    # Bind the retry intent to world identities, never to mutable presentation text.
    for item in items:
        if 'body' in item:
            item['body'] = text_refs.expand(item['body'])
    batch = None
    if any(item['action'] != 'read' for item in items):
        try:
            batch = Batch(home / 'writes.sqlite3', scope, items)
        except (OSError, ValueError):
            return 1, cli_writes.CACHE_ERROR.copy()
    rows = []
    for i, item in enumerate(items):
        try:
            if item['action'] == 'read':
                status, result = original(home, scope, expand, member, send, item['ref'], after_output)
            else:
                status, result = batch.write(str(i), item, expand, member, send)
        except brief.UnknownReference:
            status, result = 400, dict(error='unknown_reference')
        except brief.WrongType:
            status, result = 400, dict(error='wrong_reference_type')
        except brief.BookUnavailable:
            status, result = 400, dict(error='reference_cache_unavailable')
        except brief.WrongOrigin:
            status, result = 400, dict(error='wrong_reference_origin')
        except InvalidRequest as err:
            status, result = 400, err.result
        except (OSError, HTTPException, EOFError, ValueError, OverflowError) as err:
            status, result = 1, dict(error='client_error', reason=getattr(err, 'reason', type(err).__name__))
        rows.append(dict(index=i, action=item['action'], status=status, result=result))
    failed = sum(row['status'] != 200 for row in rows)
    if batch and not failed:
        if after_output is None:
            batch.clear()
        else:
            after_output.append(batch.clear)
    return (207 if failed else 200), dict(items=rows, failed=failed)
