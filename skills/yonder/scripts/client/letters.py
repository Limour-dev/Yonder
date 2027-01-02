"""Resolve the audience before writing, and acknowledge only delivered originals."""
from contextlib import nullcontext
from dataclasses import dataclass, field
from http.client import HTTPException
from io import BytesIO
import secrets
from typing import BinaryIO

from . import brief, cli_writes, guilds, mail, memory_client
from .addresses import Address, WrongOrigin
from .cli_request import InvalidRequest


@dataclass(frozen=True, kw_only=True)
class Schedule:
    after_seconds: int | None = None
    on_sender_id: str | None = None
    unless_sender_id: str | None = None
    on_article_id: str | None = None
    match: str | None = None

    def fields(self):
        return {k: v for k, v in vars(self).items() if v is not None}


@dataclass(frozen=True, kw_only=True)
class Correspondence(Schedule):
    roles: list[dict] | None = None
    enclose: list[str] | None = None
    message_ids: tuple[str, ...] = ()
    eternity_g: int | None = None
    source_id: str | None = None
    resolve_through_id: str | None = None

    def fields(self):
        data = {k: v for k, v in vars(self).items() if v is not None and k not in ('message_ids',)}
        for name in ('message_ids',):
            if values := getattr(self, name):
                data[name] = list(values)
        return data


@dataclass(frozen=True)
class ToMember(Correspondence):
    member_id: str
    action = 'dm'
    recipient = 'member_id'


@dataclass(frozen=True)
class ToRoom(Correspondence):
    room_id: str
    invite_responses_seconds: int | None = None
    action = 'send'
    recipient = 'room_id'


@dataclass(frozen=True)
class ToCircle(Correspondence):
    member_ids: list[str]
    invite_responses_seconds: int | None = None
    action = 'send'
    recipient = 'member_ids'


@dataclass(frozen=True)
class ToInlet(Schedule):
    inlet_id: str
    owner_id: str
    audience_id: str
    version: int
    accept_history: str
    member_ids: list[str] | None = None
    roles: list[dict] | None = None
    invite_responses_seconds: int | None = None
    action = 'send'
    recipient = 'inlet_id'


@dataclass(frozen=True)
class ToSpace(Schedule):
    space_id: str
    to_right: str | None = None
    eternity_g: int | None = None
    source_id: str | None = None
    roles: list[dict] | None = None
    enclose: list[str] | None = None
    invite_responses_seconds: int | None = None
    action = 'send-space'
    recipient = 'space_id'



@dataclass(frozen=True)
class ToObject:
    object_id: str
    roles: list[dict] | None = None
    action = 'send-object'
    recipient = 'object_id'

    def fields(self):
        return {k: v for k, v in vars(self).items() if v is not None}

@dataclass(frozen=True)
class ToGuild(Schedule):
    roles: list[dict] | None = None
    action = 'chat'



AUDIENCES = {kind.action: kind for kind in (ToMember, ToRoom, ToSpace, ToObject, ToGuild)}


@dataclass(frozen=True)
class Letter:
    to: ToMember | ToRoom | ToCircle | ToSpace | ToGuild | ToInlet | ToObject
    source: BinaryIO | cli_writes.Original = field(repr=False)
    literal: bool = False
    origin: tuple[int, int] | None = None
    original_id: str | None = None

    def post(self, session, key, receipts):
        if isinstance(self.to, ToMember):
            status, me = session.membership
            if status != 200:
                return status, me
            if self.to.member_id in ('me', me['member_id']):
                if self.to.roles:
                    raise InvalidRequest('invalid_fields', '自寄信不向公会定义角色。')
                if self.to.enclose:
                    raise InvalidRequest('invalid_fields', '密封自寄信不能另附明文。')
                if self.original_id:
                    raise InvalidRequest('invalid_fields', '自寄信须在本地加密，不能直接复用原文。')
                if self.to.eternity_g:
                    raise InvalidRequest('invalid_fields', '自寄信不能寄物。')
                if isinstance(self.source, cli_writes.Original):
                    raise WrongOrigin  # A first reply to a visitor cannot be a note to self.
                fields = self.to.fields() | dict(member_id=me['member_id'])
                return memory_client.post(session, me, fields, key, self.literal, self.source, receipts)
        if self.original_id:
            data = self.to.fields() | dict(original_id=self.original_id)
            return cli_writes.submit(session, self.to.action, data, key, receipts)
        with self.original() as original:
            return cli_writes.submit(session, self.to.action, self.to.fields(), key, receipts, original)

    def original(self):
        if isinstance(self.source, cli_writes.Original):
            return nullcontext(self.source)  # Validated before making first contact.
        parcels = isinstance(self.to, (ToMember, ToSpace, ToRoom)) or bool(getattr(self.to, 'eternity_g', None))
        return cli_writes.prepare(self.to.action, self.source, literal=self.literal, parcels=parcels)


