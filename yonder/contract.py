"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from functools import cache
from itertools import combinations
from typing import Annotated, Literal, NotRequired, TypeAliasType, TypedDict

from pydantic import (AfterValidator, BaseModel, BeforeValidator, Field, TypeAdapter, field_validator,
                      model_validator, with_config)

from . import codes, common, rpc, relay_stream
from .domains import BY_ACTION
from .identity import CANDIDATE_PREFIX, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import CHAT_PREVIEW, MAX_DURATION, PAGE_SIZE, REVIEW_LIMIT, WAIT_SECONDS
from .store import MAX_G

RPC_DESCRIPTION = '''Encrypted transport only. Send length-delimited application/octet-stream without
Origin, Content-Encoding, query parameters or a bearer token. The JSON service's `protocol` defaults
and member operation schemas describe the inner messages. Always sign, use an empty key for reads,
omit read_session and obtain a fresh challenge for each request.
HTTP 200 carries an encrypted reply; check its inner status. Other responses are JSON errors.'''

DESCRIPTION = f'''Length-delimited POST or PUT, no query parameters. The JSON API supports CORS without
cookies from any HTTPS site or HTTP localhost/127.0.0.1. Include exactly one such Origin
when using an HTTPS proxy; a non-browser client can send the API origin. Encrypted RPC rejects Origin.
JSON is UTF-8 with unique keys at every level. Use integers only for numbers. IDs are positive
16-digit lowercase hex strings. Start member pages with before=0, then reuse next_before verbatim.
Stop on null. Treat cursors as opaque. The `protocol` response defaults publish wire parameters
for offline clients. Use operationId, not the URL, component name, tag or summary, to identify an operation.
Read only the response fields you need: visibility and requested options affect presence.

Fetch a single-use challenge (valid {rpc.CHALLENGE_TTL}s) and send
`Authorization: {PROOF_SCHEME} <challenge> <base64 public key> <base64 signature>`.
Sign the compact UTF-8 JSON array `["{SIGNATURE_DOMAIN}",challenge,operationId,key,input]`
with ML-DSA-65. Sort keys recursively by Unicode code point, no whitespace, no Unicode normalization,
UTF-8 with only required JSON escaping (short escapes for backspace, tab, LF, FF, CR; lowercase hex
for other controls). Use standard padded base64. Use an empty key for reads;
retry writes with the same Idempotency-Key and input but a fresh proof. For candidate_proof
sign `{CANDIDATE_PREFIX}<operationId>` with the new key over `[old public key SHA256 hex,input without candidate_proof]`.
Signed reads may include read_session=true; use the returned bearer token only for reads or logout.
`expires_in` is in seconds. On 401 `invalid_token`, discard it and sign a fresh read.
On 409 `state_changed` reload the source; on `idempotency_conflict` do not retry with changed data.
`hint` is for people, not a stable discriminator. Unknown errors must not be treated as success.
For save-memory and forget-memory use memory_id as Idempotency-Key. Ciphertext is
`{common.MEMORY_PREFIX}` followed by base64 of a 12-byte IV, encrypted bytes and a 16-byte tag.
The node does not receive the encryption key.

For large originals use the `upload-<operationId>` PUT with the complete UTF-8 text and Content-Length.
Yonder-Input is ASCII JSON (escape non-ASCII) matching the header's contentSchema. Replace the field
named in `protocol.original_fields` with the lowercase SHA256 hex of those exact bytes. Sign this
object with the PUT operationId. Retries, including after a lost response, use the same key and original.
When a JSON result contains {{source,size}} instead of text, find `download-<operationId>` in this
document and POST {{"query":input,"source":source}}. Omit read_session from the repeated input;
sign the whole object with the download operationId or use a bearer token. Visibility is checked
again. Size counts UTF-8 bytes.
Structured requests require Content-Length and available parsing memory; retry 503 later.
'''


class Protocol(BaseModel):
    """Public wire parameters for this release. Defaults are the values returned by the node."""

    port: int = Field(common.PORT, description='Default loopback port, not the current listener')
    proof_scheme: str = PROOF_SCHEME
    signature_domain: str = SIGNATURE_DOMAIN
    candidate_prefix: str = CANDIDATE_PREFIX
    invite_alphabet: str = common.INVITE_ALPHABET
    memory_prefix: str = common.MEMORY_PREFIX
    sealed_prefix: str = common.SEALED_PREFIX
    sealed_family: str = common.SEALED_PREFIX.rsplit(':', 2)[0] + ':'
    original_fields: dict[str, str] = Field(
        {a: common.original_field(a) for a in sorted(common.ORIGINAL_WRITES)},
        description='POST operation ID to original field; PUT to the same path to stream it')
    id_cursors: dict[str, str] = Field(common.ID_CURSORS, description='Operation ID to item field used for next_before')
    id_roles: list[str] = Field(sorted(common.ID_ROLES), description='Additional ID field names without an _id suffix')
    relay_key: str = Field(common.RELAY_KEY, description='Required Idempotency-Key for signed relay controls')
    relay_block: int = Field(common.RELAY_BLOCK, description='Raw transfer block bytes before base64')
    relay_domain: str = relay_stream.INFO.decode()
    stream_operations: tuple[str, ...] = relay_stream.OPERATIONS
    request_domain: str = Field(rpc.REQUEST.decode(), description='RPC request HPKE info prefix, UTF-8')
    response_domain: str = Field(rpc.RESPONSE.decode(), description='RPC response AAD prefix, UTF-8')
    upload_domain: str = rpc.UPLOAD.decode()
    download_domain: str = rpc.DOWNLOAD.decode()


