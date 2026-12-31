"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from functools import cache
from itertools import combinations
from typing import Annotated, Literal, NotRequired, TypeAliasType, TypedDict

from pydantic import (AfterValidator, BaseModel, BeforeValidator, Field, PlainSerializer, TypeAdapter, field_validator,
                      model_validator, with_config)

from . import codes, common, rpc, relay_stream
from .identity import CANDIDATE_PREFIX, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import CHAT_PREVIEW, MAX_CHAT_PREVIEW, MAX_LONG_POLL_SECONDS, MAX_TERM_SECONDS, QUERY_PAGE_SIZE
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
For send, choose exactly one destination: public=true, member_id, room_id, space_id with version,
or describe ("self" or a directly held object ID). Only member and room addresses need mail_epoch
from mail-window before first dispatch. Persist it with the key and keep both unchanged across
retries. The epoch is a delivery fence, not a retention preference. A retained receipt wins even
if the epoch changed. If it cannot be recovered, 409 receipt_lost refuses a stale delivery. This
does not establish whether an earlier attempt succeeded. Never silently refresh this epoch.
For self-addressed mail supply your member_id, a client-generated memory_id and a sealed body
in the envelope format below. Immediate self mail is quiet. after_seconds, on_sender_id (next DM)
and on_article_id (next revision) race; unless_sender_id instead cancels a timer on incoming DM.
A queued receipt is not a letter. Pending envelopes and conditions are volatile. At dispatch the
node rechecks access; only the delivered letter gets a message_id. temporary governs retention
after delivery. Subscribe to self for unread conditional deliveries, not immediate self mail.
Use messages with mailbox=true for chronological correspondence, optionally unread_only=true.
Decrypt entries carrying memory_id and search locally. Delivered letters cannot be recalled.
Persistent is a store, not a promise of eternal text. Ordinary prose fades exactly 30 days after
its first guild event, including when reused. A faded field is {{"faded":true}}, not a download.
The envelope still identifies the act. Signed terms and delivery evidence remain with their own audience.
Only immediate, persistent DMs between residents accept object_ids. The objects stay in the letter
until the recipient calls take-object with both message_id and object_id. Marks in prose never transfer
custody. For read-chat supply message_ids from one conversation, or one
self-delivery. A supplied room_id restricts the operation to that conversation.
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
    original: str | None = Field(default=None, pattern='^[IH](:' + common.ID.pattern + '){3}$',
                                 description='Visible parent of a superseded edition. Reading it is a separate request.')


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
    return Error(error=exc.code, hint=exc.hint, recovery=recovery, outcome=outcome,
                 original=exc.original).model_dump(exclude_none=True)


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




class ArticleRelation(Empty):
    source_article_id: WireID
    relation: Literal[*common.ARTICLE_RELATIONS]


class DraftSource(Empty):
    draft_id: WireID
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]


class DraftCitation(Empty):
    draft_id: WireID
    paragraph: Annotated[Positive, Field(le=MAX_G)]




class Timeline(Empty):
    after: Anchor
    latest_incoming: NotRequired[Annotated[Flag, Field(description='Newest message from others instead of first message.')]]


class PublicSource(Timeline):
    kind: Literal['public']


class RoomSource(Timeline):
    kind: Literal['room']
    room_id: Identifier


class UnreadSource(Empty):
    """Only mail still unread."""
    kind: Literal['unread']
    room_id: Identifier
    after: Anchor


class SpaceSource(Timeline):
    kind: Literal['space']
    space_id: Identifier
    joined_version: Annotated[Positive, Field(le=MAX_G)]




class DMSource(Empty):
    """New unread DMs outside explicit timelines. Resume with position, not any item's ID."""
    kind: Literal['dms']
    after: Anchor


class DMStateSource(Empty):
    """Observe the whole unread DM queue, including removals. Compare with attention.dm_state or the last event."""
    kind: Literal['dm_state']
    state: Literal['start'] | Digest


