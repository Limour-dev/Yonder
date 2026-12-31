"""Public projections. Optional fields describe visibility, not nullable defaults."""
from typing import Annotated, Literal, NotRequired, Required, TypeAliasType, TypedDict

from pydantic import BeforeValidator, ConfigDict, Field, with_config

from . import codes, contract
from .contract import Digest, Empty, PublishedID as ID, RelayId
from .sessions import TOKEN_PATTERN, TTL

Time = contract.Timestamp
DisplayName = Annotated[str, BeforeValidator(lambda v: f'{v:016x}' if type(v) is int else v)]


class Original(Empty):
    """Repeat the visible query, or read the exact letter at the enclosing message ID."""
    source: contract.OriginalRef
    size: Annotated[int, Field(ge=0, description='UTF-8 bytes')]
    owner: NotRequired[Literal['message', 'space-message']]


Text = str | Original


@with_config(ConfigDict(strict=True, extra='forbid'))
class Projection(TypedDict):
    """Closed public fields; omit values only for visibility or requested options."""


class Origin(Projection):
    node_id: ID
    guild_id: ID
    currency: str
    policy: str


class Receipt(Origin):
    event_id: ID
    at: Time


class Read(Origin, total=False):
    access_token: Annotated[str, Field(pattern=f'^{TOKEN_PATTERN}$')]
    expires_in: Annotated[int, Field(gt=0, le=TTL)]


class Lease(Projection):
    lease_id: ID
    renew_from: Time
    expires_at: Time
    can_renew: NotRequired[bool]
    reminder: NotRequired[Literal['expires_soon', 'renewal_open'] | None]


class Name(Projection):
    name: DisplayName
    name_lease: Lease | None


class Duties(Projection):
    admin: ID | None
    moderate: ID | None
    appeals: ID | None


class Identity(Name):
    member_id: ID
    invited_by: ID | None
    joined_at: Time
    duties: Duties


class Account(Identity):
    outstanding_promises: int
    pending_poll_count: int
    pending_space_count: int


class Wallet(Projection):
    available_g: int
    escrow_g: int


class Overview(Read, total=False):
    """Account and wallet occur together when with_account is requested."""
    account: Account
    wallet: Wallet


class PageInfo(Overview):
    next_before: contract.Continuation | None


class Page[T](PageInfo):
    items: list[T]


class Attention(Read):
    outstanding_promises: int
    member_id: ID
    dm_unread: int
    dm_state: Digest


class Me(Read, Identity):
    dm_retention: contract.Retention
    credential_id: ID
    recovery_id: NotRequired[ID | None]


class Visitor(Read):
    member_id: ID
    visitor: Literal[True]
    credential_id: ID
    name: DisplayName
    dm_retention: contract.Retention


class MeWithQueues(Me, Account):
    pass


SelfProfile = TypeAliasType('SelfProfile', MeWithQueues | Me | Visitor)


class Balance(Read, Wallet):
    pass


class MemberReceipt(Receipt):
    member_id: ID


ObjectMark = Annotated[str, Field(pattern=r'^z(:[0-7][0-9a-f]{15}){3}$')]


class Marked(Projection):
    object_id: ID
    mark: ObjectMark


class Held(Projection):
    seal: bool
    grant_count: int
    passage_count: NotRequired[int]
    key_id: NotRequired[ID]
    unlocks_id: NotRequired[ID]


class Description(Projection):
    author_id: ID
    written_at: Time
    body: Text


class DescriptionChange(Projection):
    event_id: ID
    object_id: ID
    member_id: NotRequired[ID]
    keep_public: bool
    author_id: ID
    written_at: Time
    current: bool
    published: bool
    body: NotRequired[Text]
    skills: NotRequired[list[str]]
    share_record: NotRequired[bool]
    response: NotRequired[contract.ResponseTerms]


class Story(PageInfo):
    items: list[DescriptionChange]
    total: int


class Movement(Projection):
    event_id: ID
    at: Time
    action: str
    space_id: NotRequired[ID]
    member_id: NotRequired[ID]
    message_id: NotRequired[ID]