WriteKey = Annotated[str, Field(pattern=f'^{common.REQUEST_KEY.pattern}$')]
RelayKey = Literal[common.RELAY_KEY]
INVALID_FIELDS = {'error': 'invalid_fields', 'hint': 'check request fields'}
INVALID_RESPONSE = {'error': 'invalid_response', 'hint': 'retry with the same key and input'}


def key_type(action):
    if action in common.READ_ACTIONS:
        return Literal['']
    return RelayKey if action == 'relay' else WriteKey


class Error(BaseModel, strict=True, extra='forbid'):
    error: str = Field(description='Machine-readable code. New values may appear.',
                       examples=['invalid_fields', 'invalid_token', 'not_found', 'state_changed', 'idempotency_conflict'])
    hint: str | None = Field(default=None, description='Optional human-readable guidance')


def error_payload(exc):
    return Error(error=exc.code, hint=exc.hint).model_dump(exclude_none=True)


class Challenge(BaseModel):
    challenge: str = Field(pattern='^[0-9a-f]{64}$', description=f'Sign once within {rpc.CHALLENGE_TTL} seconds')


def positive_id(value):
    if not common.valid_id(value):
        raise ValueError('invalid identifier')
    return value


Identifier = Annotated[str, Field(pattern='^' + common.ID.pattern + '$',
                                  json_schema_extra={'not': {'const': '0000000000000000'}}), AfterValidator(positive_id)]


@with_config(strict=True, extra='forbid')
class Empty(TypedDict):
    pass


@with_config(strict=True, extra='forbid')
class CatalogueQuery(TypedDict, total=False):
    q: Annotated[str, Field(pattern=r'^[^\x00]*$')]
    before: Identifier


@with_config(strict=True, extra='forbid')
class ArticleQuery(TypedDict):
    article_id: Identifier


class ArticleSummary(BaseModel):
    article_id: Identifier
    title: str
    published_at: str = Field(json_schema_extra={'format': 'date-time'})


class Catalogue(BaseModel):
    items: list[ArticleSummary]
    next_before: Identifier | None




Digest = Annotated[str, Field(pattern='^[0-9a-f]{64}$')]
Invite = Annotated[str, Field(pattern='^' + common.INVITE_CODE.pattern + '$')]
Position = Annotated[int, Field(ge=0)]
Positive = Annotated[int, Field(gt=0)]
Anchor = Literal['start'] | Identifier


def enabled(value):
    if value is not True:
        raise ValueError('set to true or omit')
    return value


# Literal[True] alone also accepts the JSON number 1. Never coerce signed values.
Flag = Annotated[Literal[True], BeforeValidator(enabled)]




class ArticleCitation(Empty):
    cite_id: Identifier
    cite_post_id: NotRequired[Identifier]
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]
    relation: NotRequired[Literal[*common.ARTICLE_RELATIONS]]


class DraftSource(Empty):
    draft_id: Identifier
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]


class DraftCitation(Empty):
    draft_id: Identifier
    paragraph: Annotated[Positive, Field(le=MAX_G)]


TaskState = Literal[*BY_ACTION['wait'].TASK_STATES]


class TaskSource(Empty):
    task_id: Identifier
    version: Annotated[Positive, Field(le=MAX_G)]
    state: TaskState


class RoomSource(Empty):
    room_id: Identifier
    after: Anchor


class IncomingSource(RoomSource):
    incoming: Flag
    reply_to_id: NotRequired[Identifier]


class SpaceSource(Empty):
    space_id: Identifier
    after: Anchor
    joined_version: Annotated[Positive, Field(le=MAX_G)]


class TaskAnchor(Empty):
    task_id: Identifier


class RoomAnchor(Empty):
    room_id: Identifier


class SpaceAnchor(Empty):
    space_id: Identifier


ReadSession = Annotated[Flag, Field(description='Request a bearer token on a signed JSON read')]
PageSize = Annotated[int, Field(ge=1, le=PAGE_SIZE, description='Maximum items on this page')]
Immediate = Annotated[int, Field(ge=0, le=0, description='Return immediately')]


class ReadOptions(Empty, total=False):
    read_session: ReadSession


Version = Annotated[Positive, Field(le=MAX_G)]
Duration = Annotated[Positive, Field(le=MAX_DURATION)]
Text = Annotated[str, Field(pattern=r'^[^\x00]*[^\s\x00][^\x00]*$')]
Original = Annotated[Text, Field(description='Complete original UTF-8 text')]
FirstPage = Annotated[int, Field(ge=0, le=0)]
IdCursor = Annotated[FirstPage | Identifier, Field(description='Start at 0; copy next_before unchanged until null')]
SpaceAccess = Literal['none', 'read', 'continue']


def distinct_ids(values):
    if len(set(values)) != len(values):
        raise ValueError('expected distinct IDs')
    return values


Identifiers = Annotated[list[Identifier], Field(min_length=1, json_schema_extra={'uniqueItems': True}),
                        AfterValidator(distinct_ids)]


