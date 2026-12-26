"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from functools import cache
from itertools import combinations
from typing import Annotated, Literal, NotRequired, TypeAliasType, TypedDict

from pydantic import (AfterValidator, BaseModel, BeforeValidator, Field, PlainSerializer, TypeAdapter, field_validator,
                      model_validator, with_config)

from . import codes, common, rpc, relay_stream
from . import wait_sources, spaces, moderation
from .identity import CANDIDATE_PREFIX, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import (ATTEMPT_LIMIT, CHAT_PREVIEW, DEFAULT_DURATION, MAX_CHAT_PREVIEW, MAX_LONG_POLL_SECONDS,
                         MAX_TERM_SECONDS, QUERY_PAGE_SIZE, REVIEW_LIMIT)
from .store import MAX_G
from .projection import Cursor, TagCursor, TagContinuation, SortedCursor, Continuation, PageSize, position

RPC_DESCRIPTION = '''Encrypted transport only. Send length-delimited application/octet-stream POST or
multipart/form-data PUT without Origin, Content-Encoding, query parameters or a bearer token. The JSON service's `protocol` defaults
and member operation schemas describe the inner messages. Always sign, use an empty key for reads,
omit read_session and obtain a fresh challenge for each request.
HTTP 200 carries an encrypted reply; check its inner status. Other responses are JSON errors.'''

DESCRIPTION = f'''Length-delimited POST or PUT, no query parameters. The JSON API supports CORS without
cookies from any HTTPS site or HTTP localhost/127.0.0.1. Include exactly one such Origin
when using an HTTPS proxy; a non-browser client can send the API origin. Encrypted RPC rejects Origin.
JSON is UTF-8 with unique keys at every level. Use integers only for numbers. IDs are positive
16-digit lowercase hex strings. Omit before for a first page; copy next_before unchanged into before
with the same filters until null, even on empty pages. Restart without before on cursor_lost or invalid cursor.
Unread queues instead advance by explicit acknowledgments. The `protocol` response defaults publish wire parameters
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
For send, use public=true or address a member, room or reply. Before first dispatch of a non-public
address, obtain mail_epoch from mail-window. Persist it with the key and keep both unchanged across
retries. The epoch is a delivery fence, not a retention preference. A retained receipt wins even
if the epoch changed. If it cannot be recovered, 409 receipt_lost refuses a stale delivery. This
does not establish whether an earlier attempt succeeded. Never silently refresh this epoch.
For wait and snapshot merge each event.position into the corresponding source. Notification
positions never acknowledge mail. In unread/context use after_id (exclusive) and through_id
(inclusive) for a bounded page. room_tail_id anchors the whole visible conversation, not the unread queue.
For save-memory and forget-memory use memory_id as Idempotency-Key. Ciphertext is
`{common.MEMORY_PREFIX}` followed by base64 of a 12-byte IV, encrypted bytes and a 16-byte tag.
The node does not receive the encryption key.

For large originals use the `upload-<operationId>` PUT with the complete UTF-8 text and Content-Length.
Send multipart/form-data, metadata (application/json) first and original (text/plain UTF-8) second.
The metadata schema adds a required `format: sha256` field to the POST constraints: replace that
field's text with lowercase SHA256 hex of those exact bytes. Sign the metadata with the PUT operationId.
Retries, including after a lost response, use the same key and original.
When a JSON result contains {{source,size}} instead of text, find `download-<operationId>` in this
document and POST {{"query":input,"source":source}}. Omit read_session from the repeated input;
sign the whole object with the download operationId or use a bearer token. Visibility is checked
again. Size counts UTF-8 bytes.
For a body with owner=message use `download-message` with query {{"message_id":id}}, or for
owner=space-message use `download-space-message` with {{"space_id":space,"message_id":id}}.
Use IDs from the enclosing result, never an arbitrary download operation from a response.
When already reading one letter, repeat your whole query including any scope restrictions.
Structured requests require Content-Length and available parsing memory; retry 503 later.
'''