def compose(action, stdin, *, literal=False, body=None, resident=False, **fields):
    """Resolve the addressee first. A delivery condition can veto, never select, a route."""
    target = brief.Target()
    if action == 'send' and 'accept_history' in fields and 'room_id' in fields and 'inlet_id' not in fields:
        fields['inlet_id'] = fields.pop('room_id')
    model = ToInlet if action == 'send' and 'inlet_id' in fields else AUDIENCES[action]
    if model is ToRoom and 'member_ids' in fields and 'room_id' not in fields:
        model = ToCircle
    recipient = {}
    if action == 'chat' or (action == 'dm' and fields['member_id'] == 'me'):
        guilds.destination(target, fields)
        if action == 'dm':
            recipient['member_id'] = fields.pop('member_id')
    else:
        if 'guild_id' in fields:
            raise WrongOrigin
        if model is ToRoom and 'room_id' not in fields:
            raise InvalidRequest('invalid_fields', '请指定一段往来。')
        field = model.recipient
        recipient = {field: fields.pop(field)}
        target.expand(recipient)
    if resident and not target.origin:
        raise WrongOrigin  # A bare ID only makes sense with an explicitly chosen member.
    target.expand(fields)
    original_id = fields.pop('original_id', None)
    if original_id and body is not None:
        raise InvalidRequest('invalid_fields', '请选择正文或整份原文。')
    fields.update(recipient)
    if 'enclose' in fields:
        fields['enclose'] = [cli_writes.enclosure(code) for code in fields['enclose']]
    for name in ('message_ids',):
        if name in fields:
            fields[name] = tuple(fields[name])
    if isinstance(body, str):
        body = BytesIO(body.encode())  # A filled command never continues on stdin.
    try:
        destination = model(**fields)
    except TypeError:
        raise InvalidRequest('invalid_fields', '请核对收件人和投递选项。') from None
    return Letter(destination, stdin if body is None else body, literal, target.origin, original_id)


class ReadMarkError(OSError):
    result = dict(error='read_mark_unconfirmed', hint='originals already output; recheck unread counts before acknowledging')


def unread(session, query, commits, *, peek=False):
    """Freeze the exact originals before presentation replaces their IDs with short codes."""
    status, page = session.send(session.member, 'unread', query, '')
    if status != 200 or peek or not page['items']:
        return status, page
    room = query['room_id']
    if page['room']['room_id'] != room or not all(mail.complete(m) for m in page['items']):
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


def browse(encounter):
    """An explicit read owns a continuation. A wait always reads from the unread head."""
    data = encounter.data
    peek = data.pop('peek', False)
    resume = data.pop('continue_page', False)
    if resume and ('after_id' in data or 'through_id' in data):
        raise InvalidRequest('invalid_fields', '续读不用另选起止位置。')
    bookmark = encounter.bookmark('unread', dict(room=data['room_id'], peek=peek), resume)
    if resume:
        data.update(bookmark.cursor)
    from .cli_pages import gather
    all_pages = data.pop('all_pages', False)
    def fetch(query):
        return unread(encounter.session, query, encounter.seen, peek=peek)
    status, page = gather(fetch, data, all_pages, unread=True)
    if status == 200:
        position = dict(after_id=page.get('next_after_id'))
        if 'through_id' in data:
            position['through_id'] = data['through_id']
        bookmark.leave(position if position['after_id'] else None)
        page['can_continue'] = True
        if not peek and encounter.output.view in ('brief', 'scene'):
            page['auto_read'] = True
    return status, page