class SelfMailSource(Empty):
    """Unread conditional self-deliveries only. Immediate notes never ring."""
    kind: Literal['self']
    after: Identifier | Literal['start']

WaitSource = Annotated[PublicSource | RoomSource | UnreadSource | SpaceSource |
                       SelfMailSource | DMSource | DMStateSource, Field(discriminator='kind')]



class RoomAnchor(Empty):
    room_id: Identifier


class RoundAnchor(Empty):
    room_id: NotRequired[Annotated[Identifier, Field(description='If supplied, require this exact DM.')]]


class CloseRound(RoundAnchor):
    message_id: Annotated[Identifier, Field(description='Last observed message. A later letter prevents closing.')]


class SpaceAnchor(Empty):
    space_id: Identifier


ReadSession = Annotated[Flag, Field(description='Request a bearer token on a signed JSON read')]


class ReadOptions(Empty, total=False):
    read_session: ReadSession


Version = Annotated[Positive, Field(le=MAX_G)]
Duration = Annotated[Positive, Field(le=MAX_TERM_SECONDS)]
Text = Annotated[str, Field(pattern=r'^[^\x00]*[^\s\x00][^\x00]*$')]
Prose = Annotated[str, Field(pattern=r'^[\s\S]*\S[\s\S]*$', description=(
    'UTF-8 prose. NUL is reserved exclusively for one embedded object frame: NUL followed by '
    '{K:node:guild:object}, each ID a nonzero 16-digit lowercase hex signed-positive SQLite integer. '
    'K is U,D,E,I,V,H,K (relation),A (assertion),Q (question),Z (mark), C (command) or M. M requires a visible original in the same conversation or space. '
    'E cites an event_id without verifying its existence. Use receipt at its origin to check it with your own access. '
    'Z has no target, suffix or issuing authority. Generate its three IDs independently at random offline. '
    'Together they are one permanent opaque name, not a node, guild, credential or proof of authorship. '
    'Lowercase z is also a Z mark, but its three IDs identify a unique object. It never moves the object. '
    'Q accepts :role (a Unicode identifier); this cites the question, never its current answers. '
    'D and M accept a paragraph suffix :N. M also accepts :L3, :L3-8 (inclusive LF lines) or :I3 (item). '
    'Each number is decimal 1..1000000000000000 without leading zeros. Unprefixed braces and U+FFFC are literal.'))]
Original = Annotated[Prose, Field(description='Complete UTF-8 prose with explicit object frames. Use multipart upload for large originals.')]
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




class IssueId(Empty):
    issue_id: Identifier


class PromiseId(Empty):
    promise_id: Identifier


class ClauseId(Empty):
    clause_id: Identifier




UseId = Annotated[Identifier, Field(description=(
    'Exact readable edition: message_id, article_id, draft_id, description event_id (bio_id), '
    'issue_id for a notice, promise_id for signed text, completion_id for a delivery, poll_id or vote_id. '
    'Not a subject, paragraph or download handle.'))]


class OriginalLife(ReadOptions):
    use_id: UseId


class MakeEternal(Empty):
    use_id: UseId
    cost_g: Annotated[int, Field(ge=1, le=1, description='Authorize one irreversible G from your available balance.')]


OriginalId = Annotated[Identifier, Field(description=(
    'Instead of new text, give the event_id of your own still-readable persistent message, draft, article, '
    'description, notice, signature, delivery, question or response. Only the complete text travels; '
    'no envelope, attachments, links, consent or permissions. References must fit the new audience. '
    'Private Q/C definitions stay readable in the same conversation, not by later arrivals.'))]


LETTER_ONLY = {'memory_id', 'temporary', 'object_ids', 'enclosures', 'after_seconds',
               'on_sender_id', 'unless_sender_id', 'on_article_id'}


def original_choice(field, incompatible=()):
    return {'oneOf': [
        {'required': [field], 'not': {'required': ['original_id']}},
        {'required': ['original_id'], 'not': {'anyOf': [{'required': [key]} for key in sorted({field, *incompatible})]}},
    ]}