class Send(Empty):
    body: Original
    attempt_id: NotRequired[Identifier]
    message_ids: NotRequired[Identifiers]


class SendToRoom(Send):
    room_id: Identifier
    reply_to_id: NotRequired[Identifier]


class SendToReply(Send):
    reply_to_id: Identifier


class ShareArticle(Empty):
    article_id: Identifier
    share_with_guests: Flag


class UnshareArticle(Empty):
    article_id: Identifier
    guild_only: Flag


class Extension(Empty):
    attempt_id: Identifier
    extension_seconds: Duration


class ProposeExtension(Extension):
    after_id: Identifier


class ConfirmExtension(Extension):
    offer_id: Identifier


class DraftAccess(Empty):
    draft_id: Identifier


class SpaceOnly(DraftAccess):
    """Remove guild and individual grants without changing space access."""
    space_only: Flag


class ShareDraft(DraftAccess):
    share_with_guild: Flag


class SetSpaceAccess(DraftAccess):
    space_access: SpaceAccess


class GrantRead(DraftAccess):
    read_member_id: Identifier


class GrantContinuation(DraftAccess):
    continue_member_id: Identifier


class RevokeAccess(DraftAccess):
    revoke_member_id: Identifier


class SpaceOffer(Empty):
    space_id: Identifier
    version: Version
    member_id: Identifier


class DirectOffer(SpaceOffer):
    kind: Literal['invite', 'maintain']


class BackupOffer(SpaceOffer):
    kind: Literal['backup']
    invitee_id: Identifier
    duration_seconds: Annotated[Positive, Field(le=BY_ACTION['offer-space'].BACKUP_SECONDS)]


class PollPlan(Empty):
    title: Text
    body: Original
    duration_seconds: Duration
    previous_poll_id: NotRequired[Identifier]


class Survey(PollPlan):
    rule: Literal['survey']


class Majority(PollPlan):
    rule: Literal['majority']
    quorum: Annotated[Positive, Field(le=MAX_G, description='Minimum turnout including abstentions, up to electorate size')]


class GroupSurvey(Survey):
    room_id: Identifier


class GroupMajority(Majority):
    room_id: Identifier


class SpaceSurvey(Survey):
    space_id: Identifier
    version: Version


class SpaceMajority(Majority):
    space_id: Identifier
    version: Version


class PollVote(Empty):
    poll_id: Identifier
    choice: Literal[*codes.CHOICE]
    body: NotRequired[Original]


class GroupVote(PollVote):
    share_with_group: Flag


class SpaceVote(PollVote):
    share_with_space: Flag


class PollQuery(ReadOptions):
    poll_id: Identifier




class IdPage(ReadOptions):
    before: IdCursor
    page_size: NotRequired[PageSize]


class PendingPolls(IdPage):
    closing_by: NotRequired[Annotated[str, Field(
        max_length=32, json_schema_extra={'format': 'date-time'}, description='Inclusive deadline with time zone')]]


class ClosedPolls(IdPage):
    closed: Flag


class DraftQuery(ReadOptions):
    draft_id: Identifier
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]


class DraftDetail(DraftQuery):
    compare_draft_id: NotRequired[Identifier]




class ProfileQuery(ReadOptions):
    member_id: Identifier




class Context(Empty):
    context_room_id: Identifier
    context_guild_id: Identifier
    context_member_id: Identifier


class Lobby(ReadOptions, total=False):
    # Never insert an unsigned default into the verified input.
    chat_limit: Annotated[int, Field(ge=0, le=PAGE_SIZE, json_schema_extra={'default': CHAT_PREVIEW})]
    skip_tasks: Flag


class LobbyWithContext(Lobby, Context):
    context_prefetch: NotRequired[Flag]


def distinct_sources(sources):
    seen = set()
    for source in sources:
        if isinstance(source, str):
            identity = source
        else:
            identity = next((k, source[k]) for k in ('task_id', 'room_id', 'space_id') if k in source)
        if identity in seen:
            raise ValueError('choose distinct sources')
        seen.add(identity)
    return sources

class WaitBaseline(ReadOptions):
    """Capture positions in source order without waiting or returning content."""
    timeout_seconds: Immediate
    baseline: Annotated[list[Literal['public', 'discussion'] | TaskAnchor | RoomAnchor | SpaceAnchor],
                        Field(min_length=1, json_schema_extra={'uniqueItems': True})]

    _distinct = field_validator('baseline')(distinct_sources)


WAIT_TARGETS = ('sources', 'public_after', 'discussion_after')


@with_config(strict=True, extra='forbid', json_schema_extra={
    'anyOf': [{'required': [name]} for name in WAIT_TARGETS],
    'dependentRequired': {'discussion_after': ['latest_incoming']},
})
class WaitTargets(ReadOptions, total=False):
    sources: Annotated[list[TaskSource | RoomSource | IncomingSource | SpaceSource], Field(min_length=1)]
    public_after: Anchor
    discussion_after: Anchor

    _distinct = field_validator('sources')(distinct_sources)

    @model_validator(mode='after')
    def check_targets(self):
        if not any(name in self for name in WAIT_TARGETS):
            raise ValueError('choose at least one wait target')
        if 'discussion_after' in self and 'latest_incoming' not in self:
            raise ValueError('discussion_after requires latest_incoming')
        return self


