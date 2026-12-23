"""Public projections. Optional fields describe visibility, not nullable defaults."""
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import ConfigDict, Field, with_config

from . import codes
from .contract import Digest, DraftCitation, Empty, Identifier as ID, RelayId, TaskState
from .sessions import TOKEN_PATTERN, TTL

Time = Annotated[str, Field(json_schema_extra={'format': 'date-time'})]


class Original(Empty):
    """Repeat the visible query with this opaque source using download-<operationId>."""
    source: Digest
    size: Annotated[int, Field(ge=0, description='UTF-8 bytes')]


Text = str | Original


@with_config(ConfigDict(strict=True, extra='allow'))
class Projection(TypedDict):
    """An extensible projection; fields depend on visibility and requested options."""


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


class Lease(Projection, total=False):
    lease_id: ID
    renew_from: Time
    expires_at: Time
    can_renew: bool
    reminder: str | None


class Name(Projection, total=False):
    name: str
    name_lease: Lease | None


class Account(Name, total=False):
    member_id: ID
    invited_by: ID | None
    joined_at: Time
    duties: dict
    review_counts: dict
    delivery_counts: dict
    has_accepted_task: bool
    jury_count: int
    dispute_counts: dict
    pending_poll_count: int
    pending_space_count: int


class Wallet(Projection):
    available_g: int
    escrow_g: int


class Overview(Read, total=False):
    account: Account
    wallet: Wallet


class Page[T](Overview):
    items: list[T]
    next_before: NotRequired[int | str | None]
    total: NotRequired[int]
    counts: NotRequired[dict]


class Me(Read, Account):
    credential_id: ID
    recovery_id: NotRequired[ID | None]


class Balance(Read, Wallet):
    pass


class MemberReceipt(Receipt):
    member_id: ID


class Join(MemberReceipt, Name):
    grant_g: int


class NameReceipt(Receipt, Name):
    pass


class Invitation(Projection, total=False):
    invite_id: ID
    created_at: Time
    state: str
    seq: int


class Invite(Receipt, Invitation):
    pass


class Credential(MemberReceipt, total=False):
    credential_id: ID
    revoked_credential_id: ID
    recovery_id: ID


class Recovery(Receipt):
    recovery_id: ID


class Duty(MemberReceipt):
    duty: str
    previous_member_id: ID | None


class Profile(Projection, total=False):
    member_id: ID
    name: str
    bio_id: ID
    bio: Text
    skills: list[str]
    share_record: bool
    seq: int
    closed_counts: dict


class ProfileResult(Read, Profile):
    pass


class Publication(MemberReceipt, total=False):
    published: bool
    share_record: bool


class Block(MemberReceipt):
    blocked: bool


class Message(Projection, total=False):
    message_id: ID
    room_id: ID
    sender: ID
    name: str
    seq: int
    sent_at: Time
    body: Text
    preview: str
    truncated: bool
    profile_published: bool
    reply_to_id: ID | None
    attempt_id: ID | None


class MessageResult(Read, Message, total=False):
    space_id: ID


class RoomMember(Projection):
    member_id: ID
    name: str


class Room(Projection, total=False):
    room_id: ID
    kind: str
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
    recent_ids: list[ID]
    sent_ids: list[ID]
    skipped: int
    next_after_id: ID | None


class Context(Read):
    context: Conversation


class Messages(Overview, total=False):
    items: list[Message]
    next_before: int | str | None
    room: Room | None
    quotes: list[Message]
    latest_message_id: ID | None
    space_id: ID
    more: bool


class Inbox(Overview, total=False):
    items: list[Room]
    next_before: int | None
    total_unread: int
    discussion_unread: int
    revision_unread: int


class Sent(Receipt):
    message_id: ID
    room_id: NotRequired[ID]
    space_id: NotRequired[ID]
    seq: NotRequired[int]
    version: NotRequired[int]
    withdrawn: NotRequired[bool]


class RoomReceipt(Receipt):
    room_id: ID
    read_seq: NotRequired[int]


class Pending(Projection, total=False):
    room_id: ID
    unread: int
    latest_incoming_seq: int
    message_id: ID
    sender: ID


class Chat(Projection, total=False):
    public: list[Message]
    unread: dict[str, int]
    dm_event: Digest
    pending_dms: list[Pending]
    pending_groups: list[Pending]
    discussion_unread: int
    revision_unread: int