class Protocol(BaseModel, strict=True, extra='forbid'):
    """Public wire parameters for this release. Defaults are the values returned by the node."""

    port: int = Field(common.PORT, description='Default loopback port, not the current listener')
    proof_scheme: str = PROOF_SCHEME
    signature_domain: str = SIGNATURE_DOMAIN
    candidate_prefix: str = CANDIDATE_PREFIX
    invite_alphabet: str = common.INVITE_ALPHABET
    memory_prefix: str = common.MEMORY_PREFIX
    sealed_prefix: str = common.SEALED_PREFIX
    sealed_family: str = common.SEALED_PREFIX.rsplit(':', 2)[0] + ':'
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




class Error(BaseModel, strict=True, extra='forbid'):
    outcome: Literal['rejected', 'unknown'] = Field(
        description='This request only, never an earlier attempt. Unknown means the write may have committed: preserve the key and exact input.')
    recovery: Literal['correct_input', 'authenticate', 'refresh', 'key_conflict', 'retry', 'unavailable', 'denied', 'reopen'] = Field(
        description='Stable action: correct_input fixes malformed requests; authenticate signs afresh; refresh reloads current state; key_conflict restores the original input or starts a different operation with a new key; retry backs off and repeats identical input/key with fresh proof; unavailable is temporary resource exhaustion (retry later); denied means stop; reopen replaces an expired stream.')
    error: str = Field(description='Machine-readable code. New values may appear.',
                       examples=['invalid_fields', 'invalid_token', 'not_found', 'state_changed', 'idempotency_conflict'])
    hint: str | None = Field(default=None, description='Optional human-readable guidance')


def error_payload(exc):
    if exc.recovery:
        recovery = exc.recovery
    elif exc.code == 'idempotency_conflict':
        recovery = 'key_conflict'
    elif exc.code in ('gone', 'stream_rejected') and exc.status in (409, 410):
        recovery = 'reopen'
    elif exc.code == 'cursor_lost':
        recovery = 'refresh'
    else:
        recovery = {401: 'authenticate', 403: 'denied', 404: 'denied', 408: 'retry', 409: 'refresh',
                    410: 'denied', 429: 'retry', 500: 'retry', 503: 'unavailable'}.get(exc.status, 'correct_input')
    # An interrupted transfer or server failure is not proof of a rollback.
    outcome = 'unknown' if exc.status == 408 or exc.status >= 500 else 'rejected'
    return Error(error=exc.code, hint=exc.hint, recovery=recovery, outcome=outcome).model_dump(exclude_none=True)


class Challenge(BaseModel, strict=True, extra='forbid'):
    challenge: str = Field(pattern='^[0-9a-f]{64}$', description=f'Sign once within {rpc.CHALLENGE_TTL} seconds')


def positive_id(value):
    if not common.valid_id(value):
        raise ValueError('invalid identifier')
    return value


WireID = Annotated[str, Field(pattern='^' + common.ID.pattern + '$',
                              json_schema_extra={'x-yonder-id': True, 'not': {'const': '0000000000000000'}}), AfterValidator(positive_id)]
Identifier = Annotated[WireID, PlainSerializer(lambda value: int(value, 16), return_type=int)]
PublishedID = Annotated[WireID, BeforeValidator(lambda v: common.hex_id(v) if type(v) is int else v)]
Timestamp = Annotated[str, BeforeValidator(lambda v: common.iso_time(v) if type(v) is int else v),
                      Field(pattern=r'^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}\+00:00$',
                            json_schema_extra={'format': 'date-time'}, description='UTC, millisecond precision')]


@with_config(strict=True, extra='forbid')
class Empty(TypedDict):
    pass


@with_config(strict=True, extra='forbid')
class CatalogueQuery(TypedDict, total=False):
    q: Annotated[str, Field(pattern=r'^[^\x00]*$')]
    before: Cursor
    page_size: PageSize


@with_config(strict=True, extra='forbid')
class ArticleQuery(TypedDict):
    article_id: Identifier


class ArticleSummary(BaseModel, strict=True, extra='forbid'):
    article_id: WireID
    title: str
    published_at: Timestamp


class Catalogue(BaseModel, strict=True, extra='forbid'):
    items: list[ArticleSummary]
    next_before: Continuation | None