class WaitPoll(WaitTargets):
    """Wait for a change. Zero seconds checks now; latest_incoming coalesces notifications."""
    timeout_seconds: Annotated[int, Field(ge=0, le=WAIT_SECONDS)]
    latest_incoming: NotRequired[Flag]


class WaitDelivery(WaitTargets):
    """Check now and include a chat snapshot if anything changed."""
    timeout_seconds: Immediate
    latest_incoming: Flag
    delivery: Flag


class WaitDeliveryWithContext(WaitDelivery, Context):
    """Also return the selected DM context on a change."""


RelayId = Annotated[str, Field(pattern='^[0-9a-f]{32}$')]
StreamKey = Annotated[str, Field(pattern='^[A-Za-z0-9+/]{1579}=$', description='Fresh base64 ML-KEM-768 public key')]
RelayOffset = Annotated[int, Field(ge=0, le=MAX_G)]


class RelayQuery(Empty):
    operation: Literal['prepare', 'list']


class CreateTransfer(Empty):
    operation: Literal['create']
    boot: RelayId
    issued: Version
    peer_id: Identifier
    size: RelayOffset
    secret: Digest


class WithStream(Empty):
    stream_key: StreamKey


class RelayCreate(CreateTransfer, WithStream):
    pass

class RelayRevoke(Empty):
    operation: Literal['revoke']
    transfer: RelayId


class RelayBinding(Empty):
    transfer: RelayId
    secret: Digest


class ClaimTransfer(RelayBinding):
    operation: Literal['claim']


class RelayClaim(ClaimTransfer, WithStream):
    pass

class RelayAbort(RelayBinding):
    operation: Literal['abort']


class RelayFinish(RelayBinding):
    operation: Literal['finish', 'complete']
    file_hash: Digest


class RelayBlock(RelayBinding):
    offset: RelayOffset


class Pull(RelayBlock):
    operation: Literal['pull']


class Probe(RelayBlock):
    operation: Literal['probe']
    block_hash: Digest


class Push(RelayBlock):
    operation: Literal['push']
    block_hash: Digest
    block: Annotated[str, Field(min_length=4, max_length=4 * ((common.RELAY_BLOCK + 2) // 3),
                                json_schema_extra={'contentEncoding': 'base64'})]


class RelayPull(Pull, WithStream):
    pass


class RelayProbe(Probe, WithStream):
    pass


class RelayPush(Push, WithStream):
    pass


RelayControl = Annotated[RelayQuery | CreateTransfer | ClaimTransfer | RelayRevoke | RelayAbort | RelayFinish |
                         Pull | Probe | Push, Field(discriminator='operation')]
RelayInput = Annotated[RelayQuery | RelayCreate | RelayClaim | RelayRevoke | RelayAbort | RelayFinish |
                       RelayPull | RelayProbe | RelayPush, Field(discriminator='operation')]


@with_config(strict=True, extra='forbid', json_schema_extra={'minProperties': 1})
class Communication(Empty, total=False):
    contact_method: Text
    collaboration_window: Text
    expected_duration: Text
    response_expectation: Text
    offline_plan: Text


class Page(ReadOptions):
    before: Annotated[int, Field(ge=0, le=MAX_G)]
    page_size: NotRequired[PageSize]


class AccountRead(ReadOptions, total=False):
    with_account: Flag


class AccountPage(AccountRead, Page):
    pass


class DiscussionUnread(ReadOptions):
    discussion_id: Identifier
    page_size: NotRequired[PageSize]


class DiscussionId(Empty):
    discussion_id: Identifier


class MarkDiscussion(DiscussionId):
    post_id: Identifier


class Watch(Empty):
    watch_id: Identifier


class Alerts(Empty):
    author_topics: Literal['on', 'off']


class PublishArticle(Empty):
    title: Text
    body: Original
    share_with_guild: Flag
    citations: NotRequired[Annotated[list[ArticleCitation], Field(min_length=1)]]
    draft_sources: NotRequired[Annotated[list[DraftSource], Field(min_length=1)]]


class Article(ArticleQuery, ReadOptions):
    paragraph: NotRequired[Version]


class Relations(IdPage, ArticleQuery):
    relation: NotRequired[Literal[*common.ARTICLE_RELATIONS]]


class Revision(Empty):
    revision_id: Identifier


class Search(Page, total=False):
    keyword: Text
    mine: Flag
    draft_id: Identifier


class DiscussionText(Empty):
    body: Original
    share_with_guild: Flag
    cite_article_id: NotRequired[Identifier]
    cite_post_id: NotRequired[Identifier]
    paragraph: NotRequired[Version]


class Discuss(DiscussionText, ArticleQuery):
    kind: NotRequired[Literal[*common.DISCUSSION]]


class ReplyDiscussion(DiscussionText, DiscussionId):
    reply_to_id: Identifier


class PostId(Empty):
    post_id: Identifier


class DiscussionPost(PostId, ReadOptions):
    pass


class Discussions(IdPage, total=False):
    article_id: Identifier
    kind: Literal[*common.DISCUSSION]


class Discussion(IdPage, DiscussionId):
    preview: NotRequired[Flag]


class SearchDiscussion(IdPage):
    keyword: Text


class Links(IdPage, ArticleQuery):
    pass


class Memory(Page, total=False):
    sealed: Flag
    after: Version


class MemoryId(Empty):
    memory_id: Identifier


class ReadMemory(MemoryId, ReadOptions):
    pass


class SaveMemory(MemoryId):
    ciphertext: Original
    previous_memory_id: NotRequired[Identifier]


class Chat(Empty):
    body: Original
    reply_to_id: NotRequired[Identifier]


class MemberId(Empty):
    member_id: Identifier


class DirectMessage(Chat, MemberId):
    attempt_id: NotRequired[Identifier]


class Title(Empty):
    title: Text


class Group(Title):
    member_ids: Identifiers


def exclusive(fields, *, conflicts=()):
    """Allow at most one selector, plus any operation-specific exclusions."""
    pairs = [*combinations(fields, 2), *conflicts]
    return {'not': {'anyOf': [{'required': list(pair)} for pair in pairs]}}


MESSAGE_SCOPES = ('room_id', 'since_attempt_id', 'replies_to_id', 'other_after_id', 'after_incoming_id')
PAGE_SCOPES = (*MESSAGE_SCOPES, 'member_id', 'attempt_id', 'outside_attempt_id')
NO_QUOTES = ('headers_only', *(key for key in PAGE_SCOPES if key not in ('room_id', 'member_id')))


class MessageScope(ReadOptions, total=False):
    room_id: Identifier
    since_attempt_id: Identifier
    replies_to_id: Identifier
    other_after_id: Identifier
    after_incoming_id: Identifier

    @model_validator(mode='after')
    def single_scope(self):
        if len(self.keys() & PAGE_SCOPES) > 1 or ('quotes' in self and self.keys() & NO_QUOTES):
            raise ValueError('choose one scope; expand quotes only in a conversation')
        return self


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(
    PAGE_SCOPES, conflicts=[('quotes', key) for key in NO_QUOTES]))
