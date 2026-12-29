"""Typed original reads and independent batch operations on one identity."""
from http.client import HTTPException
import json
import secrets

from . import brief, cli_forms, cli_pages, cli_questions, cli_writes, desk, guilds, text_refs
from .cli_request import InvalidRequest
from .common import encode, hex_id, unique_fields, valid_id
from .secret_files import read_input


HELP = '''stdin: JSON array of objects. Each has action and these fields:
read ref; send member_id/room_id/public body; gift member_id amount_g;
publish article [title] body (guild only). Independent, not atomic. Partial failure:
inspect items on stdout; retry identical input to skip confirmed writes.'''
FIELDS = {'read': {'ref'}, 'gift': {'member_id', 'amount_g'}, 'publish': {'object', 'title', 'body'}}
READERS = {
    'B': ('parcel', 'parcel_id'),
    'G': ('lobby', None), 'E': ('history', 'event_id'), 'X': ('budget', 'budget_id'),
    'M': ('message', 'message_id'),
    'U': ('profile', 'member_id'), 'D': ('article', 'article_id'), 'I': ('issue', 'issue_id'),
    'S': ('space', 'space_id'),
    'V': ('promise', 'promise_id'), 'H': ('clause', 'clause_id'),
    'K': ('relation', 'relation_id'), 'A': ('assertion', 'assertion_id'),
    'Q': ('question', 'question_id'), 'C': ('form', 'command_id'),
    'L': ('poll', 'poll_id'), 'R': ('messages', 'room_id'),
    'F': ('draft', 'draft_id'),
    'Y': ('presence', 'presence_id'),
}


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


PAGED = {'messages', 'history', 'budget'}
# Only ambiguous receipts need a local role hint. Never infer one from prose.
ROLES = {'invite_id': '请从 list invites 查请帖。', 'offer_id': '请从 list offers 或空间名单核对邀请。',
         'watch_id': '请从 list watches 核对关注。', 'ruling_id': '用 list restrictions 加裁定短码核对。',
         'revision_id': '请从事项或条款原件核对版本。', 'delivery_id': '请从承诺原件核对交付。',
         'credential_id': '请用 me 的 --account 核对凭证。', 'record_id': '请从 list records 核对履历。'}


VISITS = {
    'lobby': 'guild_id', 'article': 'article_id', 'draft': 'draft_id', 'issue': 'issue_id',
    'promise': 'promise_id', 'space': 'space_id', 'messages': 'room_id', 'message': 'room_id',
    'dm': 'room_id', 'send': 'room_id', 'send-space': 'space_id', 'space-messages': 'space_id',
    'space-message': 'space_id', 'publish-article': 'article_id', 'post-issue': 'issue_id',
    'edit-issue': 'issue_id', 'write-draft': 'draft_id', 'make-promise': 'promise_id',
    'unread': 'room_id', 'group': 'room_id', 'create-space': 'space_id',
}


def visit(route, member, send, action, data, result):
    """Only a successful, user-facing activity marks a place. Never replay the original action."""
    field = VISITS.get(action)
    if not route or not field or not valid_id(ref := result.get(field) or data.get(field)):
        return
    try:
        status, reply = send(member, 'presence', dict(route=route, place={field: ref}), '')
        if status == 200 and brief.origin_of(reply) == brief.origin_of(result):
            others = [row for row in reply.get('present', ()) if row['member_id'] != reply['member_id']]
            if others:
                result['nearby'] = others
    except (OSError, ValueError, HTTPException, EOFError, KeyError, TypeError):
        pass  # A missed encounter must never obscure a successful read or receipt.