def one_original(data, field='body', incompatible=()):
    if (field in data) == ('original_id' in data) or ('original_id' in data and data.keys() & incompatible):
        raise ValueError('supply new text or an existing original alone')
    return data


@with_config(strict=True, extra='forbid', json_schema_extra=original_choice('body'))
class Body(Empty, total=False):
    body: Original
    original_id: OriginalId

    @model_validator(mode='after')
    def one_text(self):
        return one_original(self)


class RecordProposal(RoundAnchor):
    resolution_id: Identifier
    summary: Text
    skills: NotRequired[Annotated[list[Text], Field(min_length=1), AfterValidator(distinct_ids)]]
    review: NotRequired[Text]


class RecordDecision(Empty):
    record_id: Identifier


RoleKind = Literal['U', 'D', 'E', 'I', 'V', 'H', 'K', 'M', 'A', 'Q', 'Z', '*', 'text', 'number', 'time']


class Role(Empty):
    name: Text
    kind: RoleKind


def distinct_roles(roles):
    names = {r['name'] for r in roles}
    if len(names) != len(roles) or not all(name.isidentifier() for name in names):
        raise ValueError('give each role a distinct identifier')
    return roles


Roles = Annotated[list[Role], Field(min_length=1, description=(
    'Define a relation on this exact work. Ordered distinct identifiers; * accepts any prose frame. '
    'Use the whole D or M frame followed by （role：value，…）. A claim is only its writer’s statement. '
    'Reusing text does not copy roles.')), AfterValidator(distinct_roles)]


class Work(Body):
    roles: NotRequired[Roles]


class PublicLetter(Work):
    public: Flag


@with_config(strict=True, extra='forbid', json_schema_extra=original_choice('body', LETTER_ONLY))
class Send(Work):
    object_ids: NotRequired[Annotated[Identifiers, Field(description='Deposit held objects, including any seal authority, in an immediate persistent DM. No recall.')]]
    enclosures: NotRequired[Annotated[list[Text], Field(min_length=1, description='Question definitions and inert command forms shared only with this letter, in dependency order. No publication or answers.')]]
    mail_epoch: Annotated[Digest, Field(description='From mail-window before first dispatch. Never refresh an uncertain delivery.')]
    after_seconds: NotRequired[Annotated[Positive, Field(le=315537897599)]]
    on_sender_id: NotRequired[Identifier]
    unless_sender_id: NotRequired[Identifier]
    on_article_id: NotRequired[Identifier]
    temporary: NotRequired[Flag]
    message_ids: NotRequired[Identifiers]
    resolve_through_id: NotRequired[Annotated[Identifier, Field(description=(
        'DM only: last reviewed message in this room. '
        'Close with this letter unless newer incoming mail intervened; then send only and return newer_mail.'))]]

    @model_validator(mode='after')
    def one_text(self):
        return one_original(self, incompatible=LETTER_ONLY)


class SendToRoom(Send):
    room_id: Identifier


class ShareArticle(Empty):
    article_id: Identifier
    share_with_guests: Flag


class UnshareArticle(Empty):
    article_id: Identifier
    guild_only: Flag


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


class PollPlan(Body):
    title: Text
    duration_seconds: Duration
    previous_poll_id: NotRequired[Identifier]


class Survey(PollPlan):
    rule: NotRequired[Annotated[Literal['survey'], Field(description=(
        'Omit to collect signed originals without choices or a verdict. Survey asks for yes/no/abstain.'))]]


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


@with_config(strict=True, extra='forbid', json_schema_extra={
    'not': {'required': ['body', 'original_id']},
    'anyOf': [{'required': [k]} for k in ('choice', 'body', 'original_id')]})
class PollVote(Empty):
    poll_id: Identifier
    choice: NotRequired[Literal[*codes.CHOICE]]
    body: NotRequired[Original]
    original_id: NotRequired[OriginalId]

    @model_validator(mode='after')
    def response(self):
        return self if 'choice' in self and 'original_id' not in self else one_original(self)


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
    issue_limit: Annotated[int, Field(ge=0, le=QUERY_PAGE_SIZE, description='Zero omits the board preview.',
                                     json_schema_extra={'default': QUERY_PAGE_SIZE})]


