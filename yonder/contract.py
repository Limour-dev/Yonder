"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from functools import cache
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import AfterValidator, BaseModel, BeforeValidator, Field, TypeAdapter, model_validator, with_config

from . import codes, common, rpc, relay_stream
from .domains import BY_ACTION
from .identity import CANDIDATE_PREFIX, KEY_CHANGES, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import CHAT_PREVIEW, MAX_DURATION, PAGE_SIZE, WAIT_SECONDS
from .store import MAX_G

RPC_DESCRIPTION = '''Encrypted transport only. POST length-delimited application/octet-stream without
Origin, Content-Encoding, query parameters or a bearer token. The JSON service's `protocol` defaults
and member operation schemas describe the inner messages. Always sign, use an empty key for reads,
omit read_session and obtain a fresh challenge for each request.
HTTP 200 carries an encrypted reply; check its inner status. Other responses have an empty body.'''

DESCRIPTION = f'''Length-delimited POST, no query parameters. The JSON API supports CORS without
cookies from any HTTPS site or HTTP localhost/127.0.0.1. Include exactly one such Origin
when using an HTTPS proxy; a non-browser client can send the API origin. Encrypted RPC rejects Origin.
JSON is UTF-8 with unique keys, at most {common.MAX_BODY} bytes per frame. IDs are positive
16-digit lowercase hex strings. Start member pages with before=0, then reuse next_before verbatim.
Stop on null. Treat cursors as opaque. The `protocol` response defaults publish wire parameters
for offline clients. Use operationId, not the URL, component name, tag or summary, to identify an operation.
Read only the response fields you need: visibility, requested options and continuations affect presence.

Fetch a single-use challenge (valid {rpc.CHALLENGE_TTL}s) and send
`Authorization: {PROOF_SCHEME} <challenge> <base64 public key> <base64 signature>`.
Sign the compact UTF-8 JSON array `["{SIGNATURE_DOMAIN}",challenge,operationId,key,input]`
with ML-DSA-65. Sort object keys, do not escape non-ASCII. Use an empty key for reads;
retry writes with the same Idempotency-Key and input but a fresh proof. For candidate_proof
sign `{CANDIDATE_PREFIX}<operationId>` with the new key over `[old public key SHA256 hex,input without candidate_proof]`.
Signed reads may include read_session=true; use the returned bearer token only for reads or logout.
`expires_in` is in seconds. On 401 `invalid_token`, discard it and sign a fresh read.
On 409 `state_changed` reload the source; on `idempotency_conflict` do not retry with changed data.
`hint` is for people, not a stable discriminator. Unknown errors must not be treated as success.
For save-memory and forget-memory use memory_id as Idempotency-Key. Ciphertext is
`{common.MEMORY_PREFIX}` followed by base64 of a 12-byte IV, encrypted bytes and a 16-byte tag.
The node does not receive the encryption key.

For large inputs send successive packet manifests over the compact UTF-8 JSON input, repeating invite
for join. Keep read_session on the outer signed frame only. A packet contains one complete operation
input, never another packet. Resume at packet_offset. Original text fields may instead carry a
manifest over UTF-8 bytes; resume at body_offset. Offsets start at zero. For reply_part concatenate
decoded bytes, repeating input with reply_cursor (fields, sha256, next byte offset), verify size and
SHA256, parse JSON and merge with inline. For original_refs repeat the indicated action/query with
body_offset until size. Each body_part is text; advance by its UTF-8 byte length.
'''


