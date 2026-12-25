"""Public projections. Optional fields describe visibility, not nullable defaults."""
from typing import Annotated, Literal, NotRequired, Required, TypeAliasType, TypedDict

from pydantic import BeforeValidator, ConfigDict, Field, with_config

from . import awards, codes, contract
from .contract import Digest, Empty, PublishedID as ID, RelayId, TaskState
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
    invite: ID | None
    budget: ID | None
    moderate: ID | None
    appeals: ID | None


class ReviewCounts(Projection):
    submitted: int
    disputed: int


class DisputeCounts(Projection):
    incoming: int
    outgoing: int
    no_offer: int


class Identity(Name):
    member_id: ID
    invited_by: ID | None
    joined_at: Time
    duties: Duties


class Account(Identity):
    review_counts: ReviewCounts
    delivery_counts: ReviewCounts
    has_accepted_task: bool
    jury_count: int
    dispute_counts: DisputeCounts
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
    member_id: ID
    dm_unread: int
    dm_state: Digest
    opportunities: int
    submitted: int
    jury_count: int


class Me(Read, Identity):
    dm_retention: contract.Retention
    credential_id: ID
    recovery_id: NotRequired[ID | None]


class MeWithQueues(Me, Account):
    pass


SelfProfile = TypeAliasType('SelfProfile', MeWithQueues | Me)


class Balance(Read, Wallet):
    pass


class MemberReceipt(Receipt):
    member_id: ID


class Join(MemberReceipt, Name):
    grant_g: int


class NameReceipt(Receipt, Name):
    pass


class Invitation(Projection):
    invite_id: ID
    created_at: Time
    state: Literal['unused', 'used', 'revoked']
    seq: int


class Invite(Receipt):
    invite_id: ID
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
    closed_counts: NotRequired[dict[Literal['accepted', 'settled', 'abandoned', 'timed_out'], int]]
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


class ProfileResult(Read, Profile):
    pass


class Publication(MemberReceipt, total=False):
    published: bool
    share_record: bool
    unchanged: bool


class Block(MemberReceipt):
    blocked: bool


class MessageIdentity(Projection):
    message_id: ID
    sender: ID
    sent_at: Time
    reply_to_id: NotRequired[ID | None]


class Message(MessageIdentity, total=False):
    retention: contract.Retention
    expires_at: Time
    thread_id: ID
    follow_up: str
    reply_lines: contract.LineRanges
    item_excerpts: list[str]
    references: list[dict[Literal['member_id', 'message_id', 'article_id'], ID]]
    my_reply_id: ID
    sent_later: bool
    match_offset: int
    room_id: ID
    name: DisplayName
    seq: int
    body: Text
    body_preview: str
    preview: str
    truncated: bool
    profile_published: bool
    attempt_id: ID | None


class MessageResult(Read, Message, total=False):
    body: Required[Text]
    annotation: str
    since_attempt_id: ID
    outside_attempt_id: ID
    taken_at: Time
    after_message_id: ID
    relation: contract.MailRelation
    space_id: ID


class RoomMember(Projection):
    member_id: ID
    name: DisplayName


class Room(Projection, total=False):
    unread_by_label: dict[str, int]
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
    unread_ids: list[ID]
    remaining: int
    peer_id: ID
    member_id: ID
    as_of: Time
    resolution_id: ID
    pending_records: int
    skipped: int
    next_after_id: ID | None
    through_id: ID


class Context(Read):
    context: Conversation


class Messages(Overview, total=False):
    attempt_id: ID
    since_attempt_id: ID
    outside_attempt_id: ID
    after_message_id: ID
    relation: contract.MailRelation
    filtered: bool
    headers_only: bool
    taken_at: Time
    items: Required[list[Message]]
    next_before: Required[contract.Continuation | None]
    room: Required[Room | None]
    quotes: list[Message]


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
    discussion_unread: int
    revision_unread: int


class RoundView(Receipt, total=False):
    retention: NotRequired[contract.Retention]
    expires_at: NotRequired[Time]
    resolution_id: ID
    message_count: int
    thread_ids: list[ID]
    more_threads: bool


