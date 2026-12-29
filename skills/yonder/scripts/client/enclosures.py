"""Choose what travels with an original, before publishing or delivering any of it."""
from dataclasses import dataclass

from . import question_exchange
from .cli_request import InvalidRequest
from .common import index
from .question import frames
from .receipts import Manifest, reservation


LOCAL = ('private_command', '命令只随原公会私信、固定群或空间留言传递；请核对所填内容和受众。')
CHANGED = ('enclosures_changed', '无法核对原来的随信内容或公开范围，未再次投递。请先核对原件与回执。')


@dataclass(frozen=True)
class Contents:
    enclosed: tuple[str, ...]
    questions: tuple[str, ...]
    publications: tuple

    def manifest(self, session, action, data, size):
        # A registration uses the identity at the question's origin, not the sender's.
        public = [(reader.origin, reader.scope.hex(), [q.text for q in definitions])
                  for reader, definitions in self.publications]
        sender = session.current_origin(), session.membership[1]['member_id']
        fingerprint = index(session.scope, action, [sender, data, size, self.enclosed, public])
        return Manifest(fingerprint, self.questions)

    def release(self, data):
        for reader, definitions in self.publications:
            question_exchange.share(reader, definitions)
        return data | dict(enclosures=list(self.enclosed)) if self.enclosed else data


def collect(action, data, refs, local, foreign_reader, included=None):
    private = action in ('send', 'send-space') and not data.get('public')
    publish = (action == 'send' and data.get('public') or action in {
        'publish-article', 'publish-profile', 'create-clause', 'edit-clause', 'relate'}
        or action == 'post-issue' and 'space_id' not in data)
    commands = sorted({a for a, _ in refs if a.kind == 'C'})
    if commands and (not private or any(a[:2] != local.origin for a in commands)):
        raise InvalidRequest(*LOCAL)
    packet = []
    questions = {(a, role) for a, role in refs if a.kind == 'Q'}
    for address in commands:
        form = local.command(address)
        questions.update(form.enclosed_questions())
        packet.append(form.text())

    groups = {}
    for address, role in sorted(questions):
        groups.setdefault(address[:2], []).append((address, role))
    publications = []
    enclosed = {}
    for pair, targets in groups.items():
        reader = local if pair == local.origin else foreign_reader(targets[0][0])
        if reader is None:
            continue  # An address alone can travel without a membership.
        if publish:
            definitions = question_exchange.dependencies(reader, targets, sharing=True)
            if definitions:
                publications.append((reader, tuple(definitions.values())))
        elif private and reader is local:
            enclosed = question_exchange.dependencies(reader, targets, sharing=True, enclosing=True, included=included)
            packet.extend(q.text for q in enclosed.values())
        else:
            question_exchange.require_public(reader, targets)
    return Contents(tuple(packet), tuple(enclosed), tuple(publications))


def check_speech(session, text):
    # Spoken references are neither enclosures nor permission to publish a question.
    if refs := set(frames(text, 'QC')):
        collect('say', {}, refs, session.reader(), session.foreign_reader)


def prepare(session, action, data, refs, key, pending, size):
    # A managed decision retires with its token. An explicit key may be presented again.
    slot = pending.token.encode() if pending else index(session.scope, 'manifest', [action, key])
    with reservation(session) as db:
        prior = Manifest.lookup(db, slot)
    # Reopen originals under today's access rights, never from a saved copy of a received letter.
    try:
        contents = collect(action, data, refs, session.reader(), session.foreign_reader,
                           None if prior is None else set(prior.questions))
    except InvalidRequest:
        if prior:
            raise InvalidRequest(*CHANGED) from None
        raise
    manifest = contents.manifest(session, action, data, size)
    with reservation(session) as db:
        if not manifest.pin(db, slot, pending):
            raise InvalidRequest(*CHANGED)
    return contents.release(data)
