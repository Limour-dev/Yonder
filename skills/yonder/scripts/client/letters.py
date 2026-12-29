"""Resolve the audience before writing, and acknowledge only delivered originals."""
from contextlib import nullcontext
from dataclasses import dataclass, field
from http.client import HTTPException
from io import BytesIO
import secrets
from typing import BinaryIO

from . import brief, cli_forms, cli_pages, cli_writes, guilds, memory_client, question_exchange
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


@dataclass(frozen=True, kw_only=True)
class Correspondence:
    """Only a private conversation can carry a reply, a read mark or a delivery condition."""
    after_seconds: int | None = None
    on_sender_id: str | None = None
    unless_sender_id: str | None = None
    on_article_id: str | None = None
    temporary: bool | None = None
    message_ids: tuple[str, ...] = ()
    resolve_through_id: str | None = None

    def fields(self):
        data = {k: v for k, v in vars(self).items() if v is not None and k != 'message_ids'}
        if self.message_ids:
            data['message_ids'] = list(self.message_ids)
        return data


@dataclass(frozen=True)
class ToMember(Correspondence):
    member_id: str
    action = 'dm'
    recipient = 'member_id'


@dataclass(frozen=True)
class ToRoom(Correspondence):
    room_id: str
    action = 'send'
    recipient = 'room_id'


@dataclass(frozen=True)
class ToSpace:
    space_id: str
    version: int | None = None
    action = 'send-space'
    recipient = 'space_id'

    def fields(self):
        # None means the roster the writer saw, not the latest one.
        return dict(space_id=self.space_id, version=self.version)


@dataclass(frozen=True)
class ToGuild:
    action = 'chat'

    def fields(self):
        return {}


AUDIENCES = {kind.action: kind for kind in (ToMember, ToRoom, ToSpace, ToGuild)}


@dataclass(frozen=True)
class Letter:
    to: ToMember | ToRoom | ToSpace | ToGuild
    source: BinaryIO | cli_writes.Original = field(repr=False)
    literal: bool = False
    origin: tuple[int, int] | None = None

    def post(self, session, membership, key, after_output):
        if isinstance(self.to, ToMember):
            status, me = membership()
            if status != 200:
                return status, me
            if self.to.member_id in ('me', me['member_id']):
                if isinstance(self.source, cli_writes.Original):
                    raise WrongOrigin  # A first reply to a visitor cannot be a note to self.
                fields = self.to.fields() | dict(member_id=me['member_id'])
                return memory_client.post(session, me, fields, key, self.literal, self.source, after_output)
        with self.original() as original:
            return cli_writes.submit(session, self.to.action, self.to.fields(), key, after_output, original)

    def original(self):
        if isinstance(self.source, cli_writes.Original):
            return nullcontext(self.source)  # Validated before making first contact.
        return cli_writes.prepare(self.to.action, self.source, literal=self.literal)


def compose(action, stdin, *, literal=False, body=None, resident=False, **fields):
    """Resolve the addressee first. A delivery condition can veto, never select, a route."""
    target = brief.Target()
    recipient = {}
    if action == 'chat' or (action == 'dm' and fields['member_id'] == 'me'):
        guilds.destination(target, fields)
    else:
        if 'guild_id' in fields:
            raise WrongOrigin
        if action == 'send' and 'room_id' not in fields:
            raise InvalidRequest('invalid_fields', '请指定会话。')
        field = AUDIENCES[action].recipient
        recipient = {field: fields.pop(field)}
        target.expand(recipient)
    if resident and not target.origin:
        raise WrongOrigin  # A bare ID only makes sense with an explicitly chosen member.
    target.expand(fields)
    fields.update(recipient)
    if 'message_ids' in fields:
        fields['message_ids'] = tuple(fields['message_ids'])
    if isinstance(body, str):
        body = BytesIO(body.encode())  # A filled command never continues on stdin.
    return Letter(AUDIENCES[action](**fields), stdin if body is None else body, literal, target.origin)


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