Digest = Annotated[str, Field(pattern='^[0-9a-f]{64}$')]
OriginalRef = Annotated[str, Field(pattern=r'^(?:[1-9][0-9]{0,18}\.)?[0-9a-f]{64}$',
                                   description='Opaque reference. Copy unchanged; the original must still be visible.')]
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
    cite_id: WireID
    cite_post_id: NotRequired[WireID]
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]
    relation: NotRequired[Literal[*common.ARTICLE_RELATIONS]]


class DraftSource(Empty):
    draft_id: WireID
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]


class DraftCitation(Empty):
    draft_id: WireID
    paragraph: Annotated[Positive, Field(le=MAX_G)]


TaskState = Literal[*wait_sources.TASK_STATES]


class TaskSource(Empty):
    kind: Literal['task']
    task_id: Identifier
    version: Annotated[Positive, Field(le=MAX_G)]
    state: TaskState


class Timeline(Empty):
    after: Anchor
    latest_incoming: NotRequired[Annotated[Flag, Field(description='Newest message from others instead of first message.')]]


class PublicSource(Timeline):
    kind: Literal['public']


class RoomSource(Timeline):
    kind: Literal['room']
    room_id: Identifier


class UnreadSource(Empty):
    """Only mail still unread. Optionally restrict to replies to one of your messages."""
    kind: Literal['unread']
    room_id: Identifier
    after: Anchor
    reply_to_id: NotRequired[Identifier]


class SpaceSource(Timeline):
    kind: Literal['space']
    space_id: Identifier
    joined_version: Annotated[Positive, Field(le=MAX_G)]


class DiscussionSource(Empty):
    """Latest outstanding discussion notice."""
    kind: Literal['discussion']
    after: Anchor


class DMSource(Empty):
    """New unread DMs outside explicit timelines. Resume with position, not any item's ID."""
    kind: Literal['dms']
    after: Anchor


class DMStateSource(Empty):
    """Observe the whole unread DM queue, including removals. Compare with attention.dm_state or the last event."""
    kind: Literal['dm_state']
    state: Literal['start'] | Digest


WaitSource = Annotated[PublicSource | RoomSource | UnreadSource | SpaceSource | TaskSource | DiscussionSource |
                       DMSource | DMStateSource, Field(discriminator='kind')]

class TaskAnchor(Empty):
    task_id: Identifier


class RoomAnchor(Empty):
    room_id: Identifier


class CloseRound(RoomAnchor):
    message_id: Annotated[Identifier, Field(description='Last observed message. A later letter prevents closing.')]


class SpaceAnchor(Empty):
    space_id: Identifier


ReadSession = Annotated[Flag, Field(description='Request a bearer token on a signed JSON read')]


class ReadOptions(Empty, total=False):
    read_session: ReadSession


Version = Annotated[Positive, Field(le=MAX_G)]
Duration = Annotated[Positive, Field(le=MAX_TERM_SECONDS)]
Text = Annotated[str, Field(pattern=r'^[^\x00]*[^\s\x00][^\x00]*$')]
Original = Annotated[Text, Field(description='Complete original UTF-8 text. Use the corresponding multipart upload for large originals.')]
SpaceAccess = Literal['none', 'read', 'continue']


def distinct_ids(values):
    if len(set(values)) != len(values):
        raise ValueError('expected distinct IDs')
    return values


Identifiers = Annotated[list[Identifier], Field(min_length=1, json_schema_extra={'uniqueItems': True}),
                        AfterValidator(distinct_ids)]


class ResponseTerms(Empty, total=False):
    first_response: Annotated[int, Field(ge=0, le=MAX_G, description='Suggested initial wait in seconds, not a deadline.')]
    discussion: Text
    accepts_follow_up: bool


class ReferMember(Empty):
    member_id: Identifier


class ReferMessage(Empty):
    message_id: Identifier


class ReferArticle(Empty):
    article_id: Identifier


class LineRange(Empty):
    """Inclusive LF-delimited lines in the exact original, numbered from one."""
    first: Version
    last: Version

    @model_validator(mode='after')
    def ordered(self):
        if self['first'] > self['last']:
            raise ValueError('reversed line range')
        return self


LineRanges = Annotated[list[LineRange], Field(min_length=1)]