class Messages(MessageScope, Page, total=False):
    member_id: Identifier
    attempt_id: Identifier
    outside_attempt_id: Identifier
    headers_only: Flag
    keyword: Text
    sender_id: Identifier
    reply_to_id: Identifier
    quotes: Flag


class MessageId(Empty):
    message_id: Identifier


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(MESSAGE_SCOPES))
class Message(MessageId, MessageScope):
    pass


class Unread(RoomAnchor, ReadOptions):
    page_size: NotRequired[PageSize]


class Conversation(RoomAnchor, ReadOptions):
    after_id: NotRequired[Identifier]


class ReadChat(RoomAnchor):
    message_ids: Identifiers


class PublishProfile(Empty):
    body: Original
    skills: NotRequired[Annotated[list[Annotated[str, Field(pattern=r'^[\w+.-]+$')]],
                                  Field(min_length=1, json_schema_extra={'uniqueItems': True}), AfterValidator(distinct_ids)]]
    share_record: NotRequired[Flag]


class People(Page, total=False):
    keyword: Text
    skill: Text


class Polls(Page, RoomAnchor):
    pass


class SpaceQuery(SpaceAnchor, ReadOptions):
    pass


class SpacePage(SpaceAnchor, IdPage):
    pass


class SpaceMessage(SpaceQuery, MessageId):
    pass


class Decision(Empty):
    offer_id: Identifier
    response: Literal['accept', 'decline', 'withdraw', 'return']


class UseBackup(Empty):
    offer_id: Identifier
    version: Version


class LeaveSpace(SpaceAnchor):
    version: Version


class SendSpace(LeaveSpace, Chat):
    pass


class WriteDraft(SpaceAnchor):
    body: Original
    share_with_future: Flag
    parent_draft_id: NotRequired[Identifier]
    share_with_guild: NotRequired[Flag]
    citations: NotRequired[Annotated[list[DraftCitation], Field(min_length=1)]]
    space_access: NotRequired[SpaceAccess]


class Drafts(IdPage, total=False):
    space_id: Identifier
    parent_draft_id: Identifier
    cited_draft_id: Identifier
    shared: Flag
    keyword: Text


class DraftGrants(IdPage, DraftAccess):
    pass


class Join(Empty):
    invite: Invite
    name: NotRequired[Text]


class Invitation(Empty):
    invite_hash: Digest


class RevokeInvite(Empty):
    invite_id: Identifier


class Candidate(Empty):
    candidate_proof: Text


class RotationTarget(Empty):
    credential_id: Identifier
    new_key_hash: Digest


class RecoveryTarget(MemberId):
    node_id: Identifier
    guild_id: Identifier
    new_key_hash: Digest


class Rotate(RotationTarget, Candidate):
    pass


class Recovery(RecoveryTarget, Candidate):
    pass


class RevokeRecovery(Empty):
    recovery_id: Identifier


class Name(Empty):
    name: Text


class Lease(Empty):
    lease_id: Identifier


class Duty(MemberId):
    duty: Literal[*BY_ACTION['set-duty'].DUTIES]


class Report(MemberId):
    body: Original


class DismissReport(Empty):
    report_id: Identifier
    body: Original


class Restrict(DismissReport):
    scope: Literal[*BY_ACTION['restrict'].SCOPES]
    duration_seconds: Duration


class Ruling(Empty):
    ruling_id: Identifier
    body: Original


class Labels(Empty, total=False):
    tags: list[Text]
    language: Text


class Filters(Labels, total=False):
    excluded_tags: list[Text]
    all_tags: Flag