class Sent(RoundView):
    reply_lines: NotRequired[contract.LineRanges]
    item_excerpts: NotRequired[list[str]]
    newer_mail: NotRequired[bool]
    response: NotRequired[contract.ResponseTerms]
    thread_id: NotRequired[ID]
    read_seq: NotRequired[int]
    reply_to_id: NotRequired[ID]
    attempt_id: NotRequired[ID]
    message_id: ID
    room_id: NotRequired[ID]
    space_id: NotRequired[ID]
    seq: NotRequired[int]
    version: NotRequired[int]
    withdrawn: NotRequired[bool]


class RoomReceipt(RoundView):
    room_id: ID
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
    my_reply_id: NotRequired[ID]
    room_id: ID
    unread: int
    last_unread_id: ID
    message_id: ID
    sender: ID
    sent_at: NotRequired[Time]
    reply_to_id: NotRequired[ID]
    reply_item_count: NotRequired[int]
    unanswered: NotRequired[int]


class ChatOverview(Projection):
    public: list[Message]
    unread: dict[Literal['dm', 'group'], int]
    dm_state: Digest
    pending_dms: NotRequired[list[Pending]]
    pending_groups: NotRequired[list[Pending]]
    discussion_unread: int
    revision_unread: int
    first_discussion_id: NotRequired[ID]
    first_revision_id: NotRequired[ID]


class MessagePosition(Empty):
    after: Literal['start'] | ID


class SpacePosition(MessagePosition):
    joined_version: int


class TaskPosition(Empty):
    version: int
    state: TaskState


class PublicEvent(Empty):
    position: MessagePosition
    kind: Literal['public']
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


class DiscussionEvent(Empty):
    position: MessagePosition
    kind: Literal['discussion']
    post_id: ID


class TaskEvent(TaskPosition):
    position: TaskPosition
    kind: Literal['task']
    task_id: ID


Position = MessagePosition | SpacePosition | TaskPosition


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


Event = Annotated[PublicEvent | RoomEvent | SpaceEvent | DiscussionEvent | TaskEvent | DMBatch | DMStateEvent,
                  Field(discriminator='kind')]


class ProgressNote(Empty):
    text: str
    revision: Digest
    until: Time


class ProgressUpdate(Origin):
    member_id: ID
    status: Literal['updated']
    visible_until: NotRequired[Time]


class Positions(Read):
    member_id: ID
    positions: list[Position]


class NotePosition(Empty):
    after: Digest


class ProgressEvent(Empty):
    kind: Literal['progress']
    room_id: ID
    position: NotePosition
    note: ProgressNote


class ResolutionEvent(Empty):
    kind: Literal['resolution']
    room_id: ID
    position: MessagePosition
    resolution_id: ID


class RoomHint(Empty):
    room_id: ID
    response: NotRequired[contract.ResponseTerms]
    recent_letter: NotRequired[bool]


class Changes(Read):
    member_id: ID
    status: Literal['timeout', 'changed']


class Wait(Changes):
    events: list[Annotated[Event | ProgressEvent | ResolutionEvent, Field(discriminator='kind')]]
    room_hints: NotRequired[list[RoomHint]]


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


class Citation(Projection):
    number: NotRequired[int]
    cite_id: ID
    cite_post_id: NotRequired[ID | None]
    cite_post_status: NotRequired[Literal['none', 'published', 'withdrawn']]
    relation: Literal['citation', 'revision', 'response']
    cite_status: NotRequired[Literal['published', 'withdrawn']]
    source_author_id: NotRequired[ID | None]
    source_title: NotRequired[str | None]
    paragraph: NotRequired[int | None]


class VisibleSource(Projection):
    draft_id: ID
    paragraph: int | None

class Shelf(Projection, total=False):
    article_id: ID
    title: str
    published_at: Time
    author: ID
    guest_readable: bool
    discussion_count: int
    reply_count: int
    last_discussion_at: Time | None
    citations: list[Citation]
    draft_sources: list[VisibleSource]
    excerpt: str
    seq: int
    matched_paragraph: int | None
    cite_status: Literal['none', 'published', 'mixed', 'withdrawn']
    revision_id: ID


class Article(Read, Shelf):
    body: Text
    paragraph: NotRequired[int]
    paragraph_count: int


class Relations(Read, Shelf):
    relation: NotRequired[str]
    items: list[Shelf]
    next_before: contract.Continuation | None


class ArticleReceipt(Receipt, total=False):
    citations: list[contract.ArticleCitation]
    article_id: ID
    published: bool
    guest_readable: bool
    revision_id: ID


