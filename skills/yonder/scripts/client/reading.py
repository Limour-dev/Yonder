"""A location selects part of an original. Neither the spelling nor the surrounding list chooses its reader."""
from dataclasses import dataclass

from . import cli_forms, desk, relation
from .addresses import Address, AddressBook, STABLE, parse_location
from .cli_request import InvalidRequest
from .common import hex_id
from .encounter import Encounter


READERS = {
    'B': ('parcel', 'parcel_id'),
    'G': ('lobby', None), 'E': ('receipt', 'event_id'), 'X': ('receipt', 'entry_id'),
    'M': ('message', 'message_id'),
    'U': ('profile', 'member_id'), 'D': ('article', 'article_id'), 'I': ('issue', 'issue_id'),
    'S': ('space', 'space_id'),
    'V': ('promise', 'promise_id'), 'H': ('clause', 'clause_id'),
    'K': ('relation', 'relation_id'), 'A': ('assertion', 'assertion_id'),
    'Q': ('question', 'question_id'), 'C': ('form', 'command_id'),
    'L': ('poll', 'poll_id'), 'R': ('messages', 'room_id'),
    'F': ('draft', 'draft_id'),
    'Y': ('presence', 'presence_id'),
    'O': ('object', 'object_id'),
    'Z': ('mark', None),
}


def mark(address):
    result = dict(mark=cli_forms.intern(address), ref=address.stable)
    if address.tag == 'z':
        result['object_id'] = cli_forms.intern(address._replace(tag='O'))
    return result


@dataclass(frozen=True)
class Original:
    address: Address
    suffix: str = ''

    @classmethod
    def resolve(cls, ref):
        base, suffix = parse_location(ref)
        if not base.startswith('⟬') and not STABLE.fullmatch(base):
            raise InvalidRequest('ambiguous_reference', 'use a local reference such as ⟬D5⟭ or a stable ref from resolve')
        return cls(*AddressBook().resolve_many([(base, suffix)])[0])

    @property
    def stable(self):
        return self.address.stable + self.suffix

    def read(self, visits, output, *, resume=False, all_pages=False, limit=None, visit=True):
        address = self.address
        if address.kind == 'Z':
            if resume:
                raise InvalidRequest('no_next_page', '标记不分页。')
            return 200, mark(address)
        session = visits.at(address[:2])
        kind = address.kind
        if kind == 'C':
            reader = session.reader(local=True)
            form = reader.command(address)
            result = form.preview(reader.notes) if isinstance(form, cli_forms.Recipe) else cli_forms.preview(form)
            return 200, result
        action, field = READERS[kind]
        if kind in 'KQ':
            reader = session.reader()
            if kind == 'K':
                address = reader.notes.keep(relation.known(reader.notes, address.object_id).search())
            status, reading = reader.resolve(hex_id(address.object_id))
            if status != 200:
                return status, reading
            encounter = Encounter(session, action, {}, output)
            reply = reading.read(self.suffix[1:], resume, encounter.bookmark, all_pages=all_pages, limit=limit)
            return encounter.follow(reply)

        session.current_origin()
        target = hex_id(address.object_id)
        data = {field: target} if field else {}
        if kind == 'G':
            data.update(chat_limit=2, issue_limit=3)
        if kind in 'RE':
            data.update(before=None, continue_page=resume)
        elif resume:
            raise InvalidRequest('no_next_page', '这个对象不分页。')
        select = desk.selection(data, self.suffix, index=kind == 'M' and output.structured)
        encounter = Encounter(session, action, data, output)
        status, result = fetch(encounter, select)
        if status == 200:
            if visit:
                encounter.record(result)
        elif action == 'receipt':
            if result.get('error') == 'state_changed':
                result['hint'] = replaced(address, result.get('original'))
            elif result.get('error') == 'not_found':
                result['hint'] = '找不到这份凭据对应的可见原件。请核对地址、身份和当前权限。'
        return status, result


def replaced(address, original):
    hint = '这已不是当前版本。'
    if isinstance(original, str) and STABLE.fullmatch(original):
        parent = Address.parse(original)
        if parent[:2] == address[:2] and parent.kind in 'IH':
            return hint + f'另看新版：yonder {cli_forms.intern(parent)}'
    return hint + '请重新打开原件。'


def fetch(encounter, select):
    """A local selection must succeed before the encounter can count as a read."""
    session = encounter.session
    status, result = session.send(session.member, encounter.action, encounter.data, '')
    if status == 200 and select:
        select(result)
    return status, result