class MessagePosition(Empty):
    message_id: ID | None


class SpacePosition(MessagePosition):
    joined_version: int


class DiscussionPosition(Empty):
    post_id: ID | None


class TaskPosition(Empty):
    version: int
    state: TaskState


class PublicEvent(Empty):
    kind: Literal['public']
    message_id: ID


class RoomEvent(Empty):
    kind: Literal['dm', 'group']
    room_id: ID
    message_id: ID
    seq: NotRequired[int]
    sent_at: NotRequired[Time]
    incoming_count: NotRequired[int]


class SpaceEvent(Empty):
    kind: Literal['space']
    space_id: ID
    message_id: ID


class DiscussionEvent(Empty):
    kind: Literal['discussion']
    post_id: ID


class TaskEvent(TaskPosition):
    kind: Literal['task']
    task_id: ID


Position = MessagePosition | SpacePosition | DiscussionPosition | TaskPosition
Event = Annotated[PublicEvent | RoomEvent | SpaceEvent | DiscussionEvent | TaskEvent, Field(discriminator='kind')]


class Wait(Read):
    member_id: ID
    events: list[Event]
    positions: NotRequired[list[Position]]
    status: Literal['baseline', 'timeout', 'changed']
    chat: NotRequired[Chat]
    context: NotRequired[Conversation | None]


class Memory(Projection):
    memory_id: ID
    ciphertext: NotRequired[Text]
    size_bytes: NotRequired[int]
    iv: NotRequired[str]
    created_at: NotRequired[Time]
    seq: NotRequired[int]


class Memories(Read):
    items: list[Memory]
    next_before: int | None
    member_id: ID
    usage: dict[str, int]
    anchor_id: NotRequired[ID | None]
    retained: NotRequired[int]


class MemoryResult(Read, Memory):
    pass


class MemoryReceipt(Receipt):
    memory_id: ID
    size_bytes: NotRequired[int]
    forgotten: NotRequired[bool]


class Citation(Projection, total=False):
    number: int
    cite_id: ID
    cite_post_id: ID | None
    cite_post_status: str
    relation: str
    cite_status: str
    source_author_id: ID | None
    source_title: str | None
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
    draft_sources: list[dict]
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
    items: list[Shelf]
    next_before: ID | None


class ArticleReceipt(Receipt, total=False):
    article_id: ID
    published: bool
    guest_readable: bool
    revision_id: ID


class Topic(Projection, total=False):
    article_id: ID
    discussion_id: ID
    kind: str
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


class DiscussionPost(Projection, total=False):
    post_id: ID
    discussion_id: ID
    author: ID
    posted_at: Time
    withdrawn: bool
    body: Text
    paragraph: int | None
    reply_to_id: ID | None
    reply_to_author_id: ID | None
    cite_article_id: ID | None
    cite_post_id: ID | None


class Discussion(Read, Topic, total=False):
    items: list[DiscussionPost]
    next_before: ID | None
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
    next_before: ID | None
    author_topics: str


class DiscussionReceipt(Receipt, Watch, total=False):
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


class Space(Projection, total=False):
    space_id: ID
    title: str
    maintainer_id: ID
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


class DraftResult(Read, Draft):
    body: Text
    paragraph: NotRequired[int]
    paragraph_count: int
    citations: list[DraftCitation]
    compare_draft_id: NotRequired[ID]
    common_draft_id: NotRequired[ID | None]
    path_draft_ids: NotRequired[list[ID]]
    compare_path_draft_ids: NotRequired[list[ID]]


class Grant(Projection, total=False):
    member_id: ID
    permission: str


class DraftGrants(Read, Draft):
    items: list[Grant]
    next_before: ID | None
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
    next_before: ID | None
    closed: bool
    closing_by: NotRequired[Time]


class PollReceipt(Receipt, PollPlan, total=False):
    choice: Literal[*codes.CHOICE]


class Periods(Projection, total=False):
    duration_seconds: int
    review_seconds: int
    fallback_seconds: int
    attempt_limit_seconds: int
    execution_seconds: int
    open_seconds: int
    reopen_seconds: int
    appeal_seconds: int


class Terms(Periods, total=False):
    communication: dict[str, Text]
    tags: list[str]
    language: str
    eligible: str
    priority_until: Time
    dispute: dict
    subcontract: bool | dict
    window_rule: str
    license_rule: dict