class Topic(Projection, total=False):
    paragraph: int | None
    article_id: ID
    discussion_id: ID
    kind: Literal['general', 'question', 'addition', 'challenge', 'verification']
    article_author_id: ID | None
    article_status: str
    last_post_id: ID
    last_post_at: Time
    author: ID
    reply_count: int
    withdrawn: bool
    excerpt: str
    unread: int
    first_post_id: ID


class PostIdentity(Projection):
    post_id: ID
    author: ID
    posted_at: Time


class DiscussionPost(PostIdentity, total=False):
    article_id: ID
    article_author_id: ID
    kind: str
    excerpt: str
    cite_post_article_id: ID | None
    cite_article_status: Literal['none', 'withdrawn', 'published']
    cite_post_status: Literal['none', 'withdrawn', 'published']
    discussion_id: ID
    withdrawn: bool
    body: Text
    body_preview: str
    paragraph: int | None
    reply_to_id: ID | None
    reply_to_author_id: ID | None
    cite_article_id: ID | None
    cite_post_id: ID | None


class Links(Read):
    article_id: ID
    items: list[DiscussionPost]
    next_before: contract.Continuation | None

class Discussion(Read, Topic, total=False):
    read_post_id: ID | None
    items: list[DiscussionPost]
    next_before: contract.Continuation | None
    opening: DiscussionPost
    more: bool


class PostResult(Read, Topic):
    post: DiscussionPost


class ArticleDraft(Read):
    cite_id: ID
    cite_post_id: ID


class Watch(Projection, total=False):
    watch_id: ID
    article_id: ID | None
    discussion_id: ID | None


class Watches(Read):
    items: list[Watch]
    next_before: contract.Continuation | None
    author_topics: str


class DiscussionReceipt(Receipt, Watch, total=False):
    reply_to_id: ID | None
    post_id: ID
    withdrawn: bool
    author_topics: str
    read_post_id: ID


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
    maintainer_id: ID


class Membership(Space):
    membership_id: ID
    joined_at: Time


class SpaceOffer(Space, Offer):
    pass


class SpaceResult(Read, Space):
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
    rule: Literal[*codes.RULE]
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
    room_title: str
    space_title: str
    space_version: int
    cancelled_at: Time | None
    seq: int


class Vote(Empty):
    vote_id: ID
    member_id: ID
    choice: Literal[*codes.CHOICE]
    reason: Text | None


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
    choice: Literal[*codes.CHOICE]


class WindowsRule(Projection):
    duration_seconds: int
    review_seconds: int
    attempt_limit_seconds: int
    execution_seconds: int
    open_seconds: int
    reopen_seconds: int


class Periods(WindowsRule):
    fallback_seconds: int
    appeal_seconds: int


class MemberFilter(Projection):
    target_member_id: ID | None
    excluded_member_ids: list[ID]


class Terms(WindowsRule):
    communication: NotRequired[dict[str, Text]]
    tags: NotRequired[list[str]]
    language: NotRequired[str]
    eligible: Literal['one_other_member', 'target_only', 'priority_then_open', 'open_except']
    priority_until: NotRequired[Time]
    priority_declined_at: NotRequired[Time]
    eligibility_scope: NotRequired[Literal['task_only']]
    has_exclusions: NotRequired[bool]
    member_filter: NotRequired[MemberFilter]
    official: NotRequired[awards.Official]
    sponsored_g: NotRequired[int]
    sponsorship_count: NotRequired[int]
    dispute: awards.Dispute
    arbitration: awards.ArbitrationRule
    subcontract: Literal[False] | awards.Subcontract
    window_rule: Literal['exclusive-window-v1']
    license_rule: awards.LicenseRule
    execution_until: Time
    open_until: Time
    non_delivery: Literal['refund_without_fault_v1']
    currency: Literal['G']
    delivery: Literal['text']
    rights: Literal['nonexclusive_use']
    contract_visibility: Literal['members']
    delivery_visibility: Literal['parties_and_pending_jurors_on_escalation']
    acceptance: Literal['manual_before_review_until_else_automatic_case']
    release: Literal['pay_reward_and_return_deposit_on_accept']
    deadline: Literal['exclusive_from_take_utc']
    timeout: Literal['return_deposit_without_fault']
    downtime: Literal['verified_outages_excluded']
    timer_stops: Literal['on_submit']
    cancellation: awards.Cancellation
    abandon: awards.Abandon
    extension: awards.Extension


