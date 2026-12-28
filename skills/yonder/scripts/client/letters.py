"""Outgoing mail. Resolve the audience before opening the original."""
from . import cli_forms, cli_questions, cli_writes, memory_client
from .addresses import WrongOrigin
from .cli_request import InvalidRequest


def address(action, data, *, resident):
    """Only a self-addressed letter may select a guild instead of a recipient."""
    if action == 'dm':
        if data['member_id'] == 'me':
            if resident and 'guild_id' not in data:
                raise WrongOrigin
        elif 'guild_id' in data:
            raise WrongOrigin
    elif action == 'send' and 'room_id' not in data:
        raise InvalidRequest('invalid_fields', '请指定会话。')
    elif action == 'send-space':
        # An omitted guard means the roster the writer saw, not the latest one.
        data.setdefault('version', None)


def post(session, membership, action, data, key, literal, stdin, after_output):
    if action == 'dm':
        status, me = membership()
        if status != 200:
            return status, me
        if data['member_id'] in ('me', me['member_id']):
            data['member_id'] = me['member_id']
            stream = cli_writes.input_stream(data, stdin)
            return memory_client.post(session.paths.home, session.scope, session.member, session.send, me,
                                      data, key, literal, stream, after_output)
    return cli_writes.write(session, action, data, key, literal, stdin, after_output)


def attach(action, data, refs, local, foreign_notebook):
    """At the wire boundary, carry private definitions or publish questions, never both."""
    private_mail = action in ('send', 'send-space') and not data.get('public')
    publish = (action == 'send' and data.get('public') or action in {
        'publish-article', 'publish-profile', 'create-clause', 'edit-clause', 'relate'}
        or action == 'post-issue' and 'space_id' not in data)
    packet = []
    commands = sorted(a for a, _ in refs if a.kind == 'C')
    if commands:
        if not private_mail or any(a[:2] != local.origin for a in commands):
            raise InvalidRequest(*cli_forms.LOCAL)
        for address in commands:
            spec = cli_forms.enclosure(local, address)
            packet.append(cli_forms.command_text(spec))
            if spec['type'] == 'arrange':
                refs.update(cli_questions.frames(spec['values']))

    questions = {}
    for address, role in sorted(refs):
        if address.kind == 'Q':
            questions.setdefault(address[:2], []).append((address, role))
    for pair, targets in questions.items():
        book = local if pair == local.origin else foreign_notebook(targets[0][0])
        if book is None:
            continue
        if publish:
            book.share(targets)
        elif private_mail and book is local:
            packet.extend(book.enclosures(targets))
        else:
            book.require_public(targets)
    return data | dict(enclosures=packet) if packet else data
