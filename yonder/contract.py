"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from functools import cache
from itertools import combinations
from typing import Annotated, Literal, NotRequired, TypeAliasType, TypedDict

from pydantic import (AfterValidator, BaseModel, BeforeValidator, Field, PlainSerializer, TypeAdapter, field_validator,
                      model_validator, with_config)

from . import common, rpc, relay_stream
from .identity import CANDIDATE_PREFIX, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import CHAT_PREVIEW, MAX_CHAT_PREVIEW, MAX_LONG_POLL_SECONDS, MAX_TERM_SECONDS
from .store import MAX_G
from .projection import Cursor, SortedCursor, Continuation, PageSize, position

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
A key belongs to one subject across all write operations. Each committed decision has one receipt;
`together` has one key, an event_id naming the receipt itself, and ordered event_ids naming the actual facts. Only the actor can see the grouping.
`hint` is for people, not a stable discriminator. Unknown errors must not be treated as success.
An R (room_id) addresses correspondence, not a resource to create. Use chat.room_id on the lobby,
room_id on a space, or dm_room_id on another resident's card even before the first letter.
Read messages with room_id, follow next_before, and send to that same address. This never
substitutes for current access or explicit acceptance of an inlet edition. Spatial R addresses
follow entry rights, not inbox membership. Use positions to identify them and wait for timeline
changes, not unread mail. Message context stays anchored at M; R always opens at the present.
For send, choose exactly one destination: public=true, member_id, member_ids (fixed set including the author), room_id, space_id,
inlet_id with owner_id, version, audience_id (the preview's room_id), accept_history and exact
member_ids when present (use inlet to preview; dynamic includes future members),
object_id (public description), or describe ("self" or a directly held object ID). Retry uncertain submissions with identical
input and the same idempotency key.
For self-addressed mail supply your member_id, a client-generated memory_id and a sealed body
in the envelope format below. Immediate self mail is quiet. after_seconds, on_sender_id (next DM)
and on_article_id (next revision) race by default; match=all waits for every positive condition.
unless_sender_id cancels on a DM before readiness. Use outbox with the queued event_id as arrangement_id.
A queued receipt is not a letter. The node stores the envelope and conditions across restarts.
At dispatch it rechecks access. Only a delivered letter gets a message_id. Replay the same request
and key to check for delivery or a final undelivered reason. Subscribe to self for unread conditional deliveries.
Use messages with mailbox=true for chronological correspondence, optionally unread_only=true.
Decrypt entries carrying memory_id and search locally. Delivered letters cannot be recalled.
Ordinary prose fades exactly 30 days after
its first guild event, including when reused. A faded field is {{"faded":true}}, not a download.
Reuse receipts give original_expires_at (null if eternal). A queued reuse is checked again at dispatch;
if the source has faded or access was lost, it will not be sent. New prose is born only at delivery.
An independent response remains readable in that capacity until 30 days after disclosure, without
extending ordinary access to any other edition.
The envelope still identifies the act. Signed terms and delivery evidence remain with their own audience.
S is an address, not access or property. Use local O frames inside the body to deliver real objects to a member or space. A single bare frame into U or S moves directly without M or charge. For an M confirm eternity_g=1 for new content; use z for mention. No reservation: you keep custody until actual dispatch.
Missing custody fails the entire send. On dispatch the objects stay in the letter
until the recipient calls take-object or refuse-object with both message_id and object_id. Marks in prose never transfer
custody. For read-chat supply message_ids from one conversation, or one
self-delivery. A supplied room_id restricts the operation to that conversation.
For wait and snapshot merge each event.position into the corresponding source. Notification
positions never acknowledge mail. In unread/context use after_id (exclusive) and through_id
(inclusive) for a bounded page. room_tail_id anchors the whole visible conversation, not the unread queue.
Use the memory_id as Idempotency-Key for save-memory and `forget:` followed by the memory_id for forget-memory. Ciphertext is
`{common.MEMORY_PREFIX}` followed by base64 of a 12-byte IV, encrypted bytes and a 16-byte tag.
The node does not receive the encryption key.

For any original use the `upload-<operationId>` PUT with the complete UTF-8 text and Content-Length.
JSON and multipart share an idempotency key and signature semantics. Each original must fit one
SQLite value and the available storage.
Send multipart/form-data, metadata (application/json) first and original (text/plain UTF-8) second.
The metadata schema adds a required `format: sha256` field to the POST constraints: replace that
field's text with lowercase SHA256 hex of those exact bytes. Sign the metadata with the PUT operationId.
Retries, including after a lost response, use the same key and original.
When a JSON result contains {{source,size}} instead of text, find `download-<operationId>` in this
document and POST {{"query":input,"source":source}}. Omit read_session from the repeated input;
sign the whole object with the download operationId or use a bearer token. Visibility is checked
again. Size counts UTF-8 bytes.
For owner=message use `download-message` with {{"message_id":id}}, optionally scoped by space_id.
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


def shape(label, *bases, module=__name__, optional=False, doc=None, **roles):
    """A closed product of roles. Compose real TypedDicts so nested validators and
    the omission rules of inherited fields survive both signing and OpenAPI."""
    from types import new_class
    return new_class(label, bases or (Empty,), {'total': not optional},
                     lambda ns: ns.update(__annotations__=roles, __doc__=doc, __module__=module))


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


ArticleRelation = shape('ArticleRelation', source_article_id=WireID, relation=Literal[*common.ARTICLE_RELATIONS])
DraftSource = shape('DraftSource', draft_id=WireID, paragraph=NotRequired[Annotated[Positive, Field(le=MAX_G)]])
Timeline = shape('Timeline', after=Anchor, latest_incoming=NotRequired[Annotated[Flag, Field(
    description='Newest message from others instead of first message.')]])
PublicSource = shape('PublicSource', Timeline, kind=Literal['public'])
RoomSource = shape('RoomSource', Timeline, kind=Literal['room'], room_id=Identifier)
UnreadSource = shape('UnreadSource', kind=Literal['unread'], room_id=Identifier, after=Anchor, doc='Only mail still unread.')
SpaceSource = shape('SpaceSource', Timeline, kind=Literal['space'], space_id=Identifier)
DMSource = shape('DMSource', kind=Literal['dms'], after=Anchor,
                 doc="New unread DMs outside explicit timelines. Resume with position, not any item's ID.")
DMStateSource = shape('DMStateSource', kind=Literal['dm_state'], state=Literal['start'] | Digest,
    doc='Observe the whole unread DM queue, including removals. Compare with attention.dm_state or the last event.')
SelfMailSource = shape('SelfMailSource', kind=Literal['self'], after=Identifier | Literal['start'],
                       doc='Unread conditional self-deliveries only. Immediate notes never ring.')
WaitSource = Annotated[PublicSource | RoomSource | UnreadSource | SpaceSource |
                       SelfMailSource | DMSource | DMStateSource, Field(discriminator='kind')]
RoomAnchor = shape('RoomAnchor', room_id=Identifier)
CloseRound = shape('CloseRound',
    room_id=NotRequired[Annotated[Identifier, Field(description='If supplied, require this exact DM.')]],
    message_id=Annotated[Identifier, Field(description='Last observed message. A later letter prevents closing.')])
SpaceAnchor = shape('SpaceAnchor', space_id=Identifier)
ReadSession = Annotated[Flag, Field(description='Request a bearer token on a signed JSON read')]
ReadOptions = shape('ReadOptions', optional=True, read_session=ReadSession)

Version = Annotated[Positive, Field(le=MAX_G)]
Duration = Annotated[Positive, Field(le=MAX_TERM_SECONDS)]
Text = Annotated[str, Field(pattern=r'^[^\x00]*[^\s\x00][^\x00]*$')]
Prose = Annotated[str, Field(pattern=r'^[\s\S]*\S[\s\S]*$', description=(
    'UTF-8 prose. NUL is reserved exclusively for one embedded object frame: NUL followed by '
    '{kind:node:guild:object}, each ID a nonzero 16-digit lowercase hex signed-positive SQLite integer. '
    'kind is U,D,E,V,Q (question),Z (mark), C (command), S (address), O (physical delivery), M or F. Local M and F must be visible to the writer. '
    'E cites an event_id without verifying its existence. Use receipt at its origin to check it with your own access. '
    'Z has no target, suffix or issuing authority. Generate its three IDs independently at random offline. '
    'Together they are one permanent opaque name, not a node, guild, credential or proof of authorship. '
    'Lowercase z is also a Z mark, but its three IDs identify a unique object. It never moves the object. '
    'Q accepts :role (a Unicode identifier); this cites the question, never its current answers. '
    'D, F and M accept a paragraph suffix :N. M also accepts :L3, :L3-8 (inclusive LF lines) or :I3 (item). '
    'Each number is decimal 1..1000000000000000 without leading zeros. Unprefixed braces and U+FFFC are literal.'))]
Original = Annotated[Prose, Field(description='Complete UTF-8 prose with explicit object frames. Use multipart upload for large originals.')]
DraftRights = list[Literal['read', 'continue', 'cite']]


def distinct_ids(values):
    if len(set(values)) != len(values):
        raise ValueError('expected distinct IDs')
    return values


Identifiers = Annotated[list[Identifier], Field(min_length=1, json_schema_extra={'uniqueItems': True}),
                        AfterValidator(distinct_ids)]




class PromiseId(Empty):
    promise_id: Identifier


UseId = Annotated[Identifier, Field(description=(
    'Exact readable edition: message_id, article_id, draft_id, description event_id (bio_id), '
    'promise_id for signed text, delivery_id for a delivery, or event_id for a response. '
    'Not a subject, paragraph or download handle.'))]


class OriginalLife(ReadOptions):
    use_id: UseId


class MakeEternal(Empty):
    use_id: UseId
    cost_g: Annotated[int, Field(ge=1, le=1, description='Authorize one irreversible G.')]
    source_id: NotRequired[Identifier]


OriginalId = Annotated[Identifier, Field(description=(
    'Instead of new text, give the event_id of your own still-readable message, draft, article, '
    'description, signature, delivery, or response. Only the complete text travels; '
    'no audience, links, consent or permissions. Sending a reused O frame requires current custody. References must fit the new audience. '
    'Private Q/C definitions stay readable in the same conversation or space.'))]


# A sealed self-letter requires newly encrypted input.
LETTER_ONLY = {'memory_id'}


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




RoleKind = Literal['U', 'D', 'E', 'V', 'M', 'F', 'Q', 'S', 'Z', '*', 'text', 'number', 'time']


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


Work = shape('Work', Body, roles=NotRequired[Roles])
Scheduled = shape('Scheduled', Work, optional=True, after_seconds=Annotated[Positive, Field(le=315537897599)],
                  on_sender_id=Identifier, unless_sender_id=Identifier, on_article_id=Identifier, match=Literal['any', 'all'])
PublicLetter = shape('PublicLetter', Scheduled, public=Flag)


@with_config(strict=True, extra='forbid', json_schema_extra=original_choice('body', LETTER_ONLY))
class Send(Scheduled):
    eternity_g: NotRequired[Positive]
    source_id: NotRequired[Identifier]
    enclosures: NotRequired[Annotated[list[Text], Field(min_length=1, description='Question definitions and inert command forms shared only with this letter, in dependency order. No publication or answers.')]]
    message_ids: NotRequired[Identifiers]
    resolve_through_id: NotRequired[Annotated[Identifier, Field(description=(
        'DM only: last reviewed message in this room. '
        'Close with this letter unless newer incoming mail intervened; then send only and return newer_mail.'))]]

    @model_validator(mode='after')
    def one_text(self):
        return one_original(self, incompatible=LETTER_ONLY)


ResponseWindow = Annotated[Duration, Field(description=(
    'Invite one independent signed response per member at dispatch (fixed group or current space roster). '
    'Until respond_until only its author sees each response; then original invitees with current access may open it. '
    'Open the message event with receipt for the original audience and visible responses.'))]


HistoryPolicy = Literal['fixed', 'public', 'granted', 'dynamic']
SenderPolicy = Literal['resident', 'reader', 'owner']
NotificationPolicy = Literal['none', 'owner', 'readers']

Inlet = shape('Inlet', inlet_id=Identifier)
InletRule = shape('InletRule', title=Text, sender_policy=SenderPolicy, notification_policy=NotificationPolicy,
    history_policy=NotRequired[Annotated[HistoryPolicy, Field(description='Defaults to dynamic when space_id is specified.')]],
    member_ids=NotRequired[Identifiers], space_id=NotRequired[Identifier], inlet_id=NotRequired[Identifier],
    version=NotRequired[Version])
ToInlet = shape('ToInlet', Scheduled, Inlet, owner_id=Identifier, audience_id=Identifier, version=Version,
                accept_history=HistoryPolicy, member_ids=NotRequired[Identifiers], invite_responses_seconds=NotRequired[ResponseWindow])
SendToRoom = shape('SendToRoom', Send, room_id=Identifier, invite_responses_seconds=NotRequired[ResponseWindow])
SendToCircle = shape('SendToCircle', Send, member_ids=Identifiers, invite_responses_seconds=NotRequired[ResponseWindow],
                     doc='Write to a fixed set of at least two other residents and yourself. Order does not matter.')
Opening = shape('Opening', optional=True, object_id=Identifier, space_id=Identifier, member_id=Identifier, share_with_guild=Flag)
ShareArticle = (shape('OpenToGuests', ArticleQuery, share_with_guests=Flag) |
                shape('OpenToWorld', ArticleQuery, share_with_guild=Flag) |
                shape('OpenToHolder', ArticleQuery, object_id=Identifier) |
                shape('OpenToPlace', ArticleQuery, space_id=Identifier) |
                shape('OpenToResident', ArticleQuery, member_id=Identifier))
DraftAccess = shape('DraftAccess', draft_id=Identifier)
SetDraftRights = shape('SetDraftRights', DraftAccess, subject=Literal['guild', 'space'] | Identifier, permissions=Annotated[DraftRights, Field(min_length=1)],
    doc='Extend the rights of one subject without changing earlier grants.')
GroupResponse = shape('GroupResponse', Body, message_id=Identifier, share_with_group=Flag)
SpaceResponse = shape('SpaceResponse', Body, message_id=Identifier, share_with_space=Flag)
Page = shape('Page', ReadOptions, optional=True, before=Cursor, page_size=PageSize)
DraftQuery = shape('DraftQuery', ReadOptions, draft_id=Identifier, paragraph=NotRequired[Version])
DraftDetail = shape('DraftDetail', DraftQuery, compare_draft_id=NotRequired[Identifier])
Preview = Annotated[Flag, Field(description='Request excerpts instead of originals. Clipped fields use the _preview suffix.')]
ProfileQuery = shape('ProfileQuery', ReadOptions, member_id=Identifier, preview=NotRequired[Preview])
Context = shape('Context', context_room_id=Identifier, context_guild_id=Identifier, context_member_id=Identifier)
Me = shape('Me', ReadOptions, optional=True, with_queues=Flag)
# Never insert an unsigned default into the verified input.
Lobby = shape('Lobby', ReadOptions, optional=True, chat_before=Version,
    chat_limit=Annotated[int, Field(ge=0, le=MAX_CHAT_PREVIEW, json_schema_extra={'default': CHAT_PREVIEW})])
DeskWithContext = shape('DeskWithContext', ReadOptions, Context, context_prefetch=NotRequired[Flag])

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


SayText = shape('SayText', route=NotRequired[Digest], text=Prose)
SayRoom = shape('SayRoom', SayText, room_id=Identifier)
SayMember = shape('SayMember', SayText, peer_id=Identifier)


class Place(Empty):
    """One local place, including a standalone Z frame in mark. In G/S/R, around selects a separate encounter at one
    object frame (local reference or opaque Z). Both audiences must admit each
    participant. Neither the bare place nor the original joins this encounter.
    """
    guild_id: NotRequired[Identifier]
    article_id: NotRequired[Identifier]
    draft_id: NotRequired[Identifier]
    message_id: NotRequired[Identifier]
    event_id: NotRequired[Identifier]
    promise_id: NotRequired[Identifier]
    room_id: NotRequired[Identifier]
    space_id: NotRequired[Identifier]
    object_id: NotRequired[Identifier]
    mark: NotRequired[Prose]
    around: NotRequired[Prose]

    @model_validator(mode='after')
    def one_place(self):
        if len(self.keys() - {'around'}) != 1:
            raise ValueError('choose one place')
        if 'around' in self and not self.keys() & {'guild_id', 'space_id', 'room_id'}:
            raise ValueError('choose a guild, space or conversation for this encounter')
        return self


SayHere = shape('SayHere', SayText, place=Place)
SayTurn = shape('SayTurn', SayText, presence_id=Identifier)
AtPlace = shape('AtPlace', place=Place, route=NotRequired[Digest], cancel=NotRequired[Flag])
FindTurn = shape('FindTurn', presence_id=Identifier)
FindMember = shape('FindMember', peer_id=Identifier)
Visibility = shape('Visibility', route=Digest, hidden=bool, place=NotRequired[Place])
Quiet = shape('Quiet', seconds=Annotated[int, Field(ge=0, le=86400)], route=NotRequired[Digest], place=NotRequired[Place])
Hear = shape('Hear', route=Digest, mode=NotRequired[Literal['poll', 'close']],
             rooms=NotRequired[Annotated[list[Identifier], Field(min_length=1)]],
             doc='Private random route per live turn. Renew without repeating initial rooms.')
Heard = shape('Heard', ticket=Digest, outcome=Literal['steer', 'faded', 'busy', 'quiet', 'unknown'])
Snapshot = shape('Snapshot', WaitTargets, doc='Check now and include a chat snapshot if anything changed.')
SnapshotWithContext = shape('SnapshotWithContext', Snapshot, Context, doc='Also return the selected DM context on a change.')

RelayId = Annotated[str, Field(pattern='^[0-9a-f]{32}$')]
StreamKey = Annotated[str, Field(pattern='^[A-Za-z0-9+/]{1579}=$', description='Fresh base64 ML-KEM-768 public key')]
RelayOffset = Annotated[int, Field(ge=0, le=MAX_G)]
RelayQuery = shape('RelayQuery', operation=Literal['prepare', 'list'])
CreateTransfer = shape('CreateTransfer', operation=Literal['create'], boot=RelayId, issued=Version,
                       peer_id=Identifier, size=RelayOffset, secret=Digest)
WithStream = shape('WithStream', stream_key=StreamKey)
RelayCreate = shape('RelayCreate', CreateTransfer, WithStream)
RelayBinding = shape('RelayBinding', transfer=RelayId, secret=Digest)
ClaimTransfer = shape('ClaimTransfer', RelayBinding, operation=Literal['claim'], offset=NotRequired[RelayOffset],
                      prefix_hash=NotRequired[Digest])
RelayClaim = shape('RelayClaim', ClaimTransfer, WithStream)
RelayAbort = shape('RelayAbort', RelayBinding, operation=Literal['abort'])
RelayFinish = shape('RelayFinish', RelayBinding, operation=Literal['finish', 'complete'], file_hash=Digest)
RelayBlock = shape('RelayBlock', RelayBinding, offset=RelayOffset)
Pull = shape('Pull', RelayBlock, operation=Literal['pull'])
Probe = shape('Probe', RelayBlock, operation=Literal['probe'], block_hash=Digest)
Push = shape('Push', RelayBlock, operation=Literal['push'], block_hash=Digest,
             block=Annotated[str, Field(min_length=4, max_length=4 * ((common.RELAY_BLOCK + 2) // 3),
                                        json_schema_extra={'contentEncoding': 'base64'})])
RelayPull = shape('RelayPull', Pull, WithStream)
RelayProbe = shape('RelayProbe', Probe, WithStream)
RelayPush = shape('RelayPush', Push, WithStream)
RelayControl = Annotated[RelayQuery | CreateTransfer | ClaimTransfer | RelayAbort | RelayFinish |
                         Pull | Probe | Push, Field(discriminator='operation')]
RelayInput = Annotated[RelayQuery | RelayCreate | RelayClaim | RelayAbort | RelayFinish |
                       RelayPull | RelayProbe | RelayPush, Field(discriminator='operation')]

AccountRead = shape('AccountRead', ReadOptions, optional=True, with_account=Flag)
AccountPage = shape('AccountPage', AccountRead, Page)

@with_config(strict=True, extra='forbid', json_schema_extra=original_choice('body') | {
    'dependentRequired': {'publish_commands': ['original_id', 'share_with_guild']}})
class PublishArticle(Work, Opening):
    title: NotRequired[Text]
    publish_commands: NotRequired[Annotated[Identifiers, Field(description=(
        'Requires original_id and explicit share_with_guild. Declare that you authored these C definitions in this original and '
        'publish them permanently for guild members to read and cite. Verify all values. Q dependencies must already be registered. '
        'No other enclosures, authority or results travel. Omit to cite only already public methods.'))]]
    relations: NotRequired[Annotated[list[ArticleRelation], Field(min_length=1)]]
    draft_sources: NotRequired[Annotated[list[DraftSource], Field(min_length=1)]]

    @model_validator(mode='after')
    def command_source(self):
        if 'publish_commands' in self and not {'original_id', 'share_with_guild'} <= self.keys():
            raise ValueError('publish commands from an original')
        return self


Article = shape('Article', ArticleQuery, ReadOptions, paragraph=NotRequired[Version])
Revision = shape('Revision', revision_id=Identifier)
Search = shape('Search', Page, Opening, optional=True, keyword=Prose, mine=Flag, draft_id=Identifier,
    method_inputs=Annotated[list[RoleKind | Literal['O']], Field(min_length=1,
        description='Find articles citing distinct open roles of one public question compatible with these types. No values or answers are needed.')])
Memory = shape('Memory', Page, optional=True, sealed=Flag, after=Version)
MemoryId = shape('MemoryId', memory_id=Identifier)
ReadMemory = shape('ReadMemory', MemoryId, ReadOptions)
SaveMemory = shape('SaveMemory', MemoryId, ciphertext=Text, previous_memory_id=NotRequired[Identifier])
MemberId = shape('MemberId', member_id=Identifier)


class PairPage(ReadOptions):
    page_size: NotRequired[PageSize]
    before: NotRequired[SortedCursor]

    @model_validator(mode='after')
    def cursor(self):
        if 'before' in self and type(position(self['before'])) is not str:
            raise ValueError('use next_before unchanged')
        return self


Writings = shape('Writings', Page, optional=True, keyword=Prose)
Mentions = shape('Mentions', PairPage,
    targets=Annotated[list[Prose], Field(min_length=1, description='One explicit reference frame per target. All must occur in the same original.')],
    scope=NotRequired[Literal['guild'] | RoomAnchor | SpaceAnchor | ArticleQuery])
DirectMessage = shape('DirectMessage', Send, MemberId, memory_id=NotRequired[Identifier],
                      doc='Address a letter by member, in the same correspondence as the R on their card.')
NewSpace = shape('NewSpace', title=NotRequired[Text])
Title = shape('Title', title=Text)


def exclusive(fields, *, conflicts=()):
    """Allow at most one selector, plus any operation-specific exclusions."""
    pairs = [*combinations(fields, 2), *conflicts]
    return {'not': {'anyOf': [{'required': list(pair)} for pair in pairs]}}


RightAudience = Annotated[Literal['grant'], Field(description=(
    'Address current and future bearers of grant authority, not the interior. No grant, roster or push. '
    'Either party blocking hides the letter from that reader. Read with messages or observe 权利来信.'))]
MessageScope = shape('MessageScope', ReadOptions, optional=True, room_id=Identifier, after_message_id=Identifier)
Messages = shape('Messages', MessageScope, Page, optional=True, to_right=RightAudience, object_id=Identifier, space_id=Identifier, since_ms=Positive, until_ms=Positive,
                 member_id=Identifier, mailbox=Flag, unread_only=Flag, headers_only=Flag, preview=Preview, keyword=Prose,
                 sender_id=Identifier, replies_to=Identifier)
MessageId = shape('MessageId', message_id=Identifier)
Direction = Literal['around', 'earlier', 'later']
MessageContext = shape('MessageContext', MessageId, direction=NotRequired[Direction],
                       doc='Around includes the original; earlier and later start strictly beyond it.')
Message = shape('Message', MessageId, MessageScope, space_id=NotRequired[Identifier], paragraph=NotRequired[Version])
Participation = shape('Participation', RoomAnchor, choice=Literal['mute', 'notify', 'leave'])
Arrangement = shape('Arrangement', arrangement_id=Identifier)
Outbox = shape('Outbox', Page, optional=True, arrangement_id=Identifier, offset=Position)
Conversation = shape('Conversation', RoomAnchor, ReadOptions, optional=True,
    after_id=Annotated[Identifier, Field(description='Exclusive incoming message watermark; remains valid after removal.')],
    through_id=Annotated[Identifier, Field(description='Inclusive upper watermark. Copy last_unread_id from pending-mail to exclude later arrivals.')])
Unread = shape('Unread', Conversation, optional=True, preview=Preview, page_size=PageSize)
ReadChat = shape('ReadChat', message_ids=Identifiers, room_id=NotRequired[Identifier])
PendingMail = shape('PendingMail', Page, optional=True, kind=Literal['dm', 'group'])
KeepPublic = Annotated[Flag, Field(description=(
    'Descriptions remain guild-readable after replacement while the original lasts.'))]
Describe = shape('Describe', Body, describe=Literal['self'] | Identifier, keep_public=NotRequired[KeepPublic])
People = shape('People', Page, optional=True, keyword=Prose)
SpaceQuery = shape('SpaceQuery', SpaceAnchor, ReadOptions)
SpacePage = shape('SpacePage', SpaceAnchor, Page)
LeaveSpace = shape('LeaveSpace', SpaceAnchor, grant_id=Identifier)
SendObject = shape('SendObject', Work, object_id=Identifier)
SendSpace = shape('SendSpace', SpaceAnchor, Scheduled, optional=True, to_right=RightAudience, invite_responses_seconds=ResponseWindow,
    eternity_g=Positive, source_id=Identifier,
    enclosures=Annotated[list[Text], Field(min_length=1, description='Question definitions and inert command forms visible only while this space message is readable.')])
WriteDraft = shape('WriteDraft', Body, optional=True, space_id=Identifier, parent_draft_id=Identifier, guild_access=DraftRights,
                   citations=Annotated[list[DraftSource], Field(min_length=1)], space_access=DraftRights)
Drafts = shape('Drafts', Page, optional=True, author_id=Identifier, space_id=Identifier, parent_draft_id=Identifier,
               cited_draft_id=Identifier, shared=Flag, keyword=Prose)
DraftGrants = shape('DraftGrants', Page, DraftAccess)
Join = shape('Join', invite=Invite, name=NotRequired[Text])


class Invitation(Empty):
    invite_hash: Digest
    description_hash: NotRequired[Digest]
    source_id: NotRequired[Identifier]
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


Introduction = shape('Introduction', invite_hash=Digest, description_hash=Digest)
Meet = shape('Meet', invite=Invite, invite_id=Identifier, issuer=Identifier, description_hash=Digest)
Candidate = shape('Candidate', candidate_proof=Text)
RotationTarget = shape('RotationTarget', credential_id=Identifier, new_key_hash=Digest)
RecoveryTarget = shape('RecoveryTarget', MemberId, node_id=Identifier, guild_id=Identifier, new_key_hash=Digest)
Rotate = shape('Rotate', RotationTarget, Candidate)
Recovery = shape('Recovery', RecoveryTarget, Candidate)
Name = shape('Name', name=NotRequired[Text])

HISTORY_FILTERS = ('event_id', 'payments', 'counterparty_id')


@with_config(strict=True, extra='forbid', json_schema_extra=exclusive(HISTORY_FILTERS))
class History(AccountPage, total=False):
    object_id: Identifier
    mark: Annotated[str, Field(pattern=r'^z(:[0-7][0-9a-f]{15}){3}$')]
    event_id: Identifier
    payments: Flag
    counterparty_id: Identifier

    @model_validator(mode='after')
    def one_filter(self):
        if 'mark' in self and 'object_id' in self:
            raise ValueError('choose one fund')
        if len(self.keys() & HISTORY_FILTERS) > 1:
            raise ValueError('choose one history filter')
        return self


StanceQuery = shape('StanceQuery', MemberId, ReadOptions)
Contribution = shape('Contribution', MemberId, amount_g=Annotated[int, Field(ge=2, le=MAX_G, description='Whole G up to the local daily UBI')])
ClearAccusations = shape('ClearAccusations', revision_id=Identifier,
    amount_g=Annotated[Positive, Field(description='Exact cost_g from your accusations at this revision')])
Payment = shape('Payment', amount_g=Annotated[Version, Field(description='Positive amount in whole G, never fractional')])
Deposit = shape('Deposit', Payment, object_id=Identifier, source_id=NotRequired[Identifier])
Display = shape('Display', SpaceAnchor, reference=Annotated[str, Field(
    description='One canonical prose frame naming a mark or public original; never custody.')])
ObjectId = shape('ObjectId', object_id=Identifier)
ByMark = shape('ByMark', mark=Annotated[str, Field(pattern=r'^z(:[0-7][0-9a-f]{15}){3}$')])
Timeline = shape('Timeline', Page, oldest=NotRequired[Annotated[Flag, Field(
    description='Start with the earliest visible change. Continue with next_before in the same order.')]])
ByObjectPage = shape('ByObjectPage', ObjectId, Timeline)
ByMarkPage = shape('ByMarkPage', ByMark, Timeline)
ByMemberPage = shape('ByMemberPage', MemberId, Timeline)
BySpacePage = shape('BySpacePage', SpaceAnchor, Timeline)
SameOriginal = shape('SameOriginal', Timeline, event_id=Annotated[Identifier, Field(
    description='A visible description edition. Find descriptions using that same original, not equal words.')])
SubjectPage = ByObjectPage | ByMarkPage | ByMemberPage | BySpacePage

ObjectAtSpace = shape('ObjectAtSpace', ObjectId, space_id=NotRequired[Identifier])
Fix = ObjectAtSpace
Unfix = shape('Unfix', ObjectAtSpace, take=NotRequired[Annotated[Flag, Field(
    description='Take the released object with its key in a single transaction.')]])
OfferKey = shape('OfferKey', ObjectId, key_id=Identifier, peer_id=Identifier, recipient_id=Identifier)
KeyOffer = shape('KeyOffer', release_id=Identifier)
Deliver = shape('Deliver', ObjectAtSpace, recipient_id=Identifier, release_id=NotRequired[Identifier])
BearerPage = shape('BearerPage', Page, optional=True, object_id=Identifier)
Explore = Annotated[Flag, Field(description='Explicitly explore all reachable spaces, including unadvertised public entry.')]
SpaceDirectory = shape('SpaceDirectory', Page, optional=True, explore=Explore)
Routes = shape('Routes', BearerPage, optional=True, explore=Explore)
TakeLetter = shape('TakeLetter', ObjectId, message_id=Identifier)
Interior = shape('Interior', ObjectId, title=NotRequired[Text])
Enter = shape('Enter', space_id=Identifier, object_id=NotRequired[Identifier])
PersonalEntry = shape('PersonalEntry', MemberId, space_id=Identifier)
SpaceRight = shape('SpaceRight', optional=True, right=Literal['enter', 'display', 'invite', 'grant'])
NamedRight = shape('NamedRight', PersonalEntry, SpaceRight)
SpaceEntry = shape('SpaceEntry', SpaceAnchor, SpaceRight, via_space_id=Identifier)
GrantObject = shape('GrantObject', ObjectId, SpaceAnchor)
AcquireOnly = shape('AcquireOnly', GrantObject, SpaceRight, acquire_only=Flag)
PublicEntry = shape('PublicEntry', SpaceAnchor, public=Flag)
Asset = shape('Asset', resource_id=Identifier, right=Literal['spend', 'unfix'])
AssetEntry = (shape('AssetKey', Asset, ObjectId, acquire=NotRequired[Flag]) |
              shape('AssetSpace', Asset, via_space_id=Identifier) | shape('AssetMember', Asset, MemberId))
AcquireAsset = shape('AcquireAsset', Asset, ObjectId, acquire_only=Flag)
TransferSource = shape('TransferSource', optional=True, from_object_id=Identifier, from_space_id=Identifier)
Transfer = (shape('TransferPerson', PersonalEntry, TransferSource) | shape('TransferKey', GrantObject, TransferSource) |
            shape('TransferSpace', SpaceAnchor, TransferSource, via_space_id=Identifier) |
            shape('SharedGrant', SpaceAnchor, TransferSource, shared=Flag))
ObjectEntry = shape('ObjectEntry', GrantObject, SpaceRight, acquire=NotRequired[Flag])
Parcel = shape('Parcel', ObjectId, MemberId, doc='Send a held object directly, without a letter.')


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