class Change(Projection, total=False):
    task_id: ID
    version: int
    state: str
    attempt_id: ID | None


class KeywordMatch(Projection):
    keyword: str
    field: Literal['title', 'criteria']
    excerpt: NotRequired[str]


class Task(Change, total=False):
    deadline_at: Time | None
    first_posted_at: Time
    priority_until: Time | None
    priority_declined_at: Time | None
    official: awards.Official
    reason: Literal['target', 'keyword', 'priority', 'preference'] | None
    seen: bool
    dismissed: bool
    bookmark_id: ID | None
    eligible: str
    can_cancel: bool
    keyword_match: KeywordMatch
    reopened: bool
    title: str
    reward_g: int
    deposit_g: int
    publisher: ID
    parent_attempt_id: ID | None
    duration_seconds: int
    created_at: Time
    eligible_to_take: bool
    can_decline_priority: bool
    tags: list[str]
    language: str | None
    terms: Terms
    seq: int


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


class Attempt(Change, Evidence, total=False):
    publisher: ID
    parent_attempt_id: ID | None
    remaining_seconds: int
    can_cancel: bool
    taken_at: Time | None
    duration_seconds: int
    closing_event_id: ID | None
    closed_at: Time | None
    has_children: bool
    worker_reward_g: int
    deposit_returned_g: int
    funding_event_id: ID
    budget_id: ID
    publisher_funding_g: int
    publisher_refund_g: int
    publisher_spent_g: int
    sponsored_g: int
    official: awards.Official
    latest_offer_actor: ID | None
    review_expired: bool
    review_seconds_left: int
    open_until: Time
    disputed_at: Time
    offer_status: Literal['incoming', 'outgoing', 'no_offer']
    worker: ID | None
    title: str
    seq: int
    reward_g: int
    deposit_g: int
    deadline_at: Time | None
    review_until: Time | None
    pending_timeout: bool
    incoming_extension_seconds: int
    child_reviews: int


class SignedAttempt(Attempt):
    take_event_id: ID
    publisher: ID
    worker: ID
    attempt_id: ID
    task_id: ID
    version: int
    state: str
    worker_reward_g: int


class Cooperation(PageInfo):
    member_id: ID
    room_id: ID | None
    items: list[SignedAttempt]


class WorkLink(Projection, total=False):
    author_id: Required[ID]
    source_author_id: Required[ID]
    relations: Required[list[Literal['continuation', 'citation', 'draft_source', 'response']]]
    draft_id: ID
    article_id: ID
    title: str
    source_draft_id: ID
    source_article_id: ID
    source_title: str


Turnover = Annotated[str, Field(pattern='^[0-9]+$', description='Cumulative G, exact decimal')]
SignedG = Annotated[str, Field(pattern='^-?[0-9]+$', description='Signed G, exact decimal')]


class Unclosed(Projection):
    postings: int
    reviews: int
    publisher_funding_g: int


class ChildCost(Projection):
    seq: int
    task_id: ID
    attempt_id: ID | None
    title: str
    state: TaskState
    funding_event_id: ID
    closing_event_id: ID | None
    funding_g: int
    refund_g: int
    spent_g: int
    escrow_g: int


class ChildCosts(Projection):
    """Direct postings only. Totals cover all pages; use attempt with next_before for more."""
    items: list[ChildCost]
    next_before: contract.Continuation | None
    total_funded_g: Turnover
    total_refunded_g: Turnover
    total_spent_g: Turnover
    unclosed: Unclosed


class RewardPool(Projection):
    """Sources in the signed version. Carried stakes are not charged to this attempt."""
    status: Literal['held', 'released', 'carried']
    funding_event_id: NotRequired[ID]
    budget_id: NotRequired[ID]
    initial_funding_g: int
    initial_refund_g: int
    initial_spent_g: int
    initial_refund_to: NotRequired[Literal['publisher', 'budget', 'fund']]
    sponsored_g: int
    sponsor_refund_g: int
    sponsor_spent_g: int
    own_sponsored_g: int
    own_sponsor_refund_g: int