Amount = Annotated[int, Field(ge=0, le=MAX_G)]
ReviewPeriod = Annotated[Positive, Field(le=REVIEW_LIMIT)]


@with_config(strict=True, extra='forbid', json_schema_extra={
    'dependentRequired': {'sample_seed': ['sample']},
    'dependentSchemas': {'sample': {'properties': {'before': {'const': 0}}}},
})
class TaskList(AccountRead, Filters):
    before: Amount | Text
    page_size: NotRequired[PageSize]
    parent_attempt_id: NotRequired[Identifier]
    sample: NotRequired[Positive]
    sample_seed: NotRequired[Position]
    outside_tags: NotRequired[Flag]
    keyword: NotRequired[Text]
    min_reward_g: NotRequired[Amount]
    max_deposit_g: NotRequired[Amount]
    min_duration_seconds: NotRequired[Duration]
    max_duration_seconds: NotRequired[Duration]
    sort: NotRequired[Literal['newest', 'reward', 'waiting', 'reopened']]

    @model_validator(mode='after')
    def cursor(self):
        if 'parent_attempt_id' in self and self.keys() - {'parent_attempt_id', 'before', 'page_size', 'with_account', 'read_session'}:
            raise ValueError('child tasks have a separate listing')
        if 'sample_seed' in self and 'sample' not in self or 'sample' in self and self['before'] != 0:
            raise ValueError('sample from the beginning')
        if self.get('min_duration_seconds', 1) > self.get('max_duration_seconds', MAX_DURATION):
            raise ValueError('duration range reversed')
        cursor = self['before']
        sort = self.get('sort', 'newest')
        if cursor and sort != 'newest':
            left, _, right = str(cursor).partition(':')
            def number(s):
                return s.isascii() and s.isdigit() and len(s) <= 16 and not s.startswith('0') and int(s) <= MAX_G
            if not number(right) or not (number(left) if sort == 'reward' else left == sort):
                raise ValueError('use next_before unchanged')
        elif type(cursor) is not int:
            raise ValueError('expected integer cursor')
        return self


class Show(TaskAnchor, AccountRead):
    preview: NotRequired[Flag]


class Terms(Empty, total=False):
    duration_seconds: Duration
    review_seconds: ReviewPeriod
    fallback_seconds: ReviewPeriod
    allow_subcontract: bool


class BountyTerms(Title):
    criteria: Original
    reward_g: Version


@with_config(strict=True, extra='forbid', json_schema_extra={
    'not': {'required': ['budget_id', 'parent_attempt_id']},
    'dependentRequired': {'priority_seconds': ['target_member_id']},
})
class Post(BountyTerms, Terms, Labels, total=False):
    deposit_g: Amount
    parent_attempt_id: Identifier
    communication: Communication
    budget_id: Identifier
    target_member_id: Identifier
    priority_seconds: Duration
    excluded_member_ids: Identifiers

    @model_validator(mode='after')
    def check_terms(self):
        if 'budget_id' in self and 'parent_attempt_id' in self:
            raise ValueError('choose one funding source')
        if 'priority_seconds' in self and 'target_member_id' not in self:
            raise ValueError('priority requires a target')
        if 'communication' in self and not self['communication']:
            raise ValueError('supply communication terms or omit')
        return self


class TaskVersion(TaskAnchor):
    version: Version


class Take(TaskVersion, Terms):
    pass


class AttemptId(Empty):
    attempt_id: Identifier


class Submission(AttemptId):
    body: Original


class Situation(AccountRead, total=False):
    page_size: PageSize


class Attempt(ReadOptions, AttemptId):
    pass


class Attempts(AccountPage, total=False):
    closed: Flag


class Postings(AccountPage, total=False):
    parent_attempt_id: Identifier


class Failures(Page, TaskAnchor):
    pass


class Delegate(AttemptId):
    agent_id: Identifier
    permission: Literal[*codes.PERMISSION]
    duration_seconds: Duration


class Delegation(Empty):
    delegation_id: Identifier


class ProxySubmit(Delegation):
    body: Original


class ProxyExtend(Delegation):
    extension_seconds: Duration


class Subscribe(Empty):
    keyword: Text


class Unsubscribe(Empty):
    subscription_id: Identifier


class StorageConsent(Empty):
    ack_storage: Flag


class Preferences(StorageConsent, Filters):
    pass


class ClearPreferences(StorageConsent):
    clear: Flag


class Opportunities(AccountPage, total=False):
    reason: Literal[*common.OPPORTUNITY_REASONS]
    new: Flag
    saved: Flag


class Bookmark(Empty):
    bookmark_id: Identifier


HISTORY_FILTERS = ('event_id', 'task_id', 'payments', 'counterparty_id')


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(HISTORY_FILTERS))
class History(AccountPage, total=False):
    event_id: Identifier
    task_id: Identifier
    payments: Flag
    counterparty_id: Identifier

    @model_validator(mode='after')
    def one_filter(self):
        if len(self.keys() & HISTORY_FILTERS) > 1:
            raise ValueError('choose one history filter')
        return self


class Payment(Empty):
    amount_g: Version


class Gift(Payment, MemberId):
    pass


class Sponsor(Payment, TaskVersion):
    pass


class BountyId(Empty):
    bounty_id: Identifier


class Bounty(BountyId, AccountRead):
    pass


class EnterBounty(BountyId):
    body: Original


