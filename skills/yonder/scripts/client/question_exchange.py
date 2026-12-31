"""Exchange definitions and proofs, never a resident's answers."""
from hashlib import sha256
import sqlite3

from .addresses import WrongOrigin
from .cli_request import InvalidRequest
from .common import encode, hex_id
from .question import INVALID, PRIVATE, PUBLIC, RELATIONAL, Question, frames, identity, local_only


def dependencies(reader, targets, *, sharing=False, tables=False, enclosing=False, included=None):
    ordered = {}

    def visit(address):
        if address[:2] != reader.origin:
            raise WrongOrigin
        key = hex_id(address.object_id)
        if key in ordered or included is not None and key not in included:
            return
        if saved := reader.notes.stored(key):
            question = Question.verified(key, saved[0])
        elif enclosing:
            status, item = reader.send(reader.member, 'question', dict(question_id=key), '')
            if status != 200:
                raise InvalidRequest(*INVALID)
            if included is None and not item.get('enclosed'):
                return  # Only a new letter may leave out a now-public definition.
            question = Question.verified(key, item['definition'])
        else:
            return
        action, data = question.unpack()
        if sharing and local_only(action, data):
            raise InvalidRequest(*PRIVATE)
        for dep, role in frames(data):
            if dep[:2] == reader.origin and (sharing or action in RELATIONAL):
                visit(dep)
        ordered[key] = question

    for address, role in targets:
        if sharing or tables or role:
            visit(address)
    return ordered


def public_sources(deps):
    # A guild can evaluate some scoped searches that must not be shared.
    return all(q.unpack()[0] in PUBLIC for q in deps.values())


def enclosures(reader, targets):
    """Carry definitions without registering even a prerequisite."""
    deps = dependencies(reader, targets, sharing=True, enclosing=True)
    return [q.text for q in deps.values()]


def require_public(reader, targets):
    """A channel without private attachments can carry a published address only."""
    for address, _ in targets:
        key = hex_id(address.object_id)
        status, item = reader.send(reader.member, 'question', dict(question_id=key), '')
        if status != 200 or item.get('enclosed'):
            raise InvalidRequest('private_question', '这个问题未公开。请用原公会的信件或空间留言传递。')


def share(reader, definitions):
    """Only register prerequisites selected before the first publication."""
    missing = []
    for question in definitions:
        key = question.key
        status, result = reader.send(reader.member, 'question', dict(question_id=key), '')
        if (status == 404 and result.get('error') == 'not_found') or (status == 200 and result.get('enclosed')):
            missing.append(question.text)
        elif status != 200 or identity(result['definition']) != result['question_id']:
            raise InvalidRequest(*INVALID)
        elif result['question_id'] == key and result['definition'] != question.text:
            raise InvalidRequest(*INVALID)
    if missing:
        token = 'q:' + sha256(encode(missing)).hexdigest()
        status, reply = reader.send(reader.member, 'register-question', dict(definitions=missing), token)
        if status != 200:
            raise InvalidRequest(reply.get('error', 'question_unavailable'), '问题未能登记，未传递正文。请核对条件是否可公开。')

    for question in definitions:
        if question.unpack()[0] == 'ask':
            reader.revisit(question.key)


def propose_equivalence(reader, result, plan):
    """Offer two registered witnesses for verification. Only the guild can retire a Q."""
    if (result.get('registered') is not True or not plan.certificate or not plan.mathematical_id
            or not result['definition'].startswith('["ask",')):
        return False
    # Equal graphs with different role names do not have interchangeable addresses.
    slot = encode(['equivalence', plan.mathematical_id, result['roles']])
    current = dict(question_id=result['question_id'], **plan.certificate)
    try:
        prior = reader.notes.cache(slot)
        if prior and prior['question_id'] != current['question_id']:
            data = dict(proof=[prior, current])
            token = 'cq:' + sha256(encode(data)).hexdigest()
            status, reply = reader.send(reader.member, 'register-question', data, token)
            if status == 200:
                if reply['question_id'] != current['question_id']:
                    return True
            elif reply.get('error') != 'invalid_question':
                return False  # Keep the earlier witness for another attempt.
        if prior != current:
            reader.notes.cache(slot, current)
    except (OSError, EOFError, ValueError, sqlite3.Error):
        pass  # A lost proof cannot invalidate an execution plan.
    return False