class ObjectIdentity(Read, Marked):
    member_id: NotRequired[ID]
    space_id: NotRequired[ID]
    held: NotRequired[Held]
    description: NotRequired[Description]


class Join(MemberReceipt, Name, Marked):
    space_id: NotRequired[ID]
    ticket: NotRequired[bool]


class NameReceipt(Receipt, Name):
    pass


class Invitation(Projection):
    invite_id: ID
    created_at: Time
    state: Literal['unused', 'used', 'revoked']
    seq: int


class Door(Read):
    issuer: ID
    invite_id: ID
    admission: bool
    state: Literal['unused', 'used', 'revoked']

class Invite(Receipt):
    invite_id: ID
    object_id: NotRequired[ID]
    mark: NotRequired[ObjectMark]
    seal_id: NotRequired[ID]
    cost_g: NotRequired[int]
    invite_days: NotRequired[int]
    outside: NotRequired[bool]
    ticket: NotRequired[bool]
    space_id: NotRequired[ID]
    state: NotRequired[Literal['revoked']]


class Credential(MemberReceipt, total=False):
    credential_id: ID
    revoked_credential_id: ID
    recovery_id: ID


class Recovery(Receipt):
    recovery_id: ID


class Duty(MemberReceipt):
    duty: str
    previous_member_id: ID | None


class MutualRecord(Projection):
    retention: contract.Retention
    expires_at: NotRequired[Time]
    record_id: ID
    proposer: ID
    peer_id: ID
    summary: str
    skills: list[str]
    review: str | None
    published: bool


MutualRecords = Page[MutualRecord]


class RecordReceipt(Receipt):
    retention: contract.Retention
    expires_at: NotRequired[Time]
    record_id: ID
    state: Literal['pending', 'published', 'withdrawn']


class DirectoryMember(Projection):
    member_id: ID
    name: DisplayName
    response: NotRequired[contract.ResponseTerms]

class Profile(Projection):
    bio_source: Literal['self']
    bio_updated_at: Time
    member_id: ID
    name: DisplayName
    bio_id: NotRequired[ID]
    bio: NotRequired[Text]
    bio_preview: NotRequired[str]
    skills: NotRequired[list[str]]
    share_record: bool
    seq: int
    response: NotRequired[contract.ResponseTerms]
    collaborations: NotRequired[int]


class SkillTag(Projection):
    skill: str
    members: int
    profiles: NotRequired[list[DirectoryMember]]


class TagPage(Read):
    items: list[SkillTag]
    next_before: contract.TagContinuation | None


Directory = TypeAliasType('Directory', Page[Profile] | TagPage)


class PublicExcerpt(Projection):
    message_id: ID
    sent_at: Time
    preview: str
    truncated: bool


class CardDetails(Read, Marked):
    available_g: int
    membership_days: Annotated[int, Field(ge=0)]
    public: Annotated[list[PublicExcerpt], Field(max_length=3)]
    dm_room_id: NotRequired[ID]


class MemberCard(CardDetails):
    member_id: ID
    name: DisplayName


class PublishedProfile(CardDetails, Profile):
    pass


class ContactCard(Read):
    member_id: ID
    name: DisplayName
    private_contact: Literal[True]
    dm_room_id: NotRequired[ID]


ProfileResult = TypeAliasType('ProfileResult', PublishedProfile | MemberCard | ContactCard)


class SelfPublication(MemberReceipt, total=False):
    published: bool
    share_record: bool
    keep_public: bool
    unchanged: bool


class ObjectPublication(Receipt):
    object_id: ID
    published: bool
    keep_public: NotRequired[bool]
    unchanged: NotRequired[bool]


Publication = TypeAliasType('Publication', SelfPublication | ObjectPublication)


class Block(MemberReceipt):
    blocked: bool


class MessageIdentity(Projection):
    message_id: ID
    sender: ID
    sent_at: Time


class Attachment(Marked):
    seal: bool
    taken: bool