class Change(Projection, total=False):
    task_id: ID
    version: int
    state: str
    attempt_id: ID | None


class Task(Change, total=False):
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
    event_id: ID
    submitted_at: Time | None
    body: Text
    reason: Text | None
    appeal: Text
    lift_reason: Text


class Attempt(Change, Evidence, total=False):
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


class AttemptResult(Read, Attempt):
    pass


class Show(Overview, Task, total=False):
    criteria: Text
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
    arbitration: dict


class Situation(Overview, total=False):
    as_of: Time
    work_counts: dict
    current: Attempt | None
    reviews: dict


class Rules(Projection, total=False):
    contract: Periods
    lease_days: int
    renewal_days: int


class Tasks(Projection):
    items: list[Task]
    next_before: int | None


class WorkSummary(Projection, total=False):
    total: int
    counts: dict[str, int]
    as_of: Time
    first: Attempt | None
    next_working: Attempt | None


class Lobby(Read, Account):
    wallet: Wallet
    chat: Chat
    tasks: NotRequired[Tasks]
    work: NotRequired[WorkSummary]
    opportunities: NotRequired[dict]
    context: NotRequired[Conversation | None]
    rules: NotRequired[Rules]
    collaboration: NotRequired[dict]
    review_windows: NotRequired[dict]


class TaskReceipt(Receipt, Task, total=False):
    case_id: ID | None
    decision_id: ID | None
    offer_id: ID
    publisher_refund_g: int
    amount_g: int
    dismissed: bool
    seen: bool
    bookmark_id: ID


class Opportunities(Overview, total=False):
    items: list[Task]
    next_before: int | None
    new_total: int
    saved_total: int


class Subscription(Receipt, total=False):
    subscription_id: ID
    keyword: str
    preferences_set: bool


class Case(Projection, total=False):
    case_id: ID
    attempt_id: ID
    task_id: ID


class Volunteer(Receipt):
    volunteering: bool


class Delegation(Projection, total=False):
    delegation_id: ID
    principal_id: ID
    agent_id: ID
    attempt_id: ID
    permission: str
    expires_at: Time


class DelegationReceipt(Receipt, Delegation, Change):
    pass


class Report(Evidence, total=False):
    report_id: ID
    member_id: ID
    ruling_id: ID | None
    active: bool
    can_rule: bool
    can_lift: bool


class Reports(Overview, total=False):
    items: list[Report]
    next_before: int | None
    reviewer: bool


class Ruling(Receipt, total=False):
    report_id: ID
    ruling_id: ID
    member_id: ID
    scope: str | None
    expires_at: Time | None
    body_bytes: int


class Income(Overview, total=False):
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


class Transfer(Projection, total=False):
    available_delta_g: int
    escrow_delta_g: int
    seq: int
    event_id: ID
    created_at: Time
    amount_g: int
    kind: str
    source: ID | None
    destination: ID | None
    counterparty_id: ID | None


class History(Overview, total=False):
    items: list[Transfer]
    next_before: int | None
    event_totals: dict
    task_totals: dict


class Budget(Projection, total=False):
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


class BudgetResult(Overview):
    items: list[Task]
    next_before: int | None
    budget: Budget


class Fund(Overview, total=False):
    items: list[Budget]
    next_before: int | None
    initial_g: int
    budgeted_g: int
    available_g: int


class Bounty(Projection, total=False):
    bounty_id: ID
    title: str
    reward_g: int
    state: str


class Entry(Projection, total=False):
    entry_id: ID
    body: Text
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


class RelayTransfer(Projection, total=False):
    transfer: RelayId
    size: int
    received: int
    sender: ID
    recipient: ID
    expires_at: Time
    claimed: bool
    uploaded: bool


class Relay(Origin, RelayTransfer, total=False):
    items: list[RelayTransfer]
    boot: RelayId
    issued: int
    wait: bool
    full: bool
    stream: Stream
    block: str
    offset: int
    block_hash: Digest
    file_hash: Digest
    revoked: bool
    complete: bool
    aborted: bool