class Statement(Projection):
    """Personal flows including own reward funding and direct children, not just take/closing transfers.
    settled_net_g excludes outstanding stakes; wallet_delta_g also deducts those stakes.
    """
    role: Literal['worker', 'publisher']
    task_id: ID
    attempt_id: ID
    take_event_id: ID
    closing_event_id: ID | None
    pool: RewardPool
    worker_reward_g: int
    funding_g: int
    refund_g: int
    spent_g: int
    reward_escrow_g: int
    deposit_locked_g: NotRequired[int]
    deposit_returned_g: NotRequired[int]
    deposit_escrow_g: NotRequired[int]
    children: NotRequired[ChildCosts]
    settled_net_g: SignedG
    wallet_delta_g: SignedG
    escrow_g: int


class AttemptResult(Read, SignedAttempt, total=False):
    statement: Required[Statement]
    terms: Required[Terms]
    criteria: Required[Text]
    submission: Evidence
    failure: Evidence
    preview: bool
    license: awards.License
    closing: awards.Closing


class BallotRecord(Projection):
    juror: ID
    event_id: ID
    publisher_refund_g: int
    verdict: awards.Verdict
    created_at: Time
    body: NotRequired[Text]
    body_bytes: NotRequired[int]


class Initial(Projection):
    case_id: ID
    decision_id: ID
    publisher_refund_g: int | None
    appeal_until: Time
    expired: bool
    verdict: NotRequired[awards.Verdict]
    ballots: NotRequired[list[BallotRecord]]


class Panel(Projection):
    case_id: ID
    appeal_body: NotRequired[Text]
    appeal_body_bytes: NotRequired[int]


class JurorPanel(Panel):
    can_vote: Literal[True]
    release_at: Time


class PartyPanel(Panel):
    actor: ID | None
    created_at: Time
    initial: NotRequired[Initial]
    status: Literal['pending', 'split', 'appealable', 'awarded', 'fallback', 'settled', 'pending_release']
    vote_count: int
    verdict: NotRequired[awards.Verdict]
    upheld_initial: NotRequired[bool]
    ballots: NotRequired[list[BallotRecord]]
    panel_formed: bool
    departures: list[awards.Departure]

class Show(Overview, Task, total=False):
    task_id: Required[ID]
    title: Required[str]
    version: Required[int]
    state: Required[TaskState]
    terms: Required[Terms]
    reward_g: Required[int]
    deposit_g: Required[int]
    publisher: Required[ID]
    criteria: Required[Text]
    preview: bool
    worker: ID | None
    can_cancel: bool
    deadline_at: Time | None
    review_until: Time | None
    can_abandon: bool
    can_subcontract: bool
    sponsorship_open: bool
    jury_ready: bool
    pending_timeout: bool
    parent_task_id: ID
    parent_version: int
    submission: Evidence
    dispute: Evidence
    arbitration: JurorPanel | PartyPanel
    completed_at: Time | None
    cancelled_at: Time | None
    taken_at: Time | None
    initial_deadline_at: Time | None
    publisher_name: DisplayName
    worker_name: DisplayName | None
    next_extension: awards.NextExtension
    license: awards.License
    closing: awards.Closing
    statement: Statement
    auto_release: awards.Timer
    offer: awards.Offer
    review_seconds_left: int
    review_expired: bool


class WorkCounts(Projection):
    pending_timeout: int
    working: int


class Reviews(Projection):
    items: list[Attempt]
    counts: ReviewCounts
    next_before: contract.Continuation | None
    total: int


class Situation(Overview):
    as_of: Time
    work_counts: WorkCounts
    current: Attempt | None
    reviews: NotRequired[Reviews]


class Rules(Projection):
    contract: Periods
    lease_days: int
    renewal_days: int


class Tasks(Projection):
    items: list[Task]
    next_before: contract.Continuation | None


class WorkSummary(Projection):
    total: int
    counts: WorkCounts
    as_of: NotRequired[Time]
    first: Attempt | None
    next_working: NotRequired[Attempt | None]


class Reasons(Projection):
    target: int
    priority: int
    preference: int
    keyword: int


class AlertPointer(Projection):
    task_id: ID


class Alerts(Projection):
    total: int
    reason_counts: Reasons
    earliest_priority_until: NotRequired[Time]
    first: NotRequired[dict[Literal['keyword', 'priority', 'target', 'preference'], AlertPointer]]