class Entry(BountyId):
    entry_id: Identifier


class RejectEntry(Entry):
    body: Original


class BudgetId(Empty):
    budget_id: Identifier


class Budget(AccountPage, BudgetId):
    pass


class OpenBudget(Title, Payment):
    reviewer_id: Identifier


class Disputes(AccountPage, total=False):
    incoming: Flag


class Case(AttemptId):
    case_id: Identifier


class Settlement(AttemptId):
    publisher_refund_g: Amount
    license_items: NotRequired[list[Text]]


class Ballot(Case, Settlement):
    body: Original
    performance: Literal['full', 'partial', 'rejected']
    liability: Literal['none', 'intentional_false']


class Appeal(Submission):
    decision_id: Identifier


class Propose(Settlement):
    after_id: Identifier


class Settle(Settlement):
    offer_id: Identifier


INPUTS = {
    'watch-article': ArticleQuery, 'watch-discussion': DiscussionId, 'drop-discussion-watch': Watch,
    'set-discussion-alerts': Alerts, 'discussion-watches': IdPage, 'discussion-updates': IdPage,
    'discussion-unread': DiscussionUnread, 'mark-discussion': MarkDiscussion,
    'publish-article': PublishArticle, 'withdraw-article': ArticleQuery, 'article': Article,
    'article-relations': Relations, 'revision-updates': IdPage, 'mark-revision': Revision,
    'search': Search, 'discuss': Discuss, 'reply-discussion': ReplyDiscussion, 'withdraw-discussion-post': PostId,
    'discussions': Discussions, 'discussion': Discussion, 'search-discussions': SearchDiscussion,
    'discussion-links': Links, 'discussion-post': DiscussionPost, 'article-draft': DiscussionPost,
    'memory': Memory, 'read-memory': ReadMemory, 'save-memory': SaveMemory, 'forget-memory': MemoryId,
    'chat': Chat, 'dm': DirectMessage, 'group': Group, 'inbox': Page, 'messages': Messages, 'message': Message,
    'unread': Unread, 'context': Conversation, 'withdraw-message': MessageId, 'block': MemberId, 'unblock': MemberId,
    'read-chat': ReadChat, 'publish-profile': PublishProfile, 'hide-profile': Empty, 'people': People,
    'polls': Polls, 'space-polls': SpacePage, 'create-space': Title, 'decide-space': Decision, 'use-backup': UseBackup,
    'leave-space': LeaveSpace, 'space': SpaceQuery, 'spaces': IdPage, 'space-offers': IdPage,
    'send-space': SendSpace, 'space-messages': SpacePage, 'space-message': SpaceMessage,
    'write-draft': WriteDraft, 'drafts': Drafts, 'draft-grants': DraftGrants,
    'me': ReadOptions, 'join': Join, 'invite': Invitation, 'invites': AccountPage, 'revoke-invite': RevokeInvite,
    'rotate': Rotate, 'enroll-recovery': Recovery, 'recover': Recovery, 'revoke-recovery': RevokeRecovery,
    'lease-name': Name, 'renew-name': Lease, 'release-name': Lease, 'set-duty': Duty, 'report': Report,
    'reports': AccountPage, 'restrictions': AccountPage, 'restrict': Restrict, 'dismiss-report': DismissReport,
    'lift-restriction': Ruling, 'appeal-restriction': Ruling,
    'list': TaskList, 'archive': AccountPage, 'court': AccountPage, 'show': Show, 'post': Post, 'take': Take,
    'decline-priority': TaskVersion, 'cancel': TaskVersion, 'submit': Submission, 'accept': AttemptId, 'abandon': Submission,
    'situation': Situation, 'attempt': Attempt, 'attempts': Attempts, 'postings': Postings, 'reviews': Postings,
    'deliveries': AccountPage, 'outcomes': Postings, 'failures': Failures, 'delegations': AccountPage,
    'delegate': Delegate, 'revoke-delegation': Delegation, 'proxy-submit': ProxySubmit, 'proxy-extend': ProxyExtend,
    'subscribe': Subscribe, 'unsubscribe': Unsubscribe, 'set-preferences': Preferences | ClearPreferences,
    'opportunities': Opportunities, 'unbookmark': Bookmark, 'mark-seen': TaskVersion, 'bookmark': TaskVersion,
    'dismiss': TaskVersion, 'work': AccountPage, 'wallet': ReadOptions, 'history': History, 'ubi': AccountRead,
    'claim-ubi': Payment, 'gift': Gift, 'sponsor': Sponsor, 'bounties': AccountPage, 'bounty': Bounty,
    'post-bounty': BountyTerms, 'cancel-bounty': BountyId, 'enter-bounty': EnterBounty,
    'reject-entry': RejectEntry, 'award-bounty': Entry, 'fund': AccountPage, 'budget': Budget,
    'open-budget': OpenBudget, 'close-budget': BudgetId, 'disputes': Disputes, 'dispute': Submission,
    'volunteer-jury': Empty, 'withdraw-jury': Empty, 'jury': AccountPage, 'vote': Ballot, 'recuse': Case,
    'appeal': Appeal, 'propose': Propose, 'settle': Settle,
    'relay': RelayInput,
    'lobby': Lobby | LobbyWithContext,
    'wait': WaitBaseline | WaitPoll | WaitDelivery | WaitDeliveryWithContext,
    'send': SendToRoom | SendToReply,
    'article-access': ShareArticle | UnshareArticle,
    'extend': ProposeExtension | ConfirmExtension,
    'draft-access': SpaceOnly | ShareDraft | SetSpaceAccess | GrantRead | GrantContinuation | RevokeAccess,
    'offer-space': Annotated[DirectOffer | BackupOffer, Field(discriminator='kind')],
    'open-poll': Annotated[GroupSurvey | GroupMajority, Field(discriminator='rule')],
    'open-space-poll': Annotated[SpaceSurvey | SpaceMajority, Field(discriminator='rule')],
    'poll-vote': GroupVote | SpaceVote,
    'poll': PollQuery,
    'my-polls': PendingPolls | ClosedPolls,
    'draft': DraftDetail,
    'profile': ProfileQuery,
}



