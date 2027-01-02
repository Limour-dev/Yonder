"""One foreground encounter, whether reached by a verb or by opening an original."""
from http.client import HTTPException

from . import brief, cli_credentials, cli_pages, cli_questions, question
from .common import valid_id


class Encounter:
    def __init__(self, session, action, data, output):
        self.session, self.action, self.data = session, action, data
        self.output = output
        self.marks = session.marks
        self.seen = []  # Private to this result until it earns a place in the output.
        self.account = data.pop('account', False) if action == 'me' else False
        # An upload can outlive its turn. Never attribute the receipt to a later one.
        self.turn = self.marks.turn if action in VISITS else None
        self.page = None
        if 'before' in data and session.member:
            self.page = cli_pages.prepare(action, data, output.view, self.bookmark)

    def bookmark(self, action, filters, resume=False):
        return self.marks.page(action, filters, resume, seen=self.seen)

    def remember(self, action, result):
        self.marks.observe(action, result, self.seen)
        self.output.seen.extend(self.seen)
        self.seen.clear()

    def follow(self, reply):
        """A Q can show an original without making a visit to its place."""
        status, result = reply
        if status == 200:
            self.remember(result['search_action'], result)
        return reply

    def record(self, result):
        """Meet others now. Capture stable IDs before any shortening or summarizing."""
        session, action, data = self.session, self.action, self.data
        home, scope = session.paths.home, session.scope
        origin = brief.origin_of(result) or session.expected
        if action == 'take-reference':
            # No further network request: the display is already down, even if the notebook fails.
            notes = cli_questions.QuestionReader(home, scope, session.member, session.send, origin).notes
            try:
                result['carried'] = notes.carry(data['reference'])
            except OSError:
                result['carried'] = False
        if self.page and origin and action in question.PUBLIC | question.LOCAL:
            reader = cli_questions.QuestionReader(home, scope, session.member, session.send, origin)
            reader.annotate(action, data, result, self.bookmark)
        visit(self.turn, session.member, session.send, action, data, result)
        if self.page and 'next_before' in result:
            self.page.leave(result['next_before'])
        self.remember(result['view'] if action == 'receipt' else action, result)
        return brief.References(origin)

    def finish(self, reply):
        status, result = reply
        action, data, view = self.action, self.data, self.output.view
        if status != 200:
            if action in ('space', 'enter-space') and 'space_id' in data and result.get('error') in ('not_found', 'forbidden'):
                return status, result | {'hint': '请核对空间和当前资格。想向能授权的人写信，可用 send 空间短码 --knock，正文从标准输入读。'}
            if action == 'message-context' and result.get('error') == 'not_found':
                return status, result | {'hint': '找不到这封信所在的交谈。请核对原信是否仍可读；自寄信没有交谈。'}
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
        refs = self.record(result)
        if view in ('scene', 'brief'):
            return status, refs.render(action, result, business=view == 'scene')
        if 'context' in result:
            return status, result | {'context': refs.unread_detail(result['context'])}
        if view == 'detail' and action == 'unread':
            return status, refs.unread_detail(result)
        return reply


VISITS = {
    'lobby': 'guild_id', 'article': 'article_id', 'draft': 'draft_id',
    'promise': 'promise_id', 'space': 'space_id', 'messages': 'room_id', 'message': 'room_id', 'message-context': 'room_id',
    'dm': 'room_id', 'send': 'room_id', 'send-space': 'space_id', 'space-messages': 'space_id',
    'space-message': 'space_id', 'publish-article': 'article_id',
    'write-draft': 'draft_id', 'make-promise': 'promise_id',
    'unread': 'room_id', 'create-space': 'space_id',
}


def visit(route, member, send, action, data, result):
    """Only a successful, user-facing activity marks a place. Never replay the original action."""
    field = VISITS.get(action)
    if action == 'messages' and 'room_id' in data:
        return  # Opening correspondence alone is not a declaration of presence.
    if result.get('space_id') and field == 'room_id':
        field = 'space_id'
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