class Window(Projection):
    count: int
    task_id: ID
    attempt_id: ID
    review_until: Time
    parent_attempt_id: NotRequired[ID]


class Queue(Projection, total=False):
    ready: Window
    upcoming: Window


class Windows(Projection):
    publisher: Queue
    worker: Queue
    children: NotRequired[Queue]


class DisputeWindow(Projection):
    role: Literal['publisher', 'worker']
    offer_status: Literal['incoming', 'outgoing', 'no_offer']
    count: int
    task_id: ID
    attempt_id: ID
    release_at: Time
    due: bool


class PendingJury(Projection):
    case_id: ID
    task_id: ID
    attempt_id: ID
    release_at: Time


class PendingDelegation(Projection):
    count: int
    task_id: ID
    permission: Literal[*codes.PERMISSION]
    delegation_id: ID
    attempt_id: ID
    principal_id: ID
    taken_at: Time
    expires_at: Time
    deadline_at: Time
    state: Literal['active', 'clock_error']


class PendingBounty(Projection):
    count: int
    entry_count: int
    bounty_id: ID
    review_until: Time
    state: str


class PendingPoll(Projection):
    poll_id: ID
    closes_at: Time


class PendingSpace(Projection):
    space_id: ID
    kind: Literal[*codes.OFFER]
    offer_id: ID
    expires_at: Time | None


class Collaboration(Projection, total=False):
    disputes: list[DisputeWindow]
    jury: PendingJury
    delegation: PendingDelegation
    bounty: PendingBounty
    poll: PendingPoll
    space: PendingSpace

class OverviewQueues(Read, Account):
    wallet: Wallet
    chat: ChatOverview
    work: WorkSummary
    opportunities: Alerts
    collaboration: NotRequired[Collaboration]
    review_windows: Windows


class Desk(OverviewQueues):
    context: NotRequired[Conversation]


class Lobby(OverviewQueues):
    tasks: NotRequired[Tasks]
    rules: Rules


class Transition(Projection, total=False):
    duration_seconds: int
    reward_g: int
    deposit_g: int
    deadline_at: Time | None
    review_seconds: int
    extension_seconds: int
    after_id: ID
    proposer_id: ID
    proposed_deadline_at: Time
    review_until: Time
    offer_id: ID


class TakeReceipt(Receipt):
    task_id: ID
    version: int
    attempt_id: ID
    state: Literal['working']
    reward_g: int
    deposit_g: int
    deadline_at: Time
    review_seconds: int
    jury_ready: bool


class TaskReceipt(Receipt, Task, Transition, total=False):
    fallback_seconds: int
    jury_ready: bool
    allow_subcontract: bool
    specified_terms: list[str]
    initial_until: Time
    release_at: Time
    license: awards.License
    verdict: awards.Verdict
    license_items: list[str]
    refund_g: int
    worker_reward_g: int
    extras_refund_g: int
    juror_id: ID
    reserve_id: ID | None
    case_id: ID | None
    decision_id: ID | None
    closing_event_id: ID
    offer_id: ID
    publisher_refund_g: int
    amount_g: int
    dismissed: bool
    seen: bool
    bookmark_id: ID


class Keyword(Projection):
    subscription_id: ID
    keyword: str


class Opportunities(Overview, Alerts):
    subscriptions: list[Keyword]
    preferences: contract.Filters
    items: list[Task]
    next_before: contract.Continuation | None
    new_total: int
    saved_total: int


class Subscription(Receipt, total=False):
    subscription_id: ID
    keyword: str
    preferences_set: bool


class Case(Projection):
    seq: int
    title: str
    publisher: ID
    worker: ID
    version: int
    release_at: Time
    case_id: ID
    attempt_id: ID
    task_id: ID


class Volunteer(Receipt):
    volunteering: bool


class Delegation(Projection, total=False):
    seq: int
    task_id: ID
    issued_at: Time
    taken_at: Time
    deadline_at: Time
    closing_event_id: ID | None
    title: str
    can_revoke: bool
    state: Literal['active', 'revoked', 'used', 'expired', 'stale', 'clock_error']
    reward_g: int
    deposit_g: int
    review_seconds: int
    duration_seconds: int
    extension_seconds: int | None
    delegation_id: ID
    principal_id: ID
    agent_id: ID
    attempt_id: ID
    permission: str
    expires_at: Time