class Protocol(BaseModel):
    """Public wire parameters for this release. Defaults are the values returned by the node."""

    port: int = Field(common.PORT, description='Default loopback port, not the current listener')
    max_body: int = Field(common.MAX_BODY, description='Maximum encoded JSON request bytes per frame')
    max_reply: int = Field(common.MAX_REPLY, description='Maximum reply bytes per frame')
    chunk_bytes: int = Field(45 * 1024, description='Suggested chunk before base64; keep the whole frame within max_body')
    proof_scheme: str = PROOF_SCHEME
    signature_domain: str = SIGNATURE_DOMAIN
    candidate_prefix: str = CANDIDATE_PREFIX
    invite_alphabet: str = common.INVITE_ALPHABET
    memory_prefix: str = common.MEMORY_PREFIX
    sealed_prefix: str = common.SEALED_PREFIX
    sealed_family: str = common.SEALED_PREFIX.rsplit(':', 2)[0] + ':'
    original_fields: dict[str, str] = Field(
        {a: common.original_field(a) for a in sorted(common.ORIGINAL_WRITES)},
        description='Operation ID to resumable original field (UTF-8 text or upload manifest)')
    id_cursors: dict[str, str] = Field(common.ID_CURSORS, description='Operation ID to item field used for next_before')
    id_roles: list[str] = Field(sorted(common.ID_ROLES), description='Additional ID field names without an _id suffix')
    relay_key: str = Field(common.RELAY_KEY, description='Required Idempotency-Key for signed relay controls')
    relay_block: int = Field(common.RELAY_BLOCK, description='Raw transfer block bytes before base64')
    relay_domain: str = relay_stream.INFO.decode()
    stream_operations: tuple[str, ...] = relay_stream.OPERATIONS
    request_domain: str = Field(rpc.REQUEST.decode(), description='RPC request HPKE info prefix, UTF-8')
    response_domain: str = Field(rpc.RESPONSE.decode(), description='RPC response AAD prefix, UTF-8')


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
    offset: NotRequired[Annotated[int, Field(ge=0, lt=2**63, description='UTF-8 byte offset from next_offset')]]


class ArticleSummary(BaseModel):
    article_id: Identifier
    title: str
    published_at: str = Field(json_schema_extra={'format': 'date-time'})


class Catalogue(BaseModel):
    items: list[ArticleSummary]
    next_before: Identifier | None


class GuestArticle(ArticleSummary):
    body: str
    next_offset: int | None = None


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


class Manifest(Empty):
    """One contiguous part. bytes and sha256 describe the entire unencoded upload; offset counts bytes."""
    bytes: Positive
    sha256: Digest
    offset: Position
    part: Annotated[str, Field(json_schema_extra={'contentEncoding': 'base64'})]


class ReplyCursor(Empty):
    offset: Annotated[Positive, Field(description='Next byte after the decoded reply_part')]
    sha256: Digest
    fields: Annotated[list[str], Field(description='Repeat the field names from the first reply part')]


class Packet(Empty):
    packet: Manifest


class JoinPacket(Packet):
    invite: Invite


class ReadPacket(Packet):
    read_session: NotRequired[Flag]


class ArticleCitation(Empty):
    cite_id: Identifier
    cite_post_id: NotRequired[Identifier]
    paragraph: NotRequired[Positive]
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


class ReplyOptions(Empty, total=False):
    reply_cursor: ReplyCursor


class ReadOptions(ReplyOptions, total=False):
    read_session: ReadSession


Version = Annotated[Positive, Field(le=MAX_G)]
Duration = Annotated[Positive, Field(le=MAX_DURATION)]
Original = Annotated[str | Manifest, Field(description='Original UTF-8 text or a resumable byte range')]
BodyOffset = Annotated[Position, Field(le=MAX_G, description='Byte offset into the UTF-8 original, starting at zero')]
FirstPage = Annotated[int, Field(ge=0, le=0)]
IdCursor = Annotated[FirstPage | Identifier, Field(description='Start at 0; copy next_before unchanged until null')]
SpaceAccess = Literal['none', 'read', 'continue']


def distinct_ids(values):
    if len(set(values)) != len(values):
        raise ValueError('expected distinct IDs')
    return values


Identifiers = Annotated[list[Identifier], Field(min_length=1, json_schema_extra={'uniqueItems': True}),
                        AfterValidator(distinct_ids)]


class Send(ReplyOptions):
    body: Original
    attempt_id: NotRequired[Identifier]
    message_ids: NotRequired[Identifiers]


class SendToRoom(Send):
    room_id: Identifier
    reply_to_id: NotRequired[Identifier]


class SendToReply(Send):
    reply_to_id: Identifier


class ShareArticle(ReplyOptions):
    article_id: Identifier
    share_with_guests: Flag


class UnshareArticle(ReplyOptions):
    article_id: Identifier
    guild_only: Flag


class Extension(ReplyOptions):
    attempt_id: Identifier
    extension_seconds: Duration


class ProposeExtension(Extension):
    after_id: Identifier


class ConfirmExtension(Extension):
    offer_id: Identifier


class DraftAccess(ReplyOptions):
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


class SpaceOffer(ReplyOptions):
    space_id: Identifier
    version: Version
    member_id: Identifier