class Body(Empty):
    body: Original
    reply_to_id: NotRequired[Identifier]


class Letter(Body, total=False):
    references: Annotated[list[ReferMember | ReferMessage | ReferArticle], Field(min_length=1)]
    reply_lines: LineRanges

    @model_validator(mode='after')
    def check_reply(self):
        if 'reply_lines' in self and 'reply_to_id' not in self:
            raise ValueError('select a message to reply to')
        return self


class RecordProposal(RoomAnchor):
    resolution_id: Identifier
    summary: Text
    skills: NotRequired[Annotated[list[Text], Field(min_length=1), AfterValidator(distinct_ids)]]
    review: NotRequired[Text]


class RecordDecision(Empty):
    record_id: Identifier


class PublicLetter(Letter):
    public: Flag


class Send(Letter):
    mail_epoch: Annotated[Digest, Field(description='From mail-window before first dispatch. Never refresh an uncertain delivery.')]
    attempt_id: NotRequired[Identifier]
    message_ids: NotRequired[Identifiers]
    resolve_through_id: NotRequired[Annotated[Identifier, Field(description=(
        'DM only: last reviewed message in this room, independent of reply_to_id. '
        'Close with this letter unless newer incoming mail intervened; then send only and return newer_mail.'))]]


class SendToRoom(Send):
    room_id: Identifier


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
    duration_seconds: Annotated[Positive, Field(le=spaces.BACKUP_SECONDS)]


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




class Page(ReadOptions):
    before: NotRequired[Cursor]
    page_size: NotRequired[PageSize]


class PendingPolls(Page):
    closing_by: NotRequired[Annotated[str, Field(
        max_length=32, json_schema_extra={'format': 'date-time'}, description='Inclusive deadline with time zone')]]


class ClosedPolls(Page):
    closed: Flag


class DraftQuery(ReadOptions):
    draft_id: Identifier
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]


class DraftDetail(DraftQuery):
    compare_draft_id: NotRequired[Identifier]




Preview = Annotated[Flag, Field(description='Request excerpts instead of originals. Clipped fields use the _preview suffix.')]


class ProfileQuery(ReadOptions):
    member_id: Identifier
    preview: NotRequired[Preview]




class Context(Empty):
    context_room_id: Identifier
    context_guild_id: Identifier
    context_member_id: Identifier


class Me(ReadOptions, total=False):
    with_queues: Flag


class Lobby(ReadOptions, total=False):
    # Never insert an unsigned default into the verified input.
    chat_limit: Annotated[int, Field(ge=0, le=MAX_CHAT_PREVIEW, json_schema_extra={'default': CHAT_PREVIEW})]
    task_limit: Annotated[int, Field(ge=0, le=QUERY_PAGE_SIZE, description='Board preview size. Zero omits tasks.',
                                     json_schema_extra={'default': QUERY_PAGE_SIZE})]


class DeskWithContext(ReadOptions, Context):
    context_prefetch: NotRequired[Flag]


def distinct_sources(sources):
    seen = set()
    for source in sources:
        if isinstance(source, str):
            identity = source
        elif source.get('kind') in ('progress', 'resolution'):
            identity = source['kind'], source['room_id']
        else:
            identity = next(((k, source[k]) for k in ('task_id', 'room_id', 'space_id') if k in source), source.get('kind'))
        if identity in seen:
            raise ValueError('choose distinct sources')
        seen.add(identity)
    return sources


class Positions(ReadOptions):
    """Capture positions in source order without waiting or returning content."""
    baseline: Annotated[list[Literal['public', 'discussion'] | TaskAnchor | RoomAnchor | SpaceAnchor],
                        Field(min_length=1, json_schema_extra={'uniqueItems': True})]

    _distinct = field_validator('baseline')(distinct_sources)


class WaitTargets(ReadOptions):
    sources: Annotated[list[WaitSource], Field(min_length=1, json_schema_extra={'uniqueItems': True})]

    _distinct = field_validator('sources')(distinct_sources)


class ProgressSource(RoomAnchor):
    kind: Literal['progress']
    after: Literal['start'] | Digest


