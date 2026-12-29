"""Typed observations and narrowly delegated commands for an adjacent Habitat."""

from .client import cli_forms, decisions, question_exchange, text_refs
from .client.__main__ import run
from .client.addresses import Address, AddressBook, WrongOrigin
from .client.visits import Visit
from .client.common import digest, encode, hex_id


def snapshot(reader, address):
    if address.kind != 'Q':
        fields = dict(headers_only=True)
        target = hex_id(address.object_id)
        if address.kind == 'U':
            fields.update(member_id=target, sender_id=target)
        elif address.kind == 'M':
            fields.update(replies_to=target)
        elif address.kind == 'R':
            fields.update(room_id=target)
        else:
            raise WrongOrigin
        rows = []
        while True:
            status, page = reader.send(reader.member, 'messages', fields, '')
            if status != 200:
                raise WrongOrigin
            for item in page['items']:
                if item['sender'] != reader.owner:
                    rows.append(dict(发件人=cli_forms.intern(Address(*reader.origin, 'U', int(item['sender'], 16))),
                                     信件=cli_forms.intern(Address(*reader.origin, 'M', int(item['message_id'], 16)))))
            if not page.get('next_before'):
                return dict(roles=['发件人', '信件'], rows=rows[::-1])
            fields['before'] = page['next_before']
    status, reading = reader.resolve(hex_id(address.object_id))
    if status != 200:
        raise WrongOrigin
    status, page = reading.observe()
    if status != 200:
        raise WrongOrigin
    roles = page.roles
    if not roles:
        raise WrongOrigin
    rows = []
    for answer in page.rows():
        row = {}
        for role in roles:
            value = answer.values[role]
            if value is None:
                raise WrongOrigin
            row[role] = text_refs.local(value) if isinstance(value, str) else str(value)
        rows.append(row)
    return dict(roles=roles, rows=rows)


def delegated(roll, reader, address, request):
    form = cli_forms.command(reader, address)
    plan = decisions.Delegation(form, request['fields'], request['draft'])
    source = request.get('source')
    if source and plan.fields and AddressBook().lookup([source])[source][:2] != form.origin:
        raise WrongOrigin
    if request['mode'] == 'permit':
        plan.check_fixed()
        return {}
    if request['mode'] != 'fulfil':
        raise WrongOrigin
    filled, data = plan.fulfil(reader.owner, request.get('row', {}))
    ref = cli_forms.keep(reader.notes, filled) if plan.fields else cli_forms.intern(address)
    if data is None:
        return dict(ref=ref)
    data.update(resident=roll.root, port=None, key=request['key'],
                _future_owner=(reader.origin, reader.owner, reader.member.connection))
    status, reply = run(data, view='brief')
    if status != 200:
        raise WrongOrigin
    return dict(ref=reply.get('message_id', ref))


def respond(roll, request):
    ref = request['ref']
    address = AddressBook().lookup([ref])[ref]
    origin = address[:2]
    visit = Visit.registered(roll, origin)
    token = digest(encode([address.stable, visit.owner, visit.member.connection]).decode())
    # A first observation can establish a pin. Fulfilment must bring the one from permit.
    pin = request.get('token')
    if (request['mode'] == 'fulfil' or pin is not None) and pin != token:
        raise WrongOrigin
    reader = cli_forms.Reader(visit.paths.home, visit.scope, visit.member, visit.send, origin)
    reader.owner = visit.owner
    if request['mode'] == 'share':
        if address.kind != 'G':
            raise WrongOrigin
        form = cli_forms.Recipe.from_home(reader, request['fields'])
        question_exchange.enclosures(reader, sorted(form.enclosed_questions()))
        return dict(ref=cli_forms.keep(reader.notes, form))
    visit.current_origin()
    result = snapshot(reader, address) if request['mode'] == 'sample' else delegated(roll, reader, address, request)
    if request['mode'] == 'sample':
        result['me'] = cli_forms.intern(Address(*origin, 'U', int(visit.owner, 16)))
    return dict(result, token=token)