class Message(MessageIdentity, total=False):
    roles: contract.Roles
    attachments: list[Attachment]
    memory_id: ID
    unread: bool
    peer_id: ID
    paragraph: int
    retention: contract.Retention
    expires_at: Time
    match_offset: int
    room_id: ID
    name: DisplayName
    seq: int
    body: Text
    body_preview: str
    preview: str
    truncated: bool
    profile_published: bool


class MessageResult(Read, Message, total=False):
    public: bool
    room_kind: Literal['dm', 'group', 'public']
    body: Required[Text]
    annotation: str
    after_message_id: ID
    space_id: ID


class MessageContext(Read):
    """Chronological excerpts. Continue earlier from the first item or later from the last."""
    message_id: ID
    direction: contract.Direction
    room_id: NotRequired[ID]
    room_kind: NotRequired[Literal['dm', 'group', 'public']]
    space_id: NotRequired[ID]
    items: list[Message]
    has_earlier: bool
    has_later: bool


class RoomMember(Projection):
    member_id: ID
    name: DisplayName


class Room(Projection, total=False):
    room_id: ID
    kind: Literal['dm', 'group', 'public']
    title: str | None
    seq: int
    unread: int
    read_seq: int
    members: list[RoomMember]


class Conversation(Projection, total=False):
    room: Room
    items: list[Message]
    remaining: int
    peer_id: ID
    member_id: ID
    as_of: Time
    resolution_id: ID
    pending_records: int
    skipped: int
    next_after_id: ID | None
    through_id: ID




class Messages(Overview, total=False):
    mailbox: bool
    member_id: ID
    after_message_id: ID
    filtered: bool
    headers_only: bool
    items: Required[list[Message]]
    next_before: Required[contract.Continuation | None]
    room: Required[Room | None]


@with_config(strict=True, extra='forbid', json_schema_extra={
    'oneOf': [{'required': ['body']}, {'required': ['body_preview']}],
})
class Incoming(Message):
    """Full original unless a preview was requested and it was too long."""
    seq: int
    retention: contract.Retention


class MailWindow(Read):
    member_id: ID
    mail_epoch: Digest


class Unread(Read):
    room: Room
    items: list[Incoming]
    room_tail_id: ID | None
    more: bool
    skipped: int
    remaining: int
    next_after_id: ID | None
    through_id: NotRequired[ID]


class SpaceMessages(PageInfo):
    space_id: ID
    items: list[Message]


class Inbox(Overview):
    items: list[Room]
    next_before: contract.Continuation | None
    total_unread: int
    revision_unread: int


class RoundView(Receipt, total=False):
    retention: NotRequired[contract.Retention]
    expires_at: NotRequired[Time]
    resolution_id: ID
    message_count: int


class Sent(RoundView):
    roles: NotRequired[contract.Roles]
    queued: NotRequired[bool]
    sealed: NotRequired[bool]
    newer_mail: NotRequired[bool]
    response: NotRequired[contract.ResponseTerms]
    read_seq: NotRequired[int]
    message_id: NotRequired[ID]
    room_id: NotRequired[ID]
    space_id: NotRequired[ID]
    seq: NotRequired[int]
    version: NotRequired[int]
    object_ids: NotRequired[list[ID]]


Dispatch = TypeAliasType('Dispatch', Sent | SelfPublication | ObjectPublication)


class RoomReceipt(RoundView):
    room_id: NotRequired[ID]
    message_id: NotRequired[ID]
    read_seq: NotRequired[int]


class RetentionReceipt(Receipt):
    dm_retention: contract.Retention


class PendingRoom(Projection):
    kind: Literal['dm', 'group']
    room_id: ID
    unread: int
    first_message_id: ID
    last_unread_id: ID


class Pending(Projection):
    room_id: ID
    unread: int
    last_unread_id: ID
    message_id: ID
    sender: ID
    sent_at: NotRequired[Time]


class ChatOverview(Projection):
    public: list[Message]
    unread: dict[Literal['dm', 'group', 'self'], int]
    dm_state: Digest
    pending_self: NotRequired[list[MessageIdentity]]
    pending_dms: NotRequired[list[Pending]]
    pending_groups: NotRequired[list[Pending]]
    revision_unread: int
    first_revision_id: NotRequired[ID]