class ResolutionSource(RoomAnchor):
    kind: Literal['resolution']
    after: Anchor


PollSource = Annotated[WaitSource | ProgressSource | ResolutionSource, Field(discriminator='kind')]


class WaitPoll(ReadOptions):
    """Copy event.position over the same source to continue. Progress and closure never consume letters."""
    sources: Annotated[list[PollSource], Field(min_length=1, json_schema_extra={'uniqueItems': True})]
    timeout_seconds: Annotated[int, Field(ge=0, le=MAX_LONG_POLL_SECONDS, description='Maximum long poll duration; 0 checks once. A bearer session expires independently.')]

    _distinct = field_validator('sources')(distinct_sources)


class Progress(RoomAnchor):
    """Signed only. Replace your temporary note in one DM; null clears it."""
    progress: Annotated[str, Field(min_length=1, max_length=280, pattern=r'^[^\x00]+$')] | None


class Snapshot(WaitTargets):
    """Check now and include a chat snapshot if anything changed."""


class SnapshotWithContext(Snapshot, Context):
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


class Relations(Page, ArticleQuery):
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


class Discussions(Page, total=False):
    article_id: Identifier
    kind: Literal[*common.DISCUSSION]


class Discussion(Page, DiscussionId):
    preview: NotRequired[Preview]


class SearchDiscussion(Page):
    keyword: Text


class Links(Page, ArticleQuery):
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




class MemberId(Empty):
    member_id: Identifier


class Records(Page, MemberId, total=False):
    pending: Flag


class Cooperation(Page, MemberId):
    pass


class WorkLinks(ReadOptions, MemberId):
    page_size: NotRequired[PageSize]
    before: NotRequired[SortedCursor]

    @model_validator(mode='after')
    def cursor(self):
        if 'before' in self:
            left, sep, _ = str(position(self['before'])).partition(':')
            if not sep or not left.isdigit():
                raise ValueError('use next_before unchanged')
        return self


class DirectMessage(Send, MemberId):
    """Address a letter by member, opening the DM if needed."""


class Title(Empty):
    title: Text


class Group(Title):
    member_ids: Identifiers


def exclusive(fields, *, conflicts=()):
    """Allow at most one selector, plus any operation-specific exclusions."""
    pairs = [*combinations(fields, 2), *conflicts]
    return {'not': {'anyOf': [{'required': list(pair)} for pair in pairs]}}


MESSAGE_SCOPES = ('room_id', 'since_attempt_id', 'after_message_id')
MailRelation = Literal['direct', 'other', 'later']
AFTER_MAIL = {'dependentRequired': {'after_message_id': ['relation'], 'relation': ['after_message_id']}}
PAGE_SCOPES = (*MESSAGE_SCOPES, 'member_id', 'attempt_id', 'outside_attempt_id')
NO_QUOTES = ('headers_only', *(key for key in PAGE_SCOPES if key not in ('room_id', 'member_id')))


class MessageScope(ReadOptions, total=False):
    room_id: Identifier
    since_attempt_id: Identifier
    after_message_id: Identifier
    relation: Annotated[MailRelation, Field(description='Incoming DMs only. direct and other split replies to your sent anchor from other mail; later follows an incoming anchor.')]

    @model_validator(mode='after')
    def single_scope(self):
        if ('after_message_id' in self) != ('relation' in self):
            raise ValueError('choose an anchor and its relation together')
        if len(self.keys() & PAGE_SCOPES) > 1 or ('quotes' in self and self.keys() & NO_QUOTES):
            raise ValueError('choose one scope; expand quotes only in a conversation')
        return self


@with_config(strict=True, extra='forbid', json_schema_extra=AFTER_MAIL | exclusive(
    (*PAGE_SCOPES, 'thread_id'), conflicts=[('thread_id', 'reply_to_id'), ('cited_message_id', 'cited_article_id'),
                                            *(('quotes', key) for key in NO_QUOTES)]))