def observe(home, scope, action, result, after_output, view):
    cli_writes.observe(home, scope, action, result, after_output)
    if view not in ('scene', 'brief') or not scope:
        return
    hints = set()
    parents = set()

    def visit(node):
        if isinstance(node, list):
            for child in node:
                visit(child)
        elif isinstance(node, dict):
            for owner in ('issue', 'clause', 'promise'):
                field = 'completion_id' if owner == 'promise' else 'revision_id'
                parent, child = node.get(owner + '_id'), node.get(field)
                if valid_id(parent) and valid_id(child) and (owner != 'promise' or node.get('outcome') == 'fulfilled'):
                    parents.add((cli_writes.index(scope, 'E', child), owner, parent, field))
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    visit(value)
                elif valid_id(value) and (key in ROLES or key in ('event_id', 'budget_id')):
                    kind = brief.kind_of(key, action)
                    if kind in ('X', 'E'):
                        hints.add((cli_writes.index(scope, kind, value), key))

    visit(result)
    if not hints and not parents:
        return

    def save():
        try:
            with brief.private_database(home / 'references.sqlite3') as db:
                db.execute('CREATE TABLE IF NOT EXISTS sources (target BLOB, role TEXT, PRIMARY KEY(target,role))')
                db.executemany('INSERT OR IGNORE INTO sources VALUES (?,?)', hints)
                if parents:
                    db.execute('''CREATE TABLE IF NOT EXISTS owners (target BLOB, action TEXT, parent TEXT, field TEXT,
                                  PRIMARY KEY(target,action,parent))''')
                    db.executemany('INSERT OR IGNORE INTO owners VALUES (?,?,?,?)', parents)
        except OSError:
            pass  # Optional navigation only. Never turn a receipt into a failed write.

    after_output.append(save)


def provenance(home, scope, kind, target):
    path = home / 'references.sqlite3'
    if not path.exists():
        return None
    with brief.private_database(path) as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='sources'").fetchone():
            return None
        if kind == 'E' and db.execute("SELECT 1 FROM sqlite_schema WHERE name='owners'").fetchone():
            owners = db.execute('SELECT action,parent,field FROM owners WHERE target=?',
                                (cli_writes.index(scope, kind, target),)).fetchall()
            if len(owners) == 1:
                return owners[0]
        rows = db.execute('SELECT role FROM sources WHERE target=?', (cli_writes.index(scope, kind, target),)).fetchall()
    if len(rows) > 1:
        raise InvalidRequest('context_required', '有多种用途，请从原列表指定动作。')
    return rows[0][0] if rows else None


def on_list(member, send, action, field, target):
    # Only metadata lists. Never scan unrelated mail or obtain an invitation secret.
    query = {}
    while True:
        status, page = send(member, action, query, '')
        if status != 200:
            return status, page
        for item in page['items']:
            if item.get(field) == target:
                return 200, page | dict(items=[item], next_before=None, search_action=action)
        if not page.get('next_before') or page['next_before'] == query.get('before'):
            return 404, dict(error='not_found', hint='这项记录已不在当前可见的清单中。')
        query['before'] = page['next_before']