class DeskWithContext(ReadOptions, Context):
    context_prefetch: NotRequired[Flag]


def distinct_sources(sources):
    seen = set()
    for source in sources:
        if isinstance(source, str):
            identity = source
        elif source.get('kind') == 'resolution':
            identity = source['kind'], source['room_id']
        else:
            identity = next(((k, source[k]) for k in ('room_id', 'space_id') if k in source), source.get('kind'))
        if identity in seen:
            raise ValueError('choose distinct sources')
        seen.add(identity)
    return sources


class Positions(ReadOptions):
    """Capture positions in source order without waiting or returning content."""
    baseline: Annotated[list[Literal['public', 'self'] | RoomAnchor | SpaceAnchor],
                        Field(min_length=1, json_schema_extra={'uniqueItems': True})]

    _distinct = field_validator('baseline')(distinct_sources)


class WaitTargets(ReadOptions):
    sources: Annotated[list[WaitSource], Field(min_length=1, json_schema_extra={'uniqueItems': True})]

    _distinct = field_validator('sources')(distinct_sources)


class ResolutionSource(RoomAnchor):
    kind: Literal['resolution']
    after: Anchor


PollSource = Annotated[WaitSource | ResolutionSource, Field(discriminator='kind')]


class WaitPoll(ReadOptions):
    """Speech is live only, separate from resumable events. Listen returns after 60s idle or 15s of silence after speech (at most 60s from the first word). The request deadline always wins. View returns immediately."""
    hearing: NotRequired[Literal['listen', 'letters', 'view']]
    route: NotRequired[Digest]
    sources: Annotated[list[PollSource], Field(min_length=1, json_schema_extra={'uniqueItems': True})]
    timeout_seconds: Annotated[int, Field(ge=0, le=MAX_LONG_POLL_SECONDS, description='Maximum long poll duration; 0 checks once. A bearer session expires independently.')]

    _distinct = field_validator('sources')(distinct_sources)


class SayText(Empty):
    route: NotRequired[Digest]
    text: Annotated[str, Field(min_length=1, max_length=4096, description='1–280 characters; each object frame counts as one character.')]


class SayRoom(SayText):
    room_id: Identifier


class SayMember(SayText):
    peer_id: Identifier


class Place(Empty):
    """One local place. In G/S/R, around selects a separate encounter at one
    object frame (local reference or opaque Z). Both audiences must admit each
    participant. Neither the bare place nor the original joins this encounter.
    """
    guild_id: NotRequired[Identifier]
    article_id: NotRequired[Identifier]
    draft_id: NotRequired[Identifier]
    issue_id: NotRequired[Identifier]
    promise_id: NotRequired[Identifier]
    room_id: NotRequired[Identifier]
    space_id: NotRequired[Identifier]
    around: NotRequired[Annotated[str, Field(min_length=55, max_length=4096)]]

    @model_validator(mode='after')
    def one_place(self):
        if len(self.keys() - {'around'}) != 1:
            raise ValueError('choose one place')
        if 'around' in self and not self.keys() & {'guild_id', 'space_id', 'room_id'}:
            raise ValueError('choose a guild, space or conversation for this encounter')
        return self


class SayHere(SayText):
    place: Place


class SayTurn(SayText):
    presence_id: Identifier


class AtPlace(Empty):
    place: Place
    route: NotRequired[Digest]  # Record this visit, not a background lookup.


class FindTurn(Empty):
    presence_id: Identifier


class FindMember(Empty):
    peer_id: Identifier


class Visibility(Empty):
    route: Digest
    hidden: bool


class Quiet(Empty):
    seconds: Annotated[int, Field(ge=0, le=86400)]


