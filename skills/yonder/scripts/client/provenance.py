"""A receipt can lead back to an original. It is neither a copy nor permission to read it."""
from typing import NamedTuple

from . import text_refs
from .addresses import Address, origin_of, record_kind
from .brief import private_database
from .cli_request import InvalidRequest
from .common import hex_id, index, valid_id


ROLES = {'invite_id': '请从 list invites 查请帖。', 'offer_id': '请从 list offers 或空间名单核对邀请。',
         'watch_id': '请从 list watches 核对关注。', 'ruling_id': '用 list restrictions 加裁定短码核对。',
         'revision_id': '请从事项或条款原件核对版本。', 'delivery_id': '请从承诺原件核对交付。',
         'credential_id': '请用 me 的 --account 核对凭证。', 'record_id': '请从 list records 核对履历。'}


class Owner(NamedTuple):
    action: str
    parent: str
    field: str

    def open(self, session, target):
        expected = {'issue': 'revision_id', 'clause': 'revision_id', 'promise': 'completion_id'}
        if self.action not in expected or self.field != expected[self.action] or not valid_id(self.parent):
            raise InvalidRequest('context_required', '请从原件重新核对出处。')
        key = self.action + '_id'
        status, result = session.send(session.member, self.action, {key: self.parent}, '')
        if status != 200:
            return status, result
        if result.get(key) != self.parent or result.get(self.field) != target:
            return 409, dict(error='state_changed', hint='这已不是原件的当前版本。请重新查看原件。')
        return 200, result | dict(search_action=self.action)


def review_links(result):
    """Only the resident's own review table pairs a delivery with its source work."""
    origin = origin_of(result)
    for row in result['items']:
        # Read only returned cells. Neither the filter nor a skipped row was an answer.
        cells = [row['value']] if 'value' in row else [b['value'] for b in row['bindings']]
        for cell in cells:
            if not (receipt := text_refs.FRAME.fullmatch(cell)) or receipt[1][0] != 'E':
                continue
            source = text_refs.FRAME.fullmatch(row['source'])
            if not source or source[2] or receipt[2]:
                continue
            work, delivery = Address.parse(source[1]), Address.parse(receipt[1])
            if work.kind == 'V' and work[:2] == delivery[:2] == origin:
                yield hex_id(work.object_id), hex_id(delivery.object_id)


def collect(home, scope, action, result, seen):
    """Extract pointers before shortening IDs. Never keep a response body or infer a role from prose."""
    hints, parents = set(), set()

    def remember(owner, parent, field, child):
        if valid_id(parent) and valid_id(child):
            parents.add((index(scope, 'E', child), owner, parent, field))

    def visit(node):
        if isinstance(node, list):
            for child in node:
                visit(child)
        elif isinstance(node, dict):
            for owner in ('issue', 'clause'):
                remember(owner, node.get(owner + '_id'), 'revision_id', node.get('revision_id'))
            if node.get('outcome') == 'fulfilled':
                remember('promise', node.get('promise_id'), 'completion_id', node.get('completion_id'))
            if 'guarantee' in node:
                # A delivery belongs to the work, not to any of its financial backers.
                remember('promise', node.get('subject_promise_id'), 'completion_id', node.get('delivery_id'))
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    visit(value)
                elif valid_id(value) and (key in ROLES or key in ('event_id', 'budget_id')):
                    kind = record_kind(node, key)
                    if kind in ('X', 'E'):
                        hints.add((index(scope, kind, value), key))

    if action == 'fulfil-promise':
        remember('promise', result.get('promise_id'), 'completion_id', result.get('event_id'))
    elif action == 'reviews':
        for work, delivery in review_links(result):
            remember('promise', work, 'completion_id', delivery)
    visit(result)
    if not hints and not parents:
        return

    def save():
        try:
            with private_database(home / 'references.sqlite3') as db:
                db.execute('CREATE TABLE IF NOT EXISTS sources (target BLOB, role TEXT, PRIMARY KEY(target,role))')
                db.executemany('INSERT OR IGNORE INTO sources VALUES (?,?)', hints)
                if parents:
                    db.execute('''CREATE TABLE IF NOT EXISTS owners (target BLOB, action TEXT, parent TEXT, field TEXT,
                                  PRIMARY KEY(target,action,parent))''')
                    db.executemany('INSERT OR IGNORE INTO owners VALUES (?,?,?,?)', parents)
        except OSError:
            pass  # Optional navigation only. Never turn a receipt into a failed write.

    seen.append(save)


def lookup(home, scope, kind, target):
    path = home / 'references.sqlite3'
    if not path.exists():
        return None
    key = index(scope, kind, target)
    with private_database(path) as db:
        tables = {name for name, in db.execute("SELECT name FROM sqlite_schema WHERE name IN ('sources','owners')")}
        if kind == 'E' and 'owners' in tables:
            owners = db.execute('SELECT action,parent,field FROM owners WHERE target=?', (key,)).fetchall()
            if len(owners) > 1:
                raise InvalidRequest('context_required', '有多个出处，请从原件核对。')
            if owners:
                return Owner(*owners[0])
        if 'sources' not in tables:
            return None
        rows = db.execute('SELECT role FROM sources WHERE target=?', (key,)).fetchall()
    if len(rows) > 1:
        raise InvalidRequest('context_required', '有多种用途，请从原列表指定动作。')
    return rows[0][0] if rows else None