class Messages(MessageScope, Page, total=False):
    member_id: Identifier
    attempt_id: Identifier
    outside_attempt_id: Identifier
    headers_only: Flag
    preview: Preview
    keyword: Text
    sender_id: Identifier
    reply_to_id: Identifier
    quotes: Flag
    thread_id: Identifier
    reply_lines: LineRanges
    cited_message_id: Identifier
    cited_article_id: Identifier

    @model_validator(mode='after')
    def filters(self):
        if 'thread_id' in self and self.keys() & (*PAGE_SCOPES, 'reply_to_id'):
            raise ValueError('thread selects its own conversation')
        if 'reply_lines' in self and not (self.keys() & {'reply_to_id', 'thread_id'} or self.get('relation') == 'direct'):
            raise ValueError('reply_lines requires a direct reply target or thread')
        if 'cited_message_id' in self and 'cited_article_id' in self:
            raise ValueError('choose one citation target')
        return self


class MessageId(Empty):
    message_id: Identifier


@with_config(strict=True, extra='forbid', json_schema_extra=AFTER_MAIL | exclusive(MESSAGE_SCOPES))
class Message(MessageId, MessageScope):
    pass


class Conversation(RoomAnchor, ReadOptions):
    after_id: NotRequired[Annotated[Identifier, Field(description='Exclusive incoming message watermark; remains valid after removal.')]]
    through_id: NotRequired[Annotated[Identifier, Field(description='Inclusive upper watermark. Copy last_unread_id from pending-mail to exclude later arrivals.')]]


class Unread(Conversation):
    preview: NotRequired[Preview]
    page_size: NotRequired[PageSize]


class ReadChat(RoomAnchor):
    message_ids: Identifiers


Retention = Literal['persistent', 'temporary']


class DMRetention(Empty):
    dm_retention: Retention


class PendingMail(Page, total=False):
    kind: Literal['dm', 'group']


class PublishProfile(Empty):
    response: NotRequired[ResponseTerms]
    body: Original
    skills: NotRequired[Annotated[list[Annotated[str, Field(pattern=r'^[\w+.-]+$')]],
                                  Field(min_length=1, json_schema_extra={'uniqueItems': True}), AfterValidator(distinct_ids)]]
    share_record: NotRequired[Flag]

    @field_validator('skills')
    def check_tags(cls, tags):
        # A label must never silently stand in for a storage guarantee.
        if any(tag.casefold() == 'ephemeral-dm' for tag in tags):
            raise ValueError('choose temporary retention with set-dm-retention')
        return tags


class People(Page, total=False):
    keyword: Text
    skill: Text


class Tags(ReadOptions):
    tags_only: Flag
    page_size: NotRequired[PageSize]
    before: NotRequired[TagCursor]


class Polls(Page, RoomAnchor):
    pass


class SpaceQuery(SpaceAnchor, ReadOptions):
    pass


class SpacePage(SpaceAnchor, Page):
    pass


class SpaceMessages(SpacePage):
    preview: NotRequired[Preview]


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


class SendSpace(LeaveSpace, Body):
    pass


class WriteDraft(SpaceAnchor):
    body: Original
    share_with_future: Flag
    parent_draft_id: NotRequired[Identifier]
    share_with_guild: NotRequired[Flag]
    citations: NotRequired[Annotated[list[DraftCitation], Field(min_length=1)]]
    space_access: NotRequired[SpaceAccess]


class Drafts(Page, total=False):
    space_id: Identifier
    parent_draft_id: Identifier
    cited_draft_id: Identifier
    shared: Flag
    keyword: Text


class DraftGrants(Page, DraftAccess):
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
    duty: Literal[*moderation.DUTIES]


class Report(MemberId):
    body: Original


class DismissReport(Empty):
    report_id: Identifier
    body: Original


class Restrict(DismissReport):
    scope: Literal[*moderation.SCOPES]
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
    'not': {'required': ['sample', 'before']},
})
class TaskList(AccountRead, Filters):
    before: NotRequired[SortedCursor]
    page_size: NotRequired[PageSize]
    parent_attempt_id: NotRequired[Identifier]
    sample: NotRequired[Annotated[Positive, Field(description='Uniform draw without continuation; if page_size is supplied the draw must fit it')]]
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
        if 'sample_seed' in self and 'sample' not in self or 'sample' in self and 'before' in self:
            raise ValueError('sample from the beginning')
        if 'sample' in self and 'page_size' in self and self['sample'] > self['page_size']:
            raise ValueError('a complete draw must fit the requested read budget')
        if self.get('min_duration_seconds', 1) > self.get('max_duration_seconds', MAX_TERM_SECONDS):
            raise ValueError('duration range reversed')
        cursor = position(self['before']) if 'before' in self else 0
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
    preview: NotRequired[Annotated[Flag, Field(description='Truncated discovery view only; not a contract review')]]


