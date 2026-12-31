"""A Q names the wording of a search. It has no reader, cursor or answers."""
from dataclasses import dataclass
from hashlib import sha256
import json

from . import text_refs
from .addresses import Address
from .cli_request import InvalidRequest
from .api_generated import SEARCHES
from .common import encode, hex_id


# Public searches can be interned. The rest are repeatable on this member's device only.
PUBLIC = {'ask', *SEARCHES}
TABLES = {
    'choices': {'命令': 'C', '名称': 'text', '角色': 'text', '类型': 'text'},
    'directions': {'关系': 'K', '名称': 'text', '作为': 'text', '接着问': 'Q'},
    'bridges': {'关系': 'K', '名称': 'text', '左角色': 'text', '右角色': 'text', '接着问': 'Q'},
    'common': {'共同': '*'},
    'effects': {'命令': 'C', '关系': 'K'},
    'reviews': {'工作承诺': 'V', '资金承诺': 'V', '交付凭据': 'E', '确认此项': 'C'},
}
LOCAL = {*TABLES, 'history', 'fund', 'objects', 'story', 'movements', 'fund-history', 'reports', 'restrictions', 'messages', 'space-messages', 'inbox',
         'pending-mail', 'spaces', 'space-offers', 'drafts', 'draft-grants', 'polls', 'space-polls', 'my-polls',
         'records', 'work-links', 'revision-updates', 'article-watches', 'invites'}
OPTIONS = {'page_size', 'headers_only', 'preview'}
PRIVATE = ('private_question', '问题或上游条件只在本机可用，不能传出。')
INVALID = ('invalid_question', '请核对问题、角色和查找范围。')


def identity(text):
    return hex_id(int.from_bytes(sha256(text.encode()).digest()[:8]) & (2**63 - 1))


def frames(value, kinds='Q'):
    if isinstance(value, str):
        yield from text_refs.references(value, kinds)
    elif isinstance(value, (list, dict)):
        for part in value.values() if isinstance(value, dict) else value:
            yield from frames(part, kinds)


@dataclass(frozen=True)
class Question:
    # Preserve the exact spelling, even if the guild later finds an equivalent Q.
    text: str

    @property
    def key(self):
        return identity(self.text)

    def unpack(self):
        """Each use receives its own filters, including nested bindings."""
        try:
            action, filters = json.loads(self.text)
        except (TypeError, ValueError):
            raise InvalidRequest(*INVALID) from None
        if not isinstance(action, str) or action not in PUBLIC | LOCAL or not isinstance(filters, dict):
            raise InvalidRequest(*INVALID)
        return action, filters

    @classmethod
    def verified(cls, key, text):
        question = cls(text)
        if not isinstance(text, str) or question.key != key:
            raise InvalidRequest(*INVALID)
        return question


def local_only(action, data):
    place = data.get('scope', 'guild')
    return (action not in PUBLIC or place != 'guild' and 'article_id' not in place
            or bool(data.keys() & {'draft_id', 'space_id', 'include_spaces', 'personal', 'tags_only'})
            or any(frames(data, 'MFL')))


# G, S and R name places. A book can also delimit a search, but is not an audience.
PLACES = 'GSR'
SCOPES = PLACES + 'D'


def scope_of(address, suffix=''):
    if suffix or address.kind not in SCOPES:
        raise InvalidRequest('invalid_scope', '请用 --in 指定公会、空间、会话或整篇文献。')
    if address.kind == 'G':
        return 'guild'
    field = {'S': 'space_id', 'R': 'room_id', 'D': 'article_id'}[address.kind]
    return {field: hex_id(address.object_id)}


def application(address):
    return 'SELECT * FROM ' + address.frame()


def describe(action, data, result=None):
    result = result or {}
    args = {k: v for k, v in data.items() if k not in OPTIONS | {'before', 'questions', 'continue_page'}}
    if action == 'messages' and args.get('member_id') and not args.get('mailbox') and result.get('room'):
        del args['member_id']
        args['room_id'] = result['room']['room_id']
    if action == 'find':
        args['bindings'] = sorted(args.get('bindings', []), key=lambda p: p['name'])
    if action == 'mentions':
        args['targets'] = sorted(set(args['targets']))
    if action in ('find', 'mentions', 'relations') and result.get('scope'):
        place = Address.parse(result['scope'][2:-1])
        if place.kind in SCOPES:
            args['scope'] = scope_of(place)
    return Question(encode([action, args]).decode())