def original(visits, ref, after_output, *, resume=False, view='json', all_pages=False, limit=None):
    ref, suffix = text_refs.split_location(ref)
    if not (ref.startswith('⟬') or brief.STABLE.fullmatch(ref)):
        return 400, dict(error='ambiguous_reference', hint='use a local reference such as ⟬D5⟭ or a stable ref from resolve')
    stable = brief.resolve([ref])['refs'][0] if ref.startswith('⟬') else ref
    address = brief.Address.parse(stable)
    try:
        session = visits.at(address[:2])
    except guilds.MissingMembership:
        hint = '本机没有原件所属公会的身份。'
        if ref.startswith('⟬') and stable[0] in text_refs.CROSS_GUILD:
            code = f'{ref[:-1]}{suffix}⟭'
            hint += (f'仍可在信的正文里提及 {code}，传递的是原件地址，不是阅读权限。'
                     f'要在别处找提及，用 yonder mentions {code} --in ⟬G1⟭，换成愿意向其透露地址的公会。')
        return 400, dict(error='wrong_reference_origin', hint=hint)
    home, scope = session.paths.home, session.scope
    member, send = session.member, session.send
    kind, target = address.kind, hex_id(address.object_id)
    if kind in 'KQC':
        reader = cli_forms.Reader(home, scope, member, send, address[:2])
        if kind == 'C':
            form = cli_forms.command(reader, address)
            return 200, cli_forms.preview(form) | dict(search_action='form', ref=stable)
        if kind == 'K':
            code = cli_forms.bind(reader, address, [])
            target = brief.resolve([code])['ids'][0]
        status, reading = reader.resolve(target)
        if status != 200:
            return status, reading | {'ref': stable + suffix}
        status, result = reading.read(suffix[1:], resume, after_output, all_pages=all_pages, limit=limit)
        if status == 200:
            observe(home, scope, result['search_action'], result, after_output, view)
        return status, result | {'ref': stable + suffix}
    session.current_origin()  # Check before consulting private receipt and paging state.
    action, field = READERS[kind]
    data = {field: target} if field else {}
    select = desk.selection(data, suffix) if suffix else None
    if kind in 'EX':
        source = provenance(home, scope, kind, target)
        if not resume and isinstance(source, tuple):
            owner, parent, role = source
            if owner not in ('issue', 'clause', 'promise') or not valid_id(parent) or role not in ('revision_id', 'completion_id'):
                raise InvalidRequest('context_required', '请从原件重新核对出处。')
            status, result = send(member, owner, {owner + '_id': parent}, '')
            if status == 200:
                if result.get(role) != target:
                    return 409, dict(error='state_changed', hint='这已不是原件的当前版本。请重新查看原件。')
                observe(home, scope, owner, result, after_output, view)
                result['search_action'] = owner
            return status, result | dict(ref=stable)
        listing = {'invite_id': 'invites', 'offer_id': 'space-offers', 'watch_id': 'article-watches'}.get(source)
        if listing and not resume:
            status, result = on_list(member, send, listing, source, target)
            return status, result | dict(ref=stable)
        if source == 'ruling_id' and not resume:
            status, result = send(member, 'restrictions', {source: target}, '')
            return status, result | dict(ref=stable, search_action='restrictions')
        if source != field:
            return 400, dict(error='context_required', hint=ROLES.get(source, '请从原列表核对用途；流水用 list history，预算用 read budget。'))
    if kind == 'G':
        data.update(chat_limit=2, issue_limit=3)
    if resume and action not in PAGED:
        return 400, dict(error='no_next_page', hint='这个对象不分页。')
    page = None
    if action in PAGED:
        data.update(before=None, continue_page=resume)
        page = cli_pages.Pages(home, scope).page(action, data, after_output)
        cli_pages.prepare(action, data, view, page)
    turn = cli_pages.reader(home) if action in VISITS else None
    status, result = send(member, action, data, '')
    if status == 200:
        if select:
            select(result)
        if page and (origin := brief.origin_of(result)):
            reader = cli_questions.QuestionReader(home, scope, member, send, origin)
            reader.annotate(action, data, result, after_output)
        visit(turn, member, send, action, data, result)
        observe(home, scope, action, result, after_output, view)
        if page:
            page(brief.continuation(action, result))
    return status, result | {'ref': stable + suffix}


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


def run(visits, owner, action, data, view, after_output, stdin):
    items = ([dict(action='read', ref=value) for value in data['refs']] if action == 'read'
             else parse(read_input(stdin)))
    resume = data.get('continue_page', False)
    all_pages = data.get('all_pages', False)
    if (resume or all_pages) and len(items) != 1:
        return 400, dict(error='no_next_page', hint='请一次只续读一个对象。')
    if all_pages and not items[0]['ref'].startswith(('⟬Q', 'Q:', '⟬K', 'K:')):
        return 400, dict(error='invalid_reference', hint='请用问题或角色短码加 --all 查看全部结果。')
    status, result = execute(visits, owner, items, after_output, view=view, resume=resume,
                             all_pages=all_pages, limit=data.get('question_limit'))
    if view in ('scene', 'brief') and status in (200, 207):
        for entry in result['items']:
            if entry['status'] != 200:
                continue
            original = entry['result']
            name = entry['action']
            if name == 'read':
                name = original.get('search_action') or READERS[original['ref'][0]][0]
            entry['command'] = name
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


def execute(visits, owner, items, after_output, *, view='json', resume=False, all_pages=False, limit=None):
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
                status, result = original(visits, item['ref'], after_output,
                                          resume=resume, view=view, all_pages=all_pages, limit=limit)
            else:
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
    failed = sum(row['status'] != 200 for row in rows)
    if batch and not failed:
        after_output.append(batch.clear)
    return (207 if failed else 200), dict(items=rows, failed=failed)