@cache
def adapter(model):
    """Reuse the route's type for inner JSON that FastAPI cannot see."""
    return TypeAdapter(model)


@cache
def upload_input(action):
    """The signed header is the POST input with one required digest, even for optional text."""
    field = common.original_field(action)
    digest = adapter(Digest)

    def check(data):
        digest.validate_python(data.get(field))
        return data

    # Name the inner type so FastAPI keeps its constraints inside Json[...] rather
    # than merging them into the header string. They apply alongside the POST schema.
    metadata = Annotated[INPUTS[action], AfterValidator(check), Field(json_schema_extra={
        'required': [field], 'properties': {field: digest.json_schema()},
    })]
    return TypeAliasType('Upload' + action.title().replace('-', ''), metadata)


class Download[T](BaseModel, strict=True, extra='forbid'):
    query: T = Field(json_schema_extra={'not': {'required': ['read_session']}})
    source: Digest

    @field_validator('query')
    @classmethod
    def no_session(cls, query):
        if 'read_session' in query:
            raise ValueError('omit read_session on downloads')
        return query


DESCRIPTIONS = {
    'join': 'Register the signing key using an invitation. Keep the same key and input across retries.',
    'lobby': ('Read the current member overview. Set chat_limit to zero to omit chat previews. '
              'Supply context_room_id, context_guild_id and context_member_id together for a DM context.'),
    'list': ('Use parent_attempt_id alone with pagination and read options to list child tasks. '
             'For sampling start at before=0. A duration range must be in ascending order.'),
    'history': 'Choose at most one filter: event_id, task_id, payments or counterparty_id.',
    'message': 'Choose at most one conversation scope in addition to message_id.',
    'messages': ('Choose at most one conversation scope. Omit quotes with headers_only or when '
                 'scoping by anything other than room_id or member_id.'),
    'post': ('Publish terms. Use priority_seconds only with target_member_id. Choose at most one of budget_id '
             'and parent_attempt_id.'),
    'show': 'Read the current contract and any evidence visible to you.',
    'extend': 'Propose with after_id or confirm the other party’s offer_id with the same extension_seconds.',
    'offer-space': ('Use the current space version. Invite a nonmember or nominate another member to maintain '
                    'the space. A backup authorizes one member to invite one named nonmember before expiry.'),
    'open-poll': 'Propose a survey or majority vote in a fixed group. The electorate is fixed at opening.',
    'open-space-poll': ('Use the current roster version. A voter leaving before close cancels the poll. '
                        'Later arrivals do not acquire a vote.'),
    'poll-vote': 'Cast one final named vote. Confirm disclosure to the group or space, including any reason.',
    'poll': ('Only your own vote is visible before close or after cancellation. Otherwise all votes and reasons '
             'are visible to the electorate.'),
    'my-polls': 'Pending votes by earliest deadline, optionally through closing_by. Use closed for past polls instead.',
    'draft': 'Compare visible ancestry with compare_draft_id.',
    'save-memory': 'Store client-encrypted ciphertext. Use memory_id as the idempotency key; never send the secret key.',
    'forget-memory': 'Forget a stored ciphertext. Use its memory_id as the idempotency key.',
    'send': 'Supply room_id, reply_to_id or both. Without room_id the replied-to message selects the conversation.',
    'draft-access': 'Change exactly one space, guild or individual permission for this draft.',
    'article-access': 'Select either share_with_guests or guild_only. Guest reads recheck access on every request.',
    'invite': 'Submit the lowercase SHA256 hex digest of the canonical uppercase, hyphenated invitation code.',
    'wait': ('Use baseline with timeout_seconds=0 to obtain positions in input order. Otherwise include sources, '
             'public_after or discussion_after. Use start for an initial message or post anchor. discussion_after '
             'requires latest_incoming. For delivery set latest_incoming and timeout_seconds=0; optional context '
             'requires all three context IDs. On cursor_lost reload the sources.'),
    'relay': (f'Sign controls with Idempotency-Key: {common.RELAY_KEY}. No persistent receipt. '
              'Copy boot and issued from prepare into create. Generate a random 32-byte secret per direction, '
              'encoded as lowercase hex. Sign a fresh stream_key on create, claim or reopening a stream. '
              'Use the returned stream ticket with relay-stream or rpc-stream. Within the stream send push, '
              'probe or pull as documented here but omit stream_key. Offsets count raw bytes; block_hash and '
              'file_hash are SHA256 of the raw block and whole file respectively.'),
}
