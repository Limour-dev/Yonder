"""One foreground encounter, whether reached by a verb or by opening an original."""
from contextlib import ExitStack
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import BinaryIO

from . import brief, cli_credentials, cli_pages, cli_questions, cli_writes, question
from .addresses import record_kind
from .cli_request import InvalidRequest
from .common import valid_id


@dataclass
class Output:
    view: str = 'json'
    text: BinaryIO | None = None
    resources: ExitStack | None = None
    structured: bool = False
    # A minimal receipt can settle a write, but cannot stand in for reading an original.
    receipts: list = field(default_factory=list, init=False, repr=False)
    seen: list = field(default_factory=list, init=False, repr=False)


class Encounter:
    def __init__(self, session, action, data, output):
        self.session, self.action, self.data = session, action, data
        self.output = output
        self.account = data.pop('account', False) if action == 'me' else False
        # An upload can outlive its turn. Never attribute the receipt to a later one.
        home = session.paths.home
        self.turn = cli_pages.reader(home) if action in VISITS else None
        self.page = None
        if 'before' in data and session.member:
            self.page = cli_pages.Pages(home, session.scope).page(action, data, output.seen)
            cli_pages.prepare(action, data, output.view, self.page)

    def record(self, result):
        """Meet others now. Capture stable IDs before any shortening or summarizing."""
        session, action, data = self.session, self.action, self.data
        home, scope = session.paths.home, session.scope
        origin = brief.origin_of(result) or session.expected
        if self.page and origin and action in question.PUBLIC | question.LOCAL:
            reader = cli_questions.QuestionReader(home, scope, session.member, session.send, origin)
            reader.annotate(action, data, result, self.output.seen)
        visit(self.turn, session.member, session.send, action, data, result)
        observe(home, scope, action, result, self.output.seen, self.output.view)
        if self.page:
            self.page(result.get('next_before'))
        return brief.References(origin)

    def finish(self, reply):
        status, result = reply
        action, data, view = self.action, self.data, self.output.view
        if status != 200:
            if action == 'mentions':
                if result.get('error') == 'scope_required':
                    return status, result | {'hint': '目标没有共同的默认范围。请用 --in 指定一个公会、空间、会话或整篇文献。'}
                if result.get('error') == 'not_found':
                    hint = ('无法在指定范围查找。请核对 --in 后的短码和阅读权限。' if 'scope' in data else
                            '无法确定可查的原处。请用 --in 指定范围。查往来和自寄信，用 list mail ⟬G1⟭ --keyword 短码。')
                    return status, result | {'hint': hint}
            return reply
        if view == 'scene':
            if action == 'me':
                refs = brief.References(brief.origin_of(result) or self.session.expected)
                return cli_credentials.membership(result, refs, account=self.account)
            self.session.mail_context(action, result)
            # Even an empty page belongs to the place the reader chose.
            if action == 'issues' and data.get('space_id'):
                result['space_id'] = data['space_id']
        refs = self.record(result)
        if view in ('scene', 'brief'):
            return status, refs.render(action, result, business=view == 'scene')
        if 'context' in result:
            return status, result | {'context': refs.unread_detail(result['context'])}
        if view == 'detail' and action == 'unread':
            return status, refs.unread_detail(result)
        return reply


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

    def remember(owner, parent, field, child):
        if valid_id(parent) and valid_id(child):
            parents.add((cli_writes.index(scope, 'E', child), owner, parent, field))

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
                # The delivery belongs to the work, not to any of its financial backers.
                remember('promise', node.get('subject_promise_id'), 'completion_id', node.get('delivery_id'))
            for key, value in node.items():
                if isinstance(value, (dict, list)):
                    visit(value)
                elif valid_id(value) and (key in ROLES or key in ('event_id', 'budget_id')):
                    kind = record_kind(node, key)
                    if kind in ('X', 'E'):
                        hints.add((cli_writes.index(scope, kind, value), key))

    if action == 'fulfil-promise':
        remember('promise', result.get('promise_id'), 'completion_id', result.get('event_id'))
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