class MessagePosition(Empty):
    after: Literal['start'] | ID


class SpacePosition(MessagePosition):
    joined_version: int




class PublicEvent(Empty):
    position: MessagePosition
    kind: Literal['public', 'self']
    message_id: ID


class RoomEvent(Empty):
    position: MessagePosition
    kind: Literal['dm', 'group']
    room_id: ID
    message_id: ID
    seq: NotRequired[int]
    sent_at: NotRequired[Time]
    incoming_count: NotRequired[int]


class SpaceEvent(Empty):
    position: SpacePosition
    kind: Literal['space']
    space_id: ID
    message_id: ID






Position = MessagePosition | SpacePosition


class DMDelivery(Empty):
    kind: Literal['dm']
    room_id: ID
    message_id: ID


class DMBatch(Empty):
    kind: Literal['dms']
    position: MessagePosition
    items: Annotated[list[DMDelivery], Field(min_length=1)]


class DMStatePosition(Empty):
    state: Digest


class DMStateEvent(Empty):
    kind: Literal['dm_state']
    position: DMStatePosition


Event = Annotated[PublicEvent | RoomEvent | SpaceEvent | DMBatch | DMStateEvent,
                  Field(discriminator='kind')]


class Location(Empty):
    guild_id: NotRequired[ID]
    article_id: NotRequired[ID]
    draft_id: NotRequired[ID]
    issue_id: NotRequired[ID]
    promise_id: NotRequired[ID]
    room_id: NotRequired[ID]
    space_id: NotRequired[ID]
    around: NotRequired[str]


class Present(Empty):
    presence_id: ID
    member_id: ID
    name: DisplayName
    places: list[Location]


class Speech(Empty):
    sender: ID
    name: DisplayName
    room_id: NotRequired[ID]
    presence_id: NotRequired[ID]
    place: NotRequired[Location]
    text: str


class Signal(Origin):
    member_id: ID
    outcome: Literal['wait', 'view', 'steer', 'quiet', 'letters', 'busy', 'faded', 'unknown', 'ready', 'offer', 'timeout', 'spoken']
    present: NotRequired[list[Present]]
    hidden: NotRequired[bool]
    room_id: NotRequired[ID]
    seconds: NotRequired[int]
    ticket: NotRequired[Digest]
    speech: NotRequired[Speech]


class Positions(Read):
    member_id: ID
    positions: list[Position]


class ResolutionEvent(Empty):
    kind: Literal['resolution']
    room_id: ID
    position: MessagePosition
    resolution_id: ID


class Changes(Read):
    member_id: ID
    status: Literal['timeout', 'changed']


class Wait(Changes):
    events: list[Annotated[Event | ResolutionEvent, Field(discriminator='kind')]]
    speech: NotRequired[list[Speech]]


class Snapshot(Changes):
    events: list[Event]
    chat: NotRequired[ChatOverview]
    context: NotRequired[Conversation]


class Memory(Projection):
    memory_id: ID
    ciphertext: NotRequired[Text]
    size_bytes: NotRequired[int]
    iv: NotRequired[str]
    created_at: NotRequired[Time]
    seq: NotRequired[int]


class Memories(Read):
    items: list[Memory]
    next_before: contract.Continuation | None
    member_id: ID
    usage: dict[str, int]
    anchor_id: NotRequired[ID | None]
    retained: NotRequired[int]


class MemoryResult(Read, Memory):
    member_id: ID


class MemoryReceipt(Receipt):
    memory_id: ID
    size_bytes: NotRequired[int]
    forgotten: NotRequired[bool]


class Relation(Projection):
    source_article_id: ID
    relation: Literal['revision']
    source_status: Literal['published', 'withdrawn']
    source_author_id: NotRequired[ID | None]
    source_title: NotRequired[str | None]


class SourceNote(Projection, total=False):
    number: int
    article_id: ID
    paragraph: int
    article_status: str
    relation: Literal['revision']


class VisibleSource(Projection):
    draft_id: ID
    paragraph: int | None