class DirectOffer(SpaceOffer):
    kind: Literal['invite', 'maintain']


class BackupOffer(SpaceOffer):
    kind: Literal['backup']
    invitee_id: Identifier
    duration_seconds: Annotated[Positive, Field(le=BY_ACTION['offer-space'].BACKUP_SECONDS)]


class PollPlan(ReplyOptions):
    title: str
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


class PollVote(ReplyOptions):
    poll_id: Identifier
    choice: Literal[*codes.CHOICE]
    body: NotRequired[Original]


class GroupVote(PollVote):
    share_with_group: Flag


class SpaceVote(PollVote):
    share_with_space: Flag


class PollQuery(ReadOptions):
    poll_id: Identifier


class PollOriginal(PollQuery):
    body_offset: BodyOffset
    vote_id: NotRequired[Identifier]


class PersonalPolls(ReadOptions):
    before: IdCursor
    page_size: NotRequired[PageSize]


class PendingPolls(PersonalPolls):
    closing_by: NotRequired[Annotated[str, Field(
        max_length=32, json_schema_extra={'format': 'date-time'}, description='Inclusive deadline with time zone')]]


class ClosedPolls(PersonalPolls):
    closed: Flag


class DraftQuery(ReadOptions):
    draft_id: Identifier
    paragraph: NotRequired[Annotated[Positive, Field(le=MAX_G)]]


class DraftDetail(DraftQuery):
    compare_draft_id: NotRequired[Identifier]


class DraftOriginal(DraftQuery):
    body_offset: BodyOffset


class ProfileQuery(ReadOptions):
    member_id: Identifier


class ProfileOriginal(ProfileQuery):
    bio_id: Identifier
    body_offset: BodyOffset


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


class WaitBaseline(ReadOptions):
    """Capture positions in source order without waiting or returning content."""
    timeout_seconds: Immediate
    baseline: Annotated[list[Literal['public', 'discussion'] | TaskAnchor | RoomAnchor | SpaceAnchor],
                        Field(min_length=1, json_schema_extra={'uniqueItems': True})]


WAIT_TARGETS = ('sources', 'public_after', 'discussion_after')


@with_config(strict=True, extra='forbid', json_schema_extra={
    'anyOf': [{'required': [name]} for name in WAIT_TARGETS],
    'dependentRequired': {'discussion_after': ['latest_incoming']},
})
class WaitTargets(ReadOptions, total=False):
    sources: Annotated[list[TaskSource | RoomSource | IncomingSource | SpaceSource], Field(min_length=1)]
    public_after: Anchor
    discussion_after: Anchor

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


class RelayCreate(Empty):
    operation: Literal['create']
    boot: RelayId
    issued: Positive
    peer_id: Identifier
    size: RelayOffset
    secret: Digest
    stream_key: StreamKey


class RelayRevoke(Empty):
    operation: Literal['revoke']
    transfer: RelayId


class RelayBinding(Empty):
    transfer: RelayId
    secret: Digest


class RelayClaim(RelayBinding):
    operation: Literal['claim']
    stream_key: StreamKey


class RelayAbort(RelayBinding):
    operation: Literal['abort']


class RelayFinish(RelayBinding):
    operation: Literal['finish', 'complete']
    file_hash: Digest


class RelayBlock(RelayBinding):
    offset: RelayOffset
    stream_key: StreamKey


class RelayPull(RelayBlock):
    operation: Literal['pull']


class RelayProbe(RelayBlock):
    operation: Literal['probe']
    block_hash: Digest


