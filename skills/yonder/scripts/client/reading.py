"""A location selects part of an original. Neither the spelling nor the surrounding list chooses its reader."""
from dataclasses import dataclass

from . import cli_forms, desk
from .addresses import Address, AddressBook, STABLE, split_location
from .cli_request import InvalidRequest
from .common import hex_id, valid_id
from .encounter import Encounter, ROLES, observe, provenance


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
PAGED = {'messages', 'history', 'budget'}


@dataclass(frozen=True)
class Original:
    address: Address
    suffix: str = ''

    @classmethod
    def resolve(cls, ref):
        base, suffix = split_location(ref)
        if base.startswith('⟬'):
            return cls(AddressBook().lookup([base])[base], suffix)
        if STABLE.fullmatch(base):
            return cls(Address.parse(base), suffix)
        raise InvalidRequest('ambiguous_reference', 'use a local reference such as ⟬D5⟭ or a stable ref from resolve')

    @property
    def stable(self):
        return self.address.stable + self.suffix

    def read(self, visits, output, *, resume=False, all_pages=False, limit=None):
        address = self.address
        session = visits.at(address[:2])
        kind = address.kind
        if kind == 'C':
            reader = session.reader(local=True)
            form = cli_forms.command(reader, address)
            result = form.preview(reader.notes) if isinstance(form, cli_forms.Recipe) else cli_forms.preview(form)
            return 200, result
        if kind in 'KQ':
            reader = session.reader()
            if kind == 'K':
                address = cli_forms.bind(reader, address, [])
            status, reading = reader.resolve(hex_id(address.object_id))
            if status != 200:
                return status, reading
            status, result = reading.read(self.suffix[1:], resume, output.seen, all_pages=all_pages, limit=limit)
            if status == 200:
                observe(reader.home, reader.scope, result['search_action'], result, output.seen, output.view)
            return status, result

        session.current_origin()  # Check before consulting private receipt and paging state.
        action, field = READERS[kind]
        target = hex_id(address.object_id)
        if kind in 'EX':
            source = provenance(session.paths.home, session.scope, kind, target)
            if source != field:
                return receipt(session, output, source, target, resume)
        data = {field: target} if field else {}
        if kind == 'G':
            data.update(chat_limit=2, issue_limit=3)
        if action in PAGED:
            data.update(before=None, continue_page=resume)
        elif resume:
            raise InvalidRequest('no_next_page', '这个对象不分页。')
        select = desk.selection(data, self.suffix, index=kind == 'M' and output.structured)
        encounter = Encounter(session, action, data, output)
        status, result = fetch(encounter, select)
        if status == 200:
            encounter.record(result)
        return status, result


def fetch(encounter, select):
    """A local selection must succeed before the encounter can count as a read."""
    session = encounter.session
    status, result = session.send(session.member, encounter.action, encounter.data, '')
    if status == 200 and select:
        select(result)
    return status, result


def receipt(session, output, source, target, resume):
    """A local note can point back to an owner, never substitute for its current record."""
    member, send = session.member, session.send
    if resume:
        raise InvalidRequest('no_next_page', '这个对象不分页。')
    if isinstance(source, tuple):
        owner, parent, role = source
        if owner not in ('issue', 'clause', 'promise') or not valid_id(parent) or role not in ('revision_id', 'completion_id'):
            raise InvalidRequest('context_required', '请从原件重新核对出处。')
        status, result = send(member, owner, {owner + '_id': parent}, '')
        if status == 200:
            if result.get(role) != target:
                return 409, dict(error='state_changed', hint='这已不是原件的当前版本。请重新查看原件。')
            observe(session.paths.home, session.scope, owner, result, output.seen, output.view)
            result['search_action'] = owner
        return status, result
    if source == 'ruling_id':
        status, result = send(member, 'restrictions', {source: target}, '')
        return status, result | dict(search_action='restrictions')
    action = {'invite_id': 'invites', 'offer_id': 'space-offers', 'watch_id': 'article-watches'}.get(source)
    if not action:
        return 400, dict(error='context_required', hint=ROLES.get(source, '请从原列表核对用途；流水用 list history，预算用 read budget。'))
    # Only metadata lists. Never scan unrelated mail or obtain an invitation secret.
    query = {}
    while True:
        status, page = send(member, action, query, '')
        if status != 200:
            return status, page
        for item in page['items']:
            if item.get(source) == target:
                return 200, page | dict(items=[item], next_before=None, search_action=action)
        if not page.get('next_before') or page['next_before'] == query.get('before'):
            return 404, dict(error='not_found', hint='这项记录已不在当前可见的清单中。')
        query['before'] = page['next_before']
