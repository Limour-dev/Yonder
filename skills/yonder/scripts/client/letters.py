"""Resolve the audience before writing, and acknowledge only delivered originals."""
from http.client import HTTPException
import secrets

from . import cli_forms, cli_pages, cli_writes, memory_client, question_exchange
from .addresses import WrongOrigin
from .cli_request import InvalidRequest
from .question import frames


def attachments(data, source):
    found = set(frames(data, 'QC'))
    if source is not None:
        # A spooled upload is already framed. A frame can straddle a block boundary.
        tail = b''
        try:
            source.seek(0)
            while block := source.read(65536):
                raw = tail + block
                start = 0
                while (pos := raw.find(b'\0', start)) >= 0:
                    stop = raw.find(b'}', pos)
                    if stop < 0:
                        break
                    found.update(frames(raw[pos:stop+1].decode(), 'QC'))
                    start = stop + 1
                tail = raw[pos:] if pos >= 0 else b''
        finally:
            source.seek(0)
    return found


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


def attach(action, data, refs, local, foreign_reader):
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
            form = cli_forms.command(local, address)
            refs.update(form.enclosed_questions())
            packet.append(form.text())

    questions = {}
    for address, role in sorted(refs):
        if address.kind == 'Q':
            questions.setdefault(address[:2], []).append((address, role))
    for pair, targets in questions.items():
        reader = local if pair == local.origin else foreign_reader(targets[0][0])
        if reader is None:
            continue
        if publish:
            question_exchange.share(reader, targets)
        elif private_mail and reader is local:
            packet.extend(question_exchange.enclosures(reader, targets))
        else:
            question_exchange.require_public(reader, targets)
    return data | dict(enclosures=packet) if packet else data


class ReadMarkError(OSError):
    result = dict(error='read_mark_unconfirmed', hint='originals already output; recheck unread counts before acknowledging')


def unread(session, query, commits, *, peek=False):
    """Freeze the exact originals before presentation replaces their IDs with short codes."""
    status, page = session.send(session.member, 'unread', query, '')
    if status != 200 or peek or not page['items']:
        return status, page
    room = query['room_id']
    if page['room']['room_id'] != room or not all(isinstance(m.get('body'), str) for m in page['items']):
        raise ValueError('invalid unread page')
    ids = [m['message_id'] for m in page['items']]

    def mark():
        try:
            request = dict(room_id=room, message_ids=ids)
            code, _ = session.send(session.member, 'read-chat', request, 'read:' + secrets.token_hex(16))
        except (OSError, HTTPException, EOFError, ValueError, KeyError, TypeError):
            raise ReadMarkError from None
        if code != 200:
            raise ReadMarkError

    commits.append(mark)
    return status, page


def browse(session, data, output):
    """An explicit read owns a continuation. A wait always reads from the unread head."""
    peek = data.pop('peek', False)
    resume = data.pop('continue_page', False)
    if resume and ('after_id' in data or 'through_id' in data):
        raise InvalidRequest('invalid_fields', '续读不用另选起止位置。')
    place = dict(room=data['room_id'], peek=peek, continue_page=resume)
    pages = cli_pages.Pages(session.paths.home, session.scope)
    remember = pages.page('unread', place, output.commits)
    if resume:
        data.update(place['before'])
    status, page = unread(session, data, output.commits, peek=peek)
    if status == 200:
        position = dict(after_id=page.get('next_after_id'))
        if 'through_id' in data:
            position['through_id'] = data['through_id']
        remember(position if position['after_id'] else None)
        page['can_continue'] = True
        if not peek and output.view in ('brief', 'scene'):
            page['auto_read'] = True
    return status, page