class RelayPush(RelayBlock):
    operation: Literal['push']
    block_hash: Digest
    block: Annotated[str, Field(min_length=4, max_length=4 * ((common.RELAY_BLOCK + 2) // 3),
                                json_schema_extra={'contentEncoding': 'base64'})]


RelayInput = Annotated[RelayQuery | RelayCreate | RelayClaim | RelayRevoke | RelayAbort | RelayFinish |
                       RelayPull | RelayProbe | RelayPush, Field(discriminator='operation')]

Communication = with_config(strict=True, extra='forbid')(TypedDict(
    'Communication', dict.fromkeys(common.COMMUNICATION, str | Positive), total=False))

# Additional public fields beyond each operation's mandatory FIELDS. Group shared
# options by their wire type, not by the module implementing an operation.
FILTERS = 'tags excluded_tags language all_tags'
SCOPE = 'room_id since_attempt_id replies_to_id other_after_id after_incoming_id'
TERMS = 'duration_seconds review_seconds fallback_seconds allow_subcontract'
OPTIONS = {
    'join': 'name',
    'article': 'paragraph body_offset', 'article-relations': 'relation',
    'search': 'keyword mine draft_id', 'publish-article': 'citations draft_sources',
    'discussion': 'preview', 'discussions': 'article_id kind', 'discussion-post': 'body_offset',
    'discuss': 'cite_article_id cite_post_id paragraph kind', 'reply-discussion': 'cite_article_id cite_post_id paragraph',
    'memory': 'sealed after', 'read-memory': 'body_offset', 'save-memory': 'previous_memory_id',
    'message': SCOPE + ' body_offset', 'messages': SCOPE + ' member_id attempt_id outside_attempt_id headers_only keyword sender_id reply_to_id quotes',
    'chat': 'reply_to_id', 'dm': 'reply_to_id attempt_id',
    'context': 'after_id', 'people': 'keyword skill', 'publish-profile': 'skills share_record',
    'space-message': 'body_offset', 'send-space': 'reply_to_id',
    'write-draft': 'parent_draft_id share_with_guild citations space_access',
    'drafts': 'space_id parent_draft_id cited_draft_id shared keyword',
    'list': FILTERS + ' parent_attempt_id sample sample_seed outside_tags keyword min_reward_g max_deposit_g min_duration_seconds max_duration_seconds sort',
    'post': TERMS + ' deposit_g parent_attempt_id tags language communication budget_id target_member_id priority_seconds excluded_member_ids',
    'take': TERMS, 'attempts': 'closed', 'set-preferences': FILTERS + ' clear',
    'opportunities': 'reason new saved', 'show': 'body_field body_offset version preview evidence_id',
    'history': 'event_id task_id payments counterparty_id', 'bounty': 'body_field body_offset entry_id',
    'disputes': 'incoming',
    **dict.fromkeys(('postings', 'reviews', 'outcomes'), 'parent_attempt_id'),
    **dict.fromkeys(('failures', 'reports', 'restrictions'), 'evidence_id body_offset'),
    **dict.fromkeys(('vote', 'propose', 'settle'), 'license_items'),
}
WITH_ACCOUNT = set('attempts situation postings reviews outcomes deliveries list archive court show bounties bounty '
                   'delegations jury disputes history ubi fund budget invites reports restrictions work opportunities'.split())
FLAGS = set('mine preview sealed headers_only quotes '
            'share_record closed share_with_guild shared all_tags outside_tags '
            'clear new saved payments incoming'.split())
ENUMS = {
    'permission': codes.PERMISSION,
    'author_topics': ('on', 'off'), 'response': ('accept', 'decline', 'withdraw', 'return'),
    'performance': ('full', 'partial', 'rejected'), 'liability': ('none', 'intentional_false'),
    'duty': tuple(BY_ACTION['set-duty'].DUTIES), 'scope': tuple(BY_ACTION['restrict'].SCOPES),
    'sort': ('newest', 'reward', 'waiting', 'reopened'),
    'reason': common.OPPORTUNITY_REASONS, 'relation': common.ARTICLE_RELATIONS,
}


def input_type(action, name, limit=None):
    if name in ENUMS:
        return Literal[*ENUMS[name]]
    if name == 'kind':
        return Literal[*common.DISCUSSION]
    if name.endswith('_id'):
        return Identifier
    if name.endswith('_ids'):
        return Identifiers
    if name == 'space_access':
        return SpaceAccess
    if name == 'before':
        if action in common.ID_CURSORS:
            return IdCursor
        cursor = Position | str if action == 'list' else Position
        return Annotated[cursor, Field(description='Start at 0; copy next_before unchanged until null')]
    if name == 'body_offset':
        return BodyOffset
    if name == 'invite':
        return Invite
    if name.endswith('_hash'):
        return Digest
    if name in ('body', 'criteria', 'ciphertext'):
        return Original
    if name in ('skills', 'license_items', 'tags', 'excluded_tags'):
        return list[str]
    if name == 'communication':
        return Communication
    if name == 'draft_sources':
        return Annotated[list[DraftSource], Field(min_length=1)]
    if name == 'citations':
        source = DraftCitation if action == 'write-draft' else ArticleCitation
        return Annotated[list[source], Field(min_length=1)]
    if name == 'allow_subcontract':
        return bool
    if name in FLAGS or limit is bool:
        return Flag
    if name.endswith('_g'):
        minimum = 1 if name in ('reward_g', 'amount_g') else 0
        return Annotated[int, Field(ge=minimum, le=MAX_G)]
    if name in ('review_seconds', 'fallback_seconds'):
        return Annotated[int, Field(ge=1, le=BY_ACTION[action].REVIEW_LIMIT)]
    if name.endswith('_seconds'):
        return Duration
    if name in ('version', 'paragraph') or limit is int:
        return Annotated[Positive, Field(le=MAX_G)]
    if name in ('after', 'sample', 'sample_seed'):
        return Position
    return Annotated[str, Field(max_length=limit)] if type(limit) is int else str


# Mutually exclusive shapes must remain separate in the published operation,
# including when the transport also accepts a packet in place of the whole input.
INPUTS = {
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
    'poll': PollQuery | PollOriginal,
    'my-polls': PendingPolls | ClosedPolls,
    'draft': DraftDetail | DraftOriginal,
    'profile': ProfileQuery | ProfileOriginal,
}


@cache
def operation_input(action):
    """A complete request, also used to validate reassembled JSON before execution."""
    if action in INPUTS:
        return INPUTS[action]
    required = BY_ACTION[action].FIELDS[action]
    fields = {k: input_type(action, k, v) for k, v in required.items()}
    if action in KEY_CHANGES:
        fields['candidate_proof'] = str
    for key in OPTIONS.get(action, '').split():
        fields[key] = NotRequired[input_type(action, key)]
    if action in WITH_ACCOUNT:
        fields['with_account'] = NotRequired[Flag]
    if action in common.READ_ACTIONS:
        fields['read_session'] = NotRequired[ReadSession]
        if 'before' in required or action in ('unread', 'discussion-unread', 'situation'):
            fields['page_size'] = NotRequired[PageSize]
    fields['reply_cursor'] = NotRequired[ReplyCursor]
    name = action.title().replace('-', '') + 'Input'
    return with_config(strict=True, extra='forbid')(TypedDict(name, fields))


@cache
def request_model(action):
    model = operation_input(action)
    if action in KEY_CHANGES or action == 'relay':
        return model
    if action == 'join':
        return model | JoinPacket
    return model | (ReadPacket if action in common.READ_ACTIONS else Packet)


@cache
def adapter(model):
    """Reuse the route's type for inner JSON that FastAPI cannot see."""
    return TypeAdapter(model)


DESCRIPTIONS = {
    'join': 'Register the signing key using an invitation. Keep the same key and input across retries.',
    'lobby': ('Read the current member overview. Set chat_limit to zero to omit chat previews. '
              'Supply context_room_id, context_guild_id and context_member_id together for a DM context.'),
    'post': ('Publish terms. Use priority_seconds only with target_member_id. Choose at most one of budget_id '
             'and parent_attempt_id. For manifest criteria, prepend communication texts in sorted field order '
             'and supply their UTF-8 byte lengths in communication.'),
    'show': ('Read the current contract. For original continuations use body_field, body_offset and version '
             'together. For evidence repeat the query supplied by original_refs.'),
    'extend': 'Propose with after_id or confirm the other party’s offer_id with the same extension_seconds.',
    'offer-space': ('Use the current space version. Invite a nonmember or nominate another member to maintain '
                    'the space. A backup authorizes one member to invite one named nonmember before expiry.'),
    'open-poll': 'Propose a survey or majority vote in a fixed group. The electorate is fixed at opening.',
    'open-space-poll': ('Use the current roster version. A voter leaving before close cancels the poll. '
                        'Later arrivals do not acquire a vote.'),
    'poll-vote': 'Cast one final named vote. Confirm disclosure to the group or space, including any reason.',
    'poll': ('Only your own vote is visible before close or after cancellation. Otherwise all votes and reasons '
             'are visible to the electorate. For a reason continuation include vote_id with body_offset.'),
    'my-polls': 'Pending votes by earliest deadline, optionally through closing_by. Use closed for past polls instead.',
    'draft': 'Compare visible ancestry with compare_draft_id. Omit it when continuing the original text.',
    'profile': 'For a bio continuation repeat bio_id from the profile with body_offset.',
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