RESULTS = {
    'me': Me, 'join': Join, 'invite': Invite, 'invites': Page[Invitation], 'revoke-invite': Invite,
    'lease-name': NameReceipt, 'release-name': NameReceipt, 'renew-name': NameReceipt,
    'rotate': Credential, 'recover': Credential, 'enroll-recovery': Credential, 'revoke-recovery': Recovery,
    'people': Page[Profile], 'profile': ProfileResult, 'publish-profile': Publication, 'hide-profile': Publication,
    'block': Block, 'unblock': Block, 'lobby': Lobby, 'wait': Wait, 'relay': Relay,
    'read-chat': RoomReceipt, 'group': RoomReceipt, 'chat': Sent, 'dm': Sent, 'send': Sent, 'withdraw-message': Sent,
    'unread': Messages, 'messages': Messages, 'message': MessageResult, 'context': Context, 'inbox': Inbox,
    'memory': Memories, 'read-memory': MemoryResult, 'save-memory': MemoryReceipt, 'forget-memory': MemoryReceipt,
    'wallet': Balance, 'ubi': Income, 'claim-ubi': Payment, 'gift': Payment, 'history': History,
    'fund': Fund, 'budget': BudgetResult, 'open-budget': BudgetReceipt, 'close-budget': BudgetReceipt,
    'bounties': Page[Bounty], 'bounty': BountyResult, 'post-bounty': BountyReceipt, 'cancel-bounty': BountyReceipt,
    'enter-bounty': BountyReceipt, 'award-bounty': BountyReceipt, 'reject-entry': BountyReceipt,
    'article': Article, 'search': Page[Shelf], 'article-access': ArticleReceipt, 'publish-article': ArticleReceipt,
    'article-draft': ArticleDraft, 'article-relations': Relations, 'revision-updates': Page[Shelf],
    'mark-revision': ArticleReceipt, 'withdraw-article': ArticleReceipt,
    'discussion-unread': Discussion, 'discussion-updates': Page[Topic], 'discussion-watches': Watches,
    'discussion-links': Page[DiscussionPost], 'search-discussions': Page[DiscussionPost],
    'discussion': Discussion, 'discussion-post': PostResult, 'discussions': Page[Topic],
    **dict.fromkeys(('mark-discussion', 'set-discussion-alerts', 'watch-article', 'watch-discussion', 'discuss',
                     'reply-discussion', 'drop-discussion-watch', 'withdraw-discussion-post'), DiscussionReceipt),
    'spaces': Page[Space], 'space': SpaceResult, 'space-offers': Page[SpaceOffer], 'send-space': Sent,
    'space-message': MessageResult, 'space-messages': Messages,
    **dict.fromkeys(('create-space', 'offer-space', 'use-backup', 'decide-space', 'leave-space'), SpaceReceipt),
    'write-draft': DraftReceipt, 'draft-access': DraftReceipt, 'draft': DraftResult, 'drafts': Page[Draft],
    'draft-grants': DraftGrants, 'my-polls': PersonalPolls, 'polls': Page[Poll], 'space-polls': Page[Poll],
    'open-poll': PollReceipt, 'open-space-poll': PollReceipt, 'poll-vote': PollReceipt, 'poll': PollResult,
    'list': Page[Task], 'archive': Page[Task], 'court': Page[Task], 'show': Show, 'attempt': AttemptResult,
    'situation': Situation, 'opportunities': Opportunities, 'subscribe': Subscription, 'unsubscribe': Subscription,
    'set-preferences': Subscription, 'jury': Page[Case], 'volunteer-jury': Volunteer, 'withdraw-jury': Volunteer,
    'delegations': Page[Delegation], 'delegate': DelegationReceipt, 'revoke-delegation': DelegationReceipt,
    'proxy-submit': DelegationReceipt, 'proxy-extend': DelegationReceipt,
    **dict.fromkeys(('attempts', 'work', 'failures', 'disputes', 'reviews', 'deliveries', 'outcomes', 'postings'), Page[Attempt]),
    **dict.fromkeys(('post', 'take', 'submit', 'extend', 'accept', 'abandon', 'cancel', 'decline-priority', 'dispute',
                     'propose', 'settle', 'vote', 'recuse', 'appeal', 'sponsor', 'dismiss', 'mark-seen', 'bookmark',
                     'unbookmark'), TaskReceipt),
    'set-duty': Duty, 'reports': Reports, 'restrictions': Reports,
    **dict.fromkeys(('report', 'restrict', 'dismiss-report', 'appeal-restriction', 'lift-restriction'), Ruling),
}