class DelegationReceipt(Receipt, Delegation, Change, Transition):
    pass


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
    unclaimed_cap_g: int
    asset_limit_g: int
    gift_threshold_g: int
    effective_at: Time
    as_of: Time
    available_g: int
    owned_g: int
    pending_g: int
    pending_remainder: int
    units_per_g: int
    total_whole_g: int
    stopped_by: list[str]
    giftable_g: int
    reserved_sponsorship_g: int


class Payment(Receipt):
    amount_g: int
    member_id: NotRequired[ID]


class EventTask(Projection):
    action: str
    task_id: ID
    title: str
    version: int
    parent_attempt_id: ID | None
    attempt_id: ID | None
    current_version: int


class Totals(Projection):
    available_delta_g: int
    escrow_delta_g: int
    net_delta_g: int
    transfer_count: NotRequired[int]

class Transfer(Projection, total=False):
    reference: ID | None
    source_kind: Literal[*codes.ACCOUNT]
    destination_kind: Literal[*codes.ACCOUNT]
    deposit_returned_g: int
    publisher_refund_g: int
    publisher_spent_g: int
    sponsored_g: int
    event_task: EventTask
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
    statement: NotRequired[Statement]
    items: list[Transfer]
    event_task: NotRequired[EventTask]
    event_totals: NotRequired[Totals]
    task_totals: NotRequired[Totals]


class Budget(Projection, total=False):
    seq: int
    created_at: Time
    closing_event_id: ID | None
    closed_at: Time | None
    budget_id: ID
    title: str
    reviewer_id: ID
    authorizer_id: ID
    allocated_g: int
    available_g: int
    escrow_g: int
    spent_g: int
    released_g: int


class BudgetReceipt(Receipt, Budget, total=False):
    amount_g: int


class FundedTask(Projection):
    budget_id: ID
    seq: int
    task_id: ID
    state: TaskState
    version: int
    created_at: Time
    funding_event_id: ID
    closing_event_id: ID | None
    funding_g: int
    refund_g: int
    refund_to: ID | None
    escrow_g: int
    spent_g: int
    title: str
    reward_g: int


class BudgetResult(Overview):
    items: list[FundedTask]
    next_before: contract.Continuation | None
    budget: Budget


class Fund(Overview):
    escrow_g: int
    spent_g: int
    seed_event_id: ID | None
    items: list[Budget]
    next_before: contract.Continuation | None
    initial_g: int
    budgeted_g: int
    available_g: int


class BountyRules(Projection):
    rules: Literal['bounty-v1']
    entry_until: Time
    review_until: Time
    review: Literal['fifo_single_award']
    unawarded: Literal['refund_publisher']
    rights: Literal['nonexclusive_use_of_paid_entry_by_publisher']


class Bounty(Projection, total=False):
    criteria: Text
    criteria_preview: str
    seq: int
    publisher: ID
    created_at: Time
    closing_event_id: ID | None
    closed_at: Time | None
    terms: BountyRules
    license: awards.BountyGrant | None
    winner_id: ID | None
    winning_entry_id: ID | None
    bounty_id: ID
    title: str
    reward_g: int
    state: str


class Entry(Projection):
    seq: int
    author: ID
    created_at: Time
    rejection_id: ID | None
    entry_id: ID
    body: NotRequired[Text]
    rejection_reason: Text | None

class BountyResult(Overview, Bounty):
    criteria: Text
    review: NotRequired[Entry | None]
    my_entry: NotRequired[Entry | None]


class BountyReceipt(Receipt, Bounty, total=False):
    refund_g: int
    entry_id: ID
    seq: int
    winner_id: ID
    reason_bytes: int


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


class AttemptPage(PageInfo):
    items: list[Attempt]
    total: NotRequired[int]
    counts: NotRequired[dict[str, int]]
    next_working: NotRequired[Attempt | None]
    total_spent_g: NotRequired[Turnover]
    total_funded_g: NotRequired[Turnover]
    total_refunded_g: NotRequired[Turnover]
    unclosed: NotRequired[Unclosed]


class Board(PageInfo):
    items: list[Task]
    sort: NotRequired[Literal['reward', 'waiting', 'reopened']]
    sample_pool: NotRequired[int]
    tag_scope: NotRequired[Literal['no_preferred_tags', 'outside_preferences']]


class Jury(PageInfo):
    items: list[Case]
    volunteering: bool
