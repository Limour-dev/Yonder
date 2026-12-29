"""Typed original reads and independent batch operations on one identity."""
from http.client import HTTPException
import json
import secrets

from . import brief, cli_pages, cli_writes, guilds, text_refs
from .cli_request import InvalidRequest
from .encounter import Output
from .common import encode, unique_fields, valid_id
from .reading import Original, PAGED, READERS
from .secret_files import read_input


HELP = '''stdin: JSON array of objects. Each has action and these fields:
read ref; send member_id/room_id/public body; gift member_id amount_g;
publish article [title] body (guild only). Independent, not atomic. Partial failure:
inspect items on stdout; retry identical input to skip confirmed writes.'''
FIELDS = {'read': {'ref'}, 'gift': {'member_id', 'amount_g'}, 'publish': {'object', 'title', 'body'}}


def parse(raw):
    try:
        items = json.loads(raw.decode(), object_pairs_hook=unique_fields)
        if not isinstance(items, list):
            raise ValueError
        for item in items:
            if not isinstance(item, dict) or not isinstance(item.get('action'), str):
                raise ValueError
            if item['action'] == 'send':
                targets = item.keys() - {'action', 'body'}
                if targets not in ({'member_id'}, {'room_id'}, {'public'}) or not isinstance(item.get('body'), str):
                    raise ValueError
                target, = targets
                if target == 'public':
                    if item.pop(target) is not True:
                        raise ValueError
                    item['action'] = 'chat'
                elif not isinstance(item[target], str):
                    raise ValueError
                elif target == 'member_id':
                    item['action'] = 'dm'
                continue
            fields = FIELDS.get(item['action'])
            if item['action'] == 'publish' and 'title' not in item:
                fields = fields - {'title'}
            if not fields or item.keys() != fields | {'action'}:
                raise ValueError
            if any(type(item[k]) is not (int if k == 'amount_g' else str) for k in fields):
                raise ValueError
            if item['action'] == 'publish':
                if item.pop('object') != 'article':
                    raise ValueError
                item['action'] = 'publish-article'
        encode(items)  # Reject unpaired surrogates before dispatching anything.
        return items
    except (ValueError, RecursionError):
        raise InvalidRequest('invalid_batch', 'check UTF-8 JSON and fields; nothing sent') from None


def original(visits, ref, output, **options):
    item = Original.resolve(ref)
    try:
        status, result = item.read(visits, output, **options)
    except guilds.MissingMembership:
        hint = '本机没有原件所属公会的身份。'
        if ref.startswith('⟬') and item.address.kind in text_refs.CROSS_GUILD:
            hint += (f'仍可在信的正文里提及 {ref}，传递的是原件地址，不是阅读权限。'
                     f'要在别处找提及，用 yonder mentions {ref} --in ⟬G1⟭，换成愿意向其透露地址的公会。')
        return 400, dict(error='wrong_reference_origin', hint=hint), None
    command = result.get('search_action') or READERS[item.address.kind][0]
    if command == 'form' and output.view in ('scene', 'brief'):
        # A preview already speaks the reader's language. Its address is command_id.
        return status, result, command
    return status, result | dict(ref=item.stable), command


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

    def write(self, slot, item, owner):
        if slot in self.done:
            return 200, self.done[slot] | {'skipped': True}
        data = item.copy()
        action = data.pop('action')
        target = brief.Target()
        target.expand(data, action)
        target.check(owner.current_origin)  # No read in the batch can redirect a write.
        if action == 'publish-article':
            data['share_with_guild'] = True
        status, result = cli_writes.dispatch(self.path, owner.send, owner.member, action, data, f'batch:{self.token}:{slot}')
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


def run(visits, owner, action, data, output, stdin):
    view = output.view
    items = ([dict(action='read', ref=value) for value in data['refs']] if action == 'read'
             else parse(read_input(stdin)))
    resume = data.get('continue_page', False)
    all_pages = data.get('all_pages', False)
    if (resume or all_pages) and len(items) != 1:
        return 400, dict(error='no_next_page', hint='请一次只续读一个对象。')
    if all_pages and not items[0]['ref'].startswith(('⟬Q', 'Q:', '⟬K', 'K:')):
        return 400, dict(error='invalid_reference', hint='请用问题或角色短码加 --all 查看全部结果。')
    status, result = execute(visits, owner, items, output, resume=resume,
                             all_pages=all_pages, limit=data.get('question_limit'))
    if view in ('scene', 'brief') and status in (200, 207):
        for entry in result['items']:
            if entry['status'] != 200:
                continue
            original = entry['result']
            name = entry['command']
            refs = brief.References(brief.origin_of(original))
            entry['result'] = refs.render(name, original, business=view == 'scene')
            if view == 'scene' and (name in PAGED or 'question_id' in original) and original.get('next_before'):
                entry['result']['continue_ref'] = items[entry['index']]['ref']
    if action == 'batch':
        for entry in result.get('items', ()):
            if entry['action'] in ('chat', 'dm'):
                entry['action'] = 'send'
            elif entry['action'] == 'publish-article':
                entry.update(action='publish', object='article')
    return status, result


def execute(visits, owner, items, output, *, resume=False, all_pages=False, limit=None):
    if not items:
        return 400, dict(error='invalid_batch', hint='expected a nonempty list')
    # Bind the retry intent to world identities, never to mutable presentation text.
    for item in items:
        if 'body' in item:
            item['body'] = text_refs.expand(item['body'])
    batch = None
    if any(item['action'] != 'read' for item in items):
        try:
            batch = Batch(owner.paths.home / 'writes.sqlite3', owner.scope, items)
        except (OSError, ValueError):
            return 1, cli_writes.CACHE_ERROR.copy()
    rows = []
    for i, item in enumerate(items):
        try:
            if item['action'] == 'read':
                # A failed slot in a 207 response must not advance its own reader.
                part = Output(output.view, structured=output.structured)
                status, result, command = original(visits, item['ref'], part, resume=resume, all_pages=all_pages, limit=limit)
                if status == 200:
                    output.seen.extend(part.seen)
            else:
                command = item['action']
                status, result = batch.write(str(i), item, owner)
        except cli_pages.NoNextPage:
            raise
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
        if status == 200 and output.view in ('scene', 'brief'):
            rows[-1]['command'] = command
    failed = sum(row['status'] != 200 for row in rows)
    if batch and not failed:
        output.receipts.append(batch.clear)
    return (207 if failed else 200), dict(items=rows, failed=failed)