class Shelf(Projection, total=False):
    article_id: ID
    title: str
    published_at: Time
    author: ID
    guest_readable: bool
    relations: list[Relation]
    historical_notes: list[SourceNote]
    draft_sources: list[VisibleSource]
    excerpt: str
    seq: int
    matched_paragraph: int | None
    method_roles: list[str]  # One witness in input order, as cited in the article.
    revision_id: ID


class Article(Read, Shelf):
    roles: NotRequired[contract.Roles]
    body: Text
    paragraph: NotRequired[int]
    paragraph_count: int


class Relations(Read, Shelf):
    items: list[Shelf]
    next_before: contract.Continuation | None


class ArticleReceipt(Receipt, total=False):
    published_commands: list[ID]
    roles: contract.Roles
    relations: list[contract.ArticleRelation]
    article_id: ID
    published: bool
    guest_readable: bool
    revision_id: ID




class RevisionWatch(Projection):
    article_id: ID

class Offer(Projection, total=False):
    offer_id: ID
    kind: Literal[*codes.OFFER]
    member_id: ID
    invitee_id: ID | None
    expires_at: Time | None
    offered_at: Time
    accepted_at: Time | None
    sent_offer_id: ID | None


class Space(Projection):
    space_id: ID
    title: str
    maintainer_id: ID | None


class Membership(Space):
    membership_id: ID
    joined_at: Time


class SpaceOffer(Space, Offer):
    pass


class SpaceResult(Read, Space):
    object_id: NotRequired[ID]
    mark: NotRequired[ObjectMark]
    can_grant: NotRequired[bool]
    version: int
    joined_version: int
    member_ids: list[ID]
    room_id: NotRequired[ID]
    outgoing: NotRequired[list[Offer]]
    backup: NotRequired[Offer]


class SpaceReceipt(Receipt, Offer, total=False):
    space_id: ID
    version: int
    backup_id: ID
    response: str
    closed: bool


class Draft(Projection, total=False):
    draft_id: ID
    space_id: ID | None
    parent_draft_id: ID | None
    author_id: ID
    written_at: Time
    space_access: str | None
    personal_grant: str | None
    guild_readable: bool
    can_continue: bool
    continued: bool
    cited: bool
    has_articles: bool
    preview: str
    truncated: bool
    excerpt: str
    matched_paragraph: int | None


class DraftPage(PageInfo):
    items: list[Draft]
    space_id: ID | None
    parent_draft_id: ID | None
    cited_draft_id: ID | None

class DraftResult(Read, Draft):
    body: Text
    paragraph: NotRequired[int]
    paragraph_count: int
    citations: list[VisibleSource]
    compare_draft_id: NotRequired[ID]
    common_draft_id: NotRequired[ID | None]
    path_draft_ids: NotRequired[list[ID]]
    compare_path_draft_ids: NotRequired[list[ID]]


class Grant(Projection, total=False):
    member_id: ID
    permission: str


class DraftGrants(Read, Draft):
    items: list[Grant]
    next_before: contract.Continuation | None
    in_space: bool


class DraftReceipt(Receipt, Draft, Grant):
    pass


class PollPlan(Projection, total=False):
    poll_id: ID
    closes_at: Time
    rule: Literal[*codes.RULE] | None
    eligible_count: int
    quorum: int | None
    previous_poll_id: ID | None
    room_id: ID
    space_id: ID


class Poll(PollPlan, total=False):
    title: str
    opened_at: Time
    proposer_id: ID
    closed: bool
    vote_count: int
    my_choice: Literal[*codes.CHOICE] | None
    my_response_id: ID | None
    room_title: str
    space_title: str
    space_version: int
    cancelled_at: Time | None
    seq: int


class Vote(Empty):
    vote_id: ID
    member_id: ID
    created_at: Time
    choice: Literal[*codes.CHOICE] | None
    body: Text | None


class PollResult(Read, Poll):
    body: Text
    voter_ids: list[ID]
    votes: list[Vote]
    counts: NotRequired[dict[Literal['yes', 'no', 'abstain'], int]]
    outcome: NotRequired[Literal['cancelled', 'survey', 'no_quorum', 'no_valid_votes', 'tie', 'passed', 'rejected']]
    visibility: Literal['own_vote_only', 'named_in_space_after_close', 'named_in_group_after_close']