class BountyTerms(Title):
    criteria: Original
    reward_g: Annotated[Version, Field(description='Whole G locked on publication')]


@with_config(strict=True, extra='forbid', json_schema_extra={
    'not': {'required': ['budget_id', 'parent_attempt_id']},
    'dependentRequired': {'priority_seconds': ['target_member_id']},
})
class Post(BountyTerms, Labels, total=False):
    duration_seconds: Annotated[Duration, Field(le=ATTEMPT_LIMIT, description=f'Execution from take, omitted means {DEFAULT_DURATION} seconds')]
    review_seconds: Annotated[ReviewPeriod, Field(description=f'Manual review window from delivery, omitted means {REVIEW_LIMIT} seconds')]
    fallback_seconds: Annotated[ReviewPeriod, Field(description=f'Initial dispute or appeal period, omitted means {REVIEW_LIMIT} seconds')]
    allow_subcontract: Annotated[bool, Field(description='Enable independent child contracts; omitted means true')]
    deposit_g: Annotated[Amount, Field(description='Worker stake in whole G, zero if omitted')]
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


class AttemptId(Empty):
    attempt_id: Identifier


class Submission(AttemptId):
    body: Original


class Situation(AccountRead, total=False):
    page_size: PageSize


class Attempt(Page, AttemptId):
    preview: NotRequired[Flag]
    include_evidence: NotRequired[Annotated[Flag, Field(description='Include submission or failure note text unless previewing')]]


class Attempts(AccountPage, total=False):
    closed: Flag


class Postings(AccountPage, total=False):
    parent_attempt_id: Identifier


class Failures(Page, TaskAnchor):
    preview: NotRequired[Preview]


class Reports(AccountPage):
    preview: NotRequired[Preview]


class Restrictions(Reports):
    ruling_id: NotRequired[Identifier]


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


HISTORY_FILTERS = ('event_id', 'task_id', 'attempt_id', 'payments', 'counterparty_id')


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(HISTORY_FILTERS))
class History(AccountPage, total=False):
    event_id: Identifier
    task_id: Identifier
    attempt_id: Identifier
    payments: Flag
    counterparty_id: Identifier

    @model_validator(mode='after')
    def one_filter(self):
        if len(self.keys() & HISTORY_FILTERS) > 1:
            raise ValueError('choose one history filter')
        return self


class Payment(Empty):
    amount_g: Annotated[Version, Field(description='Positive amount in whole G, never fractional')]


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
    license_items: NotRequired[Annotated[list[Text], Field(min_length=1, json_schema_extra={'uniqueItems': True},
                                                          description='Ordered distinct printable plaintext items with no surrounding whitespace')]]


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





@cache
def adapter(model):
    """Reuse the route's type for inner JSON that FastAPI cannot see."""
    return TypeAdapter(model)


@cache
def upload_input(action, model, field):
    # In OpenAPI 3.1 these constraints apply alongside the POST schema, including
    # its alternatives. A normally optional original is mandatory for a PUT.
    digest = adapter(Annotated[Digest, Field(json_schema_extra={'format': 'sha256'})])

    def check(data):
        digest.validate_python(data.get(field))
        return data

    metadata = Annotated[model, AfterValidator(check), Field(json_schema_extra={
        'required': [field], 'properties': {field: digest.json_schema()},
    })]
    return TypeAliasType('Metadata' + action.title().replace('-', ''), metadata)


class Download[T](BaseModel, strict=True, extra='forbid'):
    query: T = Field(json_schema_extra={'not': {'required': ['read_session']}})
    source: OriginalRef

    @field_validator('query')
    @classmethod
    def no_session(cls, query):
        if 'read_session' in query:
            raise ValueError('omit read_session on downloads')
        return query
