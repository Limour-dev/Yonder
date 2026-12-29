"""Typed observations and narrowly delegated commands for an adjacent Habitat."""

from .client import cli_forms, client_rpc, decisions, guilds, question, question_exchange, text_refs
from .client.__main__ import run
from .client.addresses import Address, AddressBook, origin_of, WrongOrigin
from .client.client_paths import private_scope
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
    for item in page.result['items']:
        row = {}
        for role in roles:
            value = page.value(item, role)
            if value is None:
                raise WrongOrigin
            row[role] = cli_forms.local(value) if isinstance(value, str) else str(value)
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
    paths, member, expected = roll.load(origin)
    token = digest(encode([address.stable, expected, member.connection]).decode())
    # A first observation can establish a pin. Fulfilment must bring the one from permit.
    pin = request.get('token')
    if (request['mode'] == 'fulfil' or pin is not None) and pin != token:
        raise WrongOrigin
    status, route = client_rpc.connection(paths, member.connection)
    if status != 200:
        raise WrongOrigin

    def send(identity, action, query, key):
        status, reply = client_rpc.send(*route[:3], identity, action, query, key)
        if status == 200 and origin_of(reply) != origin:
            raise WrongOrigin
        return status, reply

    reader = cli_forms.Reader(paths.home, private_scope(member, route[3]), member, send, origin)
    reader.owner = expected
    if request['mode'] == 'share':
        if address.kind != 'G':
            raise WrongOrigin
        fields = request['fields'].copy()
        for effect in ('便', '准备'):
            if not fields.get(effect, '').startswith('⟬C'):
                continue
            code = fields.pop(effect)
            command = AddressBook().lookup([code])[code]
            if command[:2] != origin or command.kind != 'C':
                raise WrongOrigin
            nested = cli_forms.command(reader, command)
            if nested.operation not in cli_forms.COMMANDS:
                raise WrongOrigin
            nested.enclosed_questions()
            fields['方式'] = effect
            fields['动作'] = nested.operation
            fields.update({'已填' + k: cli_forms.local(v) for k, v in nested.fixed.items()})
        values = {k: text_refs.expand(v) for k, v in fields.items()}
        if any(addr[:2] != origin or addr.kind not in 'UDIVHKAQ' for addr, _ in question.frames(values, 'UDIVHKAQRMSFC')):
            raise WrongOrigin
        form = cli_forms.CommandForm(origin, 'arrange', values)
        question_exchange.enclosures(reader, sorted(form.enclosed_questions()))
        return dict(ref=cli_forms.keep(reader.notes, form))
    if guilds.verified(send(member, 'me', {}, ''), expected) != origin:
        raise WrongOrigin
    result = snapshot(reader, address) if request['mode'] == 'sample' else delegated(roll, reader, address, request)
    if request['mode'] == 'sample':
        result['me'] = cli_forms.intern(Address(*origin, 'U', int(expected, 16)))
    return dict(result, token=token)