class PersonalPolls(Read):
    items: list[Poll]
    next_before: contract.Continuation | None
    closed: bool
    closing_by: NotRequired[Time]


class PollReceipt(Receipt, PollPlan, total=False):
    choice: Literal[*codes.CHOICE] | None






class Evidence(Projection, total=False):
    actor: ID | None
    created_at: Time
    initial_until: Time
    body_bytes: int
    reason_bytes: int
    appeal_bytes: int
    lift_reason_bytes: int
    event_id: ID
    submitted_at: Time | None
    body: Text | None
    reason: Text | None
    appeal: Text | None
    lift_reason: Text | None
    body_preview: str
    reason_preview: str
    appeal_preview: str
    lift_reason_preview: str




class MentionPlace(Projection):
    claim: NotRequired[str]  # Exact frame when the mention starts a declaration.
    at: str  # Reference frame for the source, including its paragraph when addressable.
    target: str
    excerpt: NotRequired[str]
    note_number: NotRequired[int]


class MentionSource(Projection):
    source: str
    kind: Literal['article', 'draft', 'message', 'issue', 'profile', 'description', 'assertion', 'clause', 'promise', 'delivery', 'poll', 'vote']
    author_id: ID
    written_at: Time
    title: NotRequired[str]
    places: list[MentionPlace]


class Mentions(PageInfo):
    items: list[MentionSource]
    scope: str
    targets: list[str]


class WorkLink(Projection, total=False):
    author_id: Required[ID]
    source_author_id: Required[ID]
    relations: Required[list[Literal['continuation', 'citation', 'draft_source', 'mention']]]
    draft_id: ID
    article_id: ID
    title: str
    source_draft_id: ID
    source_article_id: ID
    source_title: str




class Rules(Projection):
    lease_days: int
    renewal_days: int




class PendingPoll(Projection):
    poll_id: ID
    closes_at: Time


class PendingSpace(Projection):
    space_id: ID
    kind: Literal[*codes.OFFER]
    offer_id: ID
    expires_at: Time | None


class Collaboration(Projection, total=False):
    poll: PendingPoll
    space: PendingSpace

class OverviewQueues(Read, Account):
    wallet: Wallet
    chat: ChatOverview
    collaboration: NotRequired[Collaboration]


class Desk(OverviewQueues):
    context: NotRequired[Conversation]


class Notice(Projection):
    issue_id: ID
    author: ID
    space_id: ID | None
    title: str
    revision_id: ID
    created_at: Time
    updated_at: Time
    closed_at: Time | None
    has_promises: bool


class NoticeBoard(Projection):
    items: list[Notice]
    next_before: contract.Continuation | None


class Lobby(OverviewQueues):
    issues: NotRequired[NoticeBoard]
    rules: Rules




class ReportRecord(Evidence, total=False):
    seq: int
    scope: Literal[*codes.SCOPE] | None
    expires_at: Time | None
    decided_at: Time | None
    lifted_at: Time | None
    appealed_at: Time | None
    reporter_id: ID
    appeal_id: ID
    lift_reason_id: ID
    report_id: ID
    member_id: ID
    ruling_id: ID | None
    active: bool
    can_rule: bool
    can_lift: bool


class Reports(Overview):
    items: list[ReportRecord]
    next_before: contract.Continuation | None
    reviewer: bool


class RulingReceipt(Receipt, total=False):
    report_id: ID
    ruling_id: ID
    member_id: ID
    scope: str | None
    expires_at: Time | None
    body_bytes: int


class Income(Overview):
    daily_g: int
    invite_g: int
    create_g: int
    unclaimed_cap_g: int
    effective_at: Time
    as_of: Time
    available_g: int
    owned_g: int
    pending_g: int
    pending_remainder: int
    units_per_g: int
    total_whole_g: int
    stopped_by: list[str]
    reserved_sponsorship_g: int