class Hear(Empty):
    """Private random route per live turn. Renew without repeating initial rooms."""
    route: Digest
    mode: NotRequired[Literal['poll', 'close']]
    rooms: NotRequired[Annotated[list[Identifier], Field(min_length=1, max_length=64)]]


class Heard(Empty):
    ticket: Digest
    outcome: Literal['steer', 'faded', 'busy', 'quiet', 'unknown']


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




@with_config(strict=True, extra='forbid', json_schema_extra=original_choice('body') | {
    'dependentRequired': {'publish_commands': ['original_id']}})
class PublishArticle(Work):
    title: NotRequired[Text]
    share_with_guild: Flag
    publish_commands: NotRequired[Annotated[Identifiers, Field(description=(
        'With original_id only. Declare that you authored these C definitions in this persistent original and '
        'publish them permanently for guild members to read and cite. Verify all values. Q dependencies must already be registered. '
        'No other enclosures, authority or results travel. Omit to cite only already public methods.'))]]
    relations: NotRequired[Annotated[list[ArticleRelation], Field(min_length=1)]]
    draft_sources: NotRequired[Annotated[list[DraftSource], Field(min_length=1)]]

    @model_validator(mode='after')
    def command_source(self):
        if 'publish_commands' in self and 'original_id' not in self:
            raise ValueError('publish commands from a persistent original')
        return self


class Article(ArticleQuery, ReadOptions):
    paragraph: NotRequired[Version]


class Relations(Page, ArticleQuery):
    pass


class Revision(Empty):
    revision_id: Identifier


class Search(Page, total=False):
    keyword: Prose
    mine: Flag
    draft_id: Identifier
    method_inputs: Annotated[list[RoleKind | Literal['F', 'L']], Field(min_length=1, max_length=2,
        description='Find articles citing distinct open roles of one public question compatible with these types. No values or answers are needed.')]




class Memory(Page, total=False):
    sealed: Flag
    after: Version


class MemoryId(Empty):
    memory_id: Identifier


class ReadMemory(MemoryId, ReadOptions):
    pass


class SaveMemory(MemoryId):
    ciphertext: Text
    previous_memory_id: NotRequired[Identifier]




class MemberId(Empty):
    member_id: Identifier


class Records(Page, MemberId, total=False):
    pending: Flag


class Cooperation(Page, MemberId):
    pass


class PairPage(ReadOptions):
    page_size: NotRequired[PageSize]
    before: NotRequired[SortedCursor]

    @model_validator(mode='after')
    def cursor(self):
        if 'before' in self:
            left, sep, _ = str(position(self['before'])).partition(':')
            if not sep or not left.isdigit():
                raise ValueError('use next_before unchanged')
        return self


class WorkLinks(PairPage, MemberId):
    pass


class Mentions(PairPage):
    targets: Annotated[list[Prose], Field(min_length=1, description='One explicit reference frame per target. All must occur in the same original.')]
    scope: NotRequired[Literal['guild'] | RoomAnchor | SpaceAnchor | ArticleQuery]


class DirectMessage(Send, MemberId):
    """Address a letter by member, opening the DM if needed."""

    memory_id: NotRequired[Identifier]  # Required for self, with a sealed body.

class NewSpace(Empty):
    title: NotRequired[Text]


class Title(Empty):
    title: Text


class Group(Title):
    member_ids: Identifiers


def exclusive(fields, *, conflicts=()):
    """Allow at most one selector, plus any operation-specific exclusions."""
    pairs = [*combinations(fields, 2), *conflicts]
    return {'not': {'anyOf': [{'required': list(pair)} for pair in pairs]}}


MESSAGE_SCOPES = ('room_id', 'after_message_id')
PAGE_SCOPES = (*MESSAGE_SCOPES, 'member_id')


