"""Typed observations and narrowly delegated commands for an adjacent Habitat."""
import json
import re

from .client import cli_forms, cli_questions, client_rpc, guilds, text_refs
from .client.__main__ import run
from .client.addresses import Address, AddressBook, origin_of, WrongOrigin
from .client.client_paths import private_scope
from .client.common import digest, encode, hex_id


def snapshot(book, address):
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
            status, page = book.send(book.member, 'messages', fields, '')
            if status != 200:
                raise WrongOrigin
            for item in page['items']:
                if item['sender'] != book.owner:
                    rows.append(dict(发件人=cli_forms.intern(Address(*book.origin, 'U', int(item['sender'], 16))),
                                     信件=cli_forms.intern(Address(*book.origin, 'M', int(item['message_id'], 16)))))
            if not page.get('next_before'):
                return dict(roles=['发件人', '信件'], rows=rows[::-1])
            fields['before'] = page['next_before']
    action, args = json.loads(cli_forms.load(book, address))
    if action not in cli_questions.PUBLIC | cli_questions.LOCAL:
        raise WrongOrigin
    # Do not commit the foreground reader's pagination cursor.
    status, page = book.read(hex_id(address.object_id), '', False, [], all_pages=True)
    if status != 200 or page.get('next_before'):
        raise WrongOrigin
    roles = cli_questions.roles(action, args, page)
    if not roles:
        raise WrongOrigin
    rows = []
    for item in page['items']:
        row = {}
        for role in roles:
            value = book.value(action, args, item, role)
            if value is None:
                raise WrongOrigin
            row[role] = cli_forms.local(value) if isinstance(value, str) else str(value)
        rows.append(row)
    return dict(roles=roles, rows=rows)


def delegated(roll, book, address, request):
    if address.kind != 'C':
        raise WrongOrigin
    form = cli_forms.command(book, address)
    cmd = form.definition
    if form.operation == 'arrange':
        raise WrongOrigin
    fields, draft = request['fields'], request['draft']
    if not fields.keys() <= form.vacant:
        raise WrongOrigin
    if not draft and (cmd.consent or not cmd.advance or form.vacant != fields.keys()):
        raise WrongOrigin
    if not draft and form.operation == 'dm':
        # Only a fixed audience and fixed prose can be sent without seeing it first.
        if fields.keys() - {'收件人'} or fields.get('收件人', '我') != '我':
            raise WrongOrigin
    source = request.get('source')
    if source and fields and AddressBook().lookup([source])[source][:2] != book.origin:
        raise WrongOrigin
    # Check all fixed roles now, before accepting a decision about the future.
    if request['mode'] == 'permit':
        form.filled((k, v) for k, v in fields.items() if '{这次.' not in v and v != '我')
        return {}
    if request['mode'] != 'fulfil':
        raise WrongOrigin
    bindings = []
    for role, template in fields.items():
        kind = cmd.roles[role][0]
        if template == '我' and 'U' in kind:
            value = cli_forms.intern(Address(*book.origin, 'U', int(book.owner, 16)))
        else:
            value = re.sub(r'\{这次\.([^{}]+)\}', lambda m: request['row'][m[1]], template)
        bindings.append((role, value))
    filled = form.filled(bindings)
    ref = filled.ref()
    if draft:
        return dict(ref=ref)
    data = filled.request()
    data.update(resident=roll.root, port=None, key=request['key'],
                _future_owner=(book.origin, book.owner, book.member.connection))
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
    if request.get('token') not in (None, token):
        raise WrongOrigin
    status, route = client_rpc.connection(paths, member.connection)
    if status != 200:
        raise WrongOrigin

    def send(identity, action, query, key):
        status, reply = client_rpc.send(*route[:3], identity, action, query, key)
        if status == 200 and origin_of(reply) != origin:
            raise WrongOrigin
        return status, reply

    book = cli_forms.Reader(paths.home, private_scope(member, route[3]), member, send, origin)
    book.owner = expected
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
            nested = cli_forms.command(book, command)
            nested.check_enclosure()
            if nested.operation not in cli_forms.COMMANDS:
                raise WrongOrigin
            fields['方式'] = effect
            fields['动作'] = nested.operation
            fields.update({'已填' + k: cli_forms.local(v) for k, v in nested.fixed.items()})
        values = {k: text_refs.expand(v) for k, v in fields.items()}
        if any(addr[:2] != origin or addr.kind not in 'UDIVHKAQ' for addr, _ in cli_questions.frames(values, 'UDIVHKAQRMSFC')):
            raise WrongOrigin
        form = cli_forms.CommandForm(book, 'arrange', values)
        form.check_enclosure()
        return dict(ref=form.ref())
    if guilds.verified(send(member, 'me', {}, ''), expected) != origin:
        raise WrongOrigin
    result = snapshot(book, address) if request['mode'] == 'sample' else delegated(roll, book, address, request)
    if request['mode'] == 'sample':
        result['me'] = cli_forms.intern(Address(*origin, 'U', int(expected, 16)))
    return dict(result, token=token)