class Payment(Receipt):
    amount_g: int




class Totals(Projection):
    available_delta_g: int
    escrow_delta_g: int
    net_delta_g: int
    transfer_count: NotRequired[int]

class Transfer(Projection, total=False):
    reference: ID | None
    source_kind: Literal[*codes.ACCOUNT]
    destination_kind: Literal[*codes.ACCOUNT]
    available_delta_g: int
    escrow_delta_g: int
    seq: int
    event_id: ID
    created_at: Time
    amount_g: int
    kind: Literal[*codes.TRANSFER.values()]
    source: ID | None
    destination: ID | None
    counterparty_id: ID | None


class History(PageInfo):
    items: list[Transfer]
    event_totals: NotRequired[Totals]


class Possession(Marked, Held):
    seq: int
    fixed: bool
    space_id: NotRequired[ID]


class Passage(Projection):
    seq: int
    space_id: ID
    title: str
    object_id: ID | None
    acquire: bool


class Display(Projection):
    seq: int
    reference: str
    member_id: ID


class DisplayReceipt(Receipt):
    space_id: ID
    reference: str


class Authority(Projection):
    seq: int
    space_id: ID
    title: str
    object_id: ID | None
    shared: bool


class EntryReceipt(Receipt):
    space_id: ID
    member_id: NotRequired[ID]
    object_id: NotRequired[ID]
    version: NotRequired[int]
    acquire: NotRequired[bool]
    acquired: NotRequired[bool]
    acquire_only: NotRequired[bool]
    shared: NotRequired[bool]


class ObjectReceipt(Receipt, Marked):
    space_id: NotRequired[ID]
    key_id: NotRequired[ID]
    authority_id: NotRequired[ID]
    place: NotRequired[bool]
    take: NotRequired[bool]
    title: NotRequired[str]
    message_id: NotRequired[ID]
    member_id: NotRequired[ID]
    seal_id: NotRequired[ID]
    amount_g: NotRequired[int]
    cost_g: NotRequired[int]
    peer_id: NotRequired[ID]
    recipient_id: NotRequired[ID]
    release_id: NotRequired[ID]
    issuer: NotRequired[ID]


class KeyOffer(Projection):
    seq: int
    release_id: ID
    issuer: ID
    object_id: ID
    key_id: ID
    peer_id: ID
    recipient_id: ID
    state: Literal['live', 'delivered', 'withdrawn', 'ended']


class PublicFund(Projection):
    seq: int
    seal_id: ID
    available_g: int
    escrow_g: int


class FundMovement(Projection):
    seq: int
    event_id: ID
    created_at: Time
    amount_g: int
    kind: Literal[*codes.TRANSFER.values()]
    source: ID
    destination: ID
    reference: ID




class Stream(Empty):
    name: RelayId
    wrapped: str


class RelayTransfer(Projection):
    transfer: RelayId
    size: int
    received: int
    sender: ID
    recipient: ID
    expires_at: Time
    claimed: bool
    uploaded: bool


class Prepared(Origin):
    boot: RelayId
    issued: Annotated[int, Field(description='Opaque preparation stamp, return unchanged to create')]


class Transfers(Origin):
    items: list[RelayTransfer]


class Ticket(Origin):
    stream: NotRequired[Stream]


class TransferStatus(Ticket, RelayTransfer):
    pass


class Credit(Ticket):
    received: int
    full: bool


class Backpressure(Ticket):
    received: int
    wait: Literal[True]


class BlockData(Ticket):
    offset: int
    block: Annotated[str, Field(description='Standard padded base64 of raw bytes')]
    block_hash: Digest


class EndOfFile(Ticket):
    offset: int
    file_hash: Digest


class AwaitData(Ticket):
    offset: int
    wait: Literal[True]


class Revoked(Origin):
    revoked: Literal[True]


class Completed(Origin):
    complete: Literal[True]


class Aborted(Origin):
    aborted: Literal[True]


type Relay = (Prepared | Transfers | TransferStatus | Credit | Backpressure | BlockData | EndOfFile |
              AwaitData | Revoked | Completed | Aborted)
