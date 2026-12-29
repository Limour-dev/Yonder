"""Follow local definitions in dependency order. Only wording can travel, never a reader's answers."""
from hashlib import sha256

from .addresses import WrongOrigin
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .question import INVALID, PRIVATE, PUBLIC, Question, frames, identity, local_only


def dependencies(book, targets, *, sharing=False, tables=False, enclosing=False):
    ordered = {}

    def visit(address):
        if address[:2] != book.origin:
            raise WrongOrigin
        key = hex_id(address.object_id)
        if key in ordered:
            return
        if saved := book.stored(key):
            question = Question.verified(key, saved[0])
        elif enclosing:
            status, item = book.send(book.member, 'question', dict(question_id=key), '')
            if status != 200:
                raise InvalidRequest(*INVALID)
            if not item.get('enclosed'):
                return  # The recipient can already resolve a public address.
            question = Question.verified(key, item['definition'])
        else:
            return
        action, data = question.unpack()
        if sharing and local_only(action, data):
            raise InvalidRequest(*PRIVATE)
        for dep, role in frames(data):
            if dep[:2] == book.origin and (sharing or action == 'ask' or role and action == 'find'):
                visit(dep)
        ordered[key] = question

    for address, role in targets:
        if sharing or tables or role:
            visit(address)
    return ordered


def public_sources(deps):
    # A guild can evaluate some scoped searches that must not be shared.
    return all(q.unpack()[0] in PUBLIC for q in deps.values())


def enclosures(book, targets):
    """Carry definitions without registering even a prerequisite."""
    deps = dependencies(book, targets, sharing=True, enclosing=True)
    return [q.text for q in deps.values()]


def require_public(book, targets):
    """A channel without private attachments can carry a published address only."""
    for address, _ in targets:
        key = hex_id(address.object_id)
        status, item = book.send(book.member, 'question', dict(question_id=key), '')
        if status != 200 or item.get('enclosed'):
            raise InvalidRequest('private_question', '这个问题未公开。请用原公会的信件或空间留言传递。')


def share(book, targets):
    missing = []
    definitions = dependencies(book, targets, sharing=True)
    for key, question in definitions.items():
        status, result = book.send(book.member, 'question', dict(question_id=key), '')
        if (status == 404 and result.get('error') == 'not_found') or (status == 200 and result.get('enclosed')):
            missing.append(question.text)
        elif status != 200 or identity(result['definition']) != result['question_id']:
            raise InvalidRequest(*INVALID)
        elif result['question_id'] == key and result['definition'] != question.text:
            raise InvalidRequest(*INVALID)
    if missing:
        token = 'q:' + sha256(encode(missing)).hexdigest()
        status, reply = book.send(book.member, 'register-question', dict(definitions=missing), token)
        if status != 200:
            raise InvalidRequest(reply.get('error', 'question_unavailable'), '问题未能登记，未传递正文。请核对条件是否可公开。')

    for key, question in definitions.items():
        if question.unpack()[0] in ('ask', 'find'):
            book.revisit(key)