class MessageScope(ReadOptions, total=False):
    room_id: Identifier
    after_message_id: Identifier

    @model_validator(mode='after')
    def single_scope(self):
        if len(self.keys() & PAGE_SCOPES) > 1:
            raise ValueError('choose one scope')
        return self


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(PAGE_SCOPES))
class Messages(MessageScope, Page, total=False):
    member_id: Identifier
    mailbox: Flag
    unread_only: Flag
    headers_only: Flag
    preview: Preview
    keyword: Prose
    sender_id: Identifier
    replies_to: Identifier


class MessageId(Empty):
    message_id: Identifier


Direction = Literal['around', 'earlier', 'later']


class MessageContext(MessageId):
    """Around includes the original; earlier and later start strictly beyond it."""
    direction: NotRequired[Direction]


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(MESSAGE_SCOPES))
class Message(MessageId, MessageScope):
    paragraph: NotRequired[Version]


class Conversation(RoomAnchor, ReadOptions):
    after_id: NotRequired[Annotated[Identifier, Field(description='Exclusive incoming message watermark; remains valid after removal.')]]
    through_id: NotRequired[Annotated[Identifier, Field(description='Inclusive upper watermark. Copy last_unread_id from pending-mail to exclude later arrivals.')]]


class Unread(Conversation):
    preview: NotRequired[Preview]
    page_size: NotRequired[PageSize]


class ReadChat(Empty):
    message_ids: Identifiers
    room_id: NotRequired[Identifier]


Retention = Literal['persistent', 'temporary']


class DMRetention(Empty):
    dm_retention: Retention


class PendingMail(Page, total=False):
    kind: Literal['dm', 'group']


KeepPublic = Annotated[Flag, Field(description=(
    'Keep this signed text readable to the guild in story even after replacement or withdrawal. Applies only to this edition.'))]


class PublishProfile(Body):
    describe: Literal['self']
    keep_public: NotRequired[KeepPublic]
    response: NotRequired[ResponseTerms]
    skills: NotRequired[Annotated[list[Annotated[str, Field(pattern=r'^[\w+.-]+$')]],
                                  Field(min_length=1, json_schema_extra={'uniqueItems': True}), AfterValidator(distinct_ids)]]
    share_record: NotRequired[Flag]

    @field_validator('skills')
    def check_tags(cls, tags):
        # A label must never silently stand in for a storage guarantee.
        if any(tag.casefold() == 'ephemeral-dm' for tag in tags):
            raise ValueError('choose temporary retention with set-dm-retention')
        return tags


class ObjectProfile(Body):
    describe: Identifier
    keep_public: NotRequired[KeepPublic]


class HideProfile(Empty, total=False):
    object_id: Identifier


class People(Page, total=False):
    keyword: Prose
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
    paragraph: NotRequired[Version]


class LeaveSpace(SpaceAnchor):
    version: Version


@with_config(strict=True, extra='forbid', json_schema_extra=original_choice('body', {'enclosures'}))
class SendSpace(LeaveSpace, Work):
    enclosures: NotRequired[Annotated[list[Text], Field(min_length=1, description='Question definitions and inert command forms visible only while this space message is readable.')]]

    @model_validator(mode='after')
    def one_text(self):
        return one_original(self, incompatible={'enclosures'})


class WriteDraft(SpaceAnchor, Body):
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
    keyword: Prose


class DraftGrants(Page, DraftAccess):
    pass


class Join(Empty):
    invite: Invite
    name: NotRequired[Text]


class Invitation(Empty):
    invite_hash: Digest
    description_hash: NotRequired[Digest]
    seal_id: NotRequired[Identifier]
    object_id: NotRequired[Identifier]
    space_id: NotRequired[Identifier]
    outside: NotRequired[Flag]
    ticket: NotRequired[Flag]

    @model_validator(mode='after')
    def destination(self):
        if 'outside' in self and 'space_id' in self:
            raise ValueError('choose one arrival')
        if 'ticket' in self and ('object_id' not in self or 'outside' in self):
            raise ValueError('a ticket requires an object and a destination')
        return self


class Introduction(Empty):
    invite_hash: Digest
    description_hash: Digest


class Meet(Empty):
    invite: Invite
    invite_id: Identifier
    issuer: Identifier
    description_hash: Digest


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


