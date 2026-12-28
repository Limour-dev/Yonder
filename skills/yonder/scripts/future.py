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
    spec = cli_forms.command(book, address)
    cmd = cli_forms.COMMANDS.get(spec['type'])
    if not cmd:
        raise WrongOrigin
    fields, draft = request['fields'], request['draft']
    vacant = cmd.roles.keys() - spec['values'].keys()
    if not fields.keys() <= vacant or not draft and (cmd.consent or not cmd.advance or vacant != fields.keys()):
        raise WrongOrigin
    if not draft and spec['type'] == 'dm':
        # Only a fixed audience and fixed prose can be sent without seeing it first.
        if fields.keys() - {'收件人'} or fields.get('收件人', '我') != '我':
            raise WrongOrigin
    source = request.get('source')
    if source and fields and AddressBook().lookup([source])[source][:2] != book.origin:
        raise WrongOrigin
    # Check all fixed roles now, before accepting a decision about the future.
    if request['mode'] == 'permit':
        fixed = [k + '=' + v for k, v in fields.items() if '{这次.' not in v and v != '我']
        cli_forms.fill(book, address, fixed, '', spec=spec)
        return {}
    if request['mode'] != 'fulfil':
        raise WrongOrigin
    pairs = []
    for role, template in fields.items():
        kind = cmd.roles[role][0]
        if template == '我' and 'U' in kind:
            value = cli_forms.intern(Address(*book.origin, 'U', int(book.owner, 16)))
        else:
            value = re.sub(r'\{这次\.([^{}]+)\}', lambda m: request['row'][m[1]], template)
        pairs.append(role + '=' + value)
    preview = cli_forms.fill(book, address, pairs, '', spec=spec)
    ref = preview['command_id']
    if draft:
        return dict(ref=ref)
    # Use the ordinary member write path, not an argv reconstructed from a letter.
    data = cli_forms.fill(book, AddressBook().lookup([ref])[ref], [], '!')
    if 'body' in data:
        data['_body'] = data.pop('body').encode()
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
            nested = json.loads(cli_forms.enclosure(book, command))[1]
            if nested['type'] not in cli_forms.COMMANDS:
                raise WrongOrigin
            fields['方式'] = effect
            fields['动作'] = nested['type']
            fields.update({'已填' + k: cli_forms.local(v) for k, v in nested['values'].items()})
        values = {k: text_refs.expand(v) for k, v in fields.items()}
        if any(addr[:2] != origin or addr.kind not in 'UDIVHKAQ' for addr, _ in cli_questions.frames(values, 'UDIVHKAQRMSFC')):
            raise WrongOrigin
        code = cli_forms.command_code(book, 'arrange', values)
        cli_forms.enclosure(book, AddressBook().lookup([code])[code])
        return dict(ref=code)
    if guilds.verified(send(member, 'me', {}, ''), expected) != origin:
        raise WrongOrigin
    result = snapshot(book, address) if request['mode'] == 'sample' else delegated(roll, book, address, request)
    if request['mode'] == 'sample':
        result['me'] = cli_forms.intern(Address(*origin, 'U', int(expected, 16)))
    return dict(result, token=token)