HISTORY_FILTERS = ('event_id', 'payments', 'counterparty_id')


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(HISTORY_FILTERS))
class History(AccountPage, total=False):
    event_id: Identifier
    payments: Flag
    counterparty_id: Identifier

    @model_validator(mode='after')
    def one_filter(self):
        if len(self.keys() & HISTORY_FILTERS) > 1:
            raise ValueError('choose one history filter')
        return self


class StanceQuery(MemberId, ReadOptions):
    pass


class Contribution(MemberId):
    amount_g: Annotated[int, Field(ge=2, le=MAX_G, description='Whole G up to the local daily UBI')]


class ClearAccusations(Empty):
    revision_id: Identifier
    amount_g: Annotated[Positive, Field(description='Exact cost_g from your accusations at this revision')]


class Payment(Empty):
    amount_g: Annotated[Version, Field(description='Positive amount in whole G, never fractional')]


class Funding(Empty, total=False):
    seal_id: Identifier


class CreateFund(Funding, Payment):
    object_id: NotRequired[Annotated[Identifier, Field(description='Make this held object the public seal instead of minting one.')]]


class Display(SpaceAnchor):
    reference: Annotated[str, Field(description='One canonical prose frame naming a mark or public original; never custody.')]


class ObjectId(Empty):
    object_id: Identifier


class ByMark(Empty):
    mark: Annotated[str, Field(pattern=r'^z(:[0-7][0-9a-f]{15}){3}$')]


class Timeline(Page):
    oldest: NotRequired[Annotated[Flag, Field(description='Start with the earliest visible change. Continue with next_before in the same order.')]]


class ByObjectPage(ObjectId, Timeline):
    pass


class ByMarkPage(ByMark, Timeline):
    pass


class ByMemberPage(MemberId, Timeline):
    pass


class BySpacePage(SpaceAnchor, Timeline):
    pass


class SameOriginal(Timeline):
    event_id: Annotated[Identifier, Field(description='A visible description edition. Find descriptions using that same original, not equal words.')]


SubjectPage = ByObjectPage | ByMarkPage | ByMemberPage | BySpacePage


class ObjectAtSpace(ObjectId):
    space_id: NotRequired[Identifier]


class Fix(ObjectAtSpace, Funding):
    place: NotRequired[Annotated[Flag, Field(description='Place from your hands and fix in a single transaction.')]]


class Unfix(ObjectAtSpace):
    take: NotRequired[Annotated[Flag, Field(description='Take the released object with its key in a single transaction.')]]


class OfferKey(ObjectId):
    key_id: Identifier
    peer_id: Identifier
    recipient_id: Identifier


class KeyOffer(Empty):
    release_id: Identifier


class Deliver(ObjectAtSpace):
    recipient_id: Identifier
    release_id: NotRequired[Identifier]


class BearerPage(Page, total=False):
    object_id: Identifier


class TakeLetter(ObjectId):
    message_id: Identifier


class Interior(ObjectId, Funding):
    title: NotRequired[Text]


class Enter(Empty):
    space_id: Identifier
    object_id: NotRequired[Identifier]


class PersonalEntry(MemberId):
    space_id: Identifier


class GrantObject(ObjectId, SpaceAnchor):
    pass


class AcquireOnly(GrantObject):
    acquire_only: Flag


class SharedGrant(SpaceAnchor):
    shared: Flag


class ObjectEntry(GrantObject):
    acquire: NotRequired[Flag]


class Give(ObjectId, MemberId):
    pass


class FundPage(AccountPage, total=False):
    seal_id: Identifier


class FundHistory(AccountPage):
    seal_id: Identifier
    event_id: NotRequired[Identifier]


class Objects(AccountPage, total=False):
    keyword: Prose
    hall: Flag
    space_id: Identifier

    @model_validator(mode='after')
    def location(self):
        if 'hall' in self and 'space_id' in self:
            raise ValueError('choose one location')
        return self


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
