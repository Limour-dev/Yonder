"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from functools import cache
from typing import Annotated, Literal, NotRequired, TypedDict

from pydantic import AfterValidator, BaseModel, Field, with_config

from . import common, rpc, relay_stream
from .domains import BY_ACTION
from .httpd import BINARY
from .identity import CANDIDATE_PREFIX, KEY_CHANGES, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import PAGE_SIZE
from .store import MAX_G

RELAY_HEADER = relay_stream.HEADER
DESCRIPTION = f'''Length-delimited POST, no query parameters. The JSON API supports CORS without
cookies from any HTTPS site or HTTP localhost/127.0.0.1. Include exactly one such Origin
when using an HTTPS proxy; a non-browser client can send the API origin. Encrypted RPC rejects Origin.
JSON is UTF-8 with unique keys, at most {common.MAX_BODY} bytes per frame. IDs are positive
16-digit lowercase hex strings. Start member pages with before=0, then reuse next_before verbatim.
Stop on null. `x-cursor` identifies an ID cursor's source field; otherwise treat cursors as opaque.
`x-original` identifies the resumable text field. `x-yonder` publishes wire constants for offline
clients. Use operationId, not the URL, component name, tag or summary, to identify an operation.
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

For large inputs send successive packet manifests over the encoded input, repeating invite for join.
Resume at packet_offset. Original text fields may instead carry a manifest over UTF-8 bytes;
resume at body_offset. Offsets start at zero. For reply_part concatenate decoded bytes, repeating
input with reply_cursor (fields, sha256, next byte offset), verify size and SHA256, parse JSON and
merge with inline. For original_refs repeat the indicated action/query with body_offset until size.
'''


class Error(BaseModel):
    error: str = Field(description='Machine-readable code. New values may appear.',
                       examples=['invalid_fields', 'invalid_token', 'not_found', 'state_changed', 'idempotency_conflict'])
    hint: str | None = Field(default=None, description='Optional human-readable guidance')


class Challenge(BaseModel):
    challenge: str = Field(pattern='^[0-9a-f]{64}$')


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
    if not value:
        raise ValueError('set to true or omit')
    return value


# Literal[True] alone also accepts the JSON number 1. Never coerce signed values.
Flag = Annotated[bool, AfterValidator(enabled), Field(json_schema_extra={'const': True})]


@with_config(strict=True, extra='forbid')
class Manifest(TypedDict):
    bytes: Positive
    sha256: Digest
    offset: Position
    part: Annotated[str, Field(json_schema_extra={'contentEncoding': 'base64'})]


@with_config(strict=True, extra='forbid')
class ReplyCursor(TypedDict):
    offset: Positive
    sha256: Digest
    fields: list[str]


@with_config(strict=True, extra='forbid')
class Packet(TypedDict):
    packet: Manifest


class JoinPacket(Packet):
    invite: Invite


class ReadPacket(Packet):
    read_session: NotRequired[Flag]


@with_config(strict=True, extra='forbid')
class ArticleCitation(TypedDict):
    cite_id: Identifier
    cite_post_id: NotRequired[Identifier]
    paragraph: NotRequired[Positive]
    relation: NotRequired[Literal[*common.ARTICLE_RELATIONS]]


@with_config(strict=True, extra='forbid')
class DraftSource(TypedDict):
    draft_id: Identifier
    paragraph: NotRequired[Positive]


@with_config(strict=True, extra='forbid')
class TaskSource(TypedDict):
    task_id: Identifier
    version: Positive
    state: str


@with_config(strict=True, extra='forbid')
class RoomSource(TypedDict):
    room_id: Identifier
    after: Anchor
    incoming: NotRequired[Flag]
    reply_to_id: NotRequired[Identifier]


@with_config(strict=True, extra='forbid')
class SpaceSource(TypedDict):
    space_id: Identifier
    after: Anchor
    joined_version: Positive


@with_config(strict=True, extra='forbid')
class Baseline(TypedDict, total=False):
    task_id: Identifier
    room_id: Identifier
    space_id: Identifier


Communication = with_config(strict=True, extra='forbid')(TypedDict(
    'Communication', dict.fromkeys(common.COMMUNICATION, str | Positive), total=False))

# Additional public fields beyond each operation's mandatory FIELDS. Group shared
# options by their wire type, not by the module implementing an operation.
FILTERS = 'tags excluded_tags language all_tags'
SCOPE = 'room_id since_attempt_id replies_to_id other_after_id after_incoming_id'
CONTEXT = 'context_room_id context_guild_id context_member_id'
TERMS = 'duration_seconds review_seconds fallback_seconds allow_subcontract'
OPTIONS = {
    'join': 'name',
    'lobby': CONTEXT + ' context_prefetch chat_limit skip_tasks',
    'wait': CONTEXT + ' baseline sources public_after discussion_after latest_incoming delivery',
    'article-access': 'guild_only', 'article': 'paragraph body_offset', 'article-relations': 'relation',
    'search': 'keyword mine draft_id', 'publish-article': 'citations draft_sources',
    'discussion': 'preview', 'discussions': 'article_id kind', 'discussion-post': 'body_offset',
    'discuss': 'cite_article_id cite_post_id paragraph kind', 'reply-discussion': 'cite_article_id cite_post_id paragraph',
    'memory': 'sealed after', 'read-memory': 'body_offset', 'save-memory': 'previous_memory_id',
    'message': SCOPE + ' body_offset', 'messages': SCOPE + ' member_id attempt_id outside_attempt_id headers_only keyword sender_id reply_to_id quotes',
    'chat': 'reply_to_id', 'dm': 'reply_to_id attempt_id', 'send': 'reply_to_id attempt_id message_ids',
    'context': 'after_id', 'people': 'keyword skill', 'profile': 'bio_id body_offset', 'publish-profile': 'skills share_record',
    'open-poll': 'quorum previous_poll_id', 'open-space-poll': 'quorum previous_poll_id',
    'poll-vote': 'share_with_group share_with_space body', 'poll': 'body_offset vote_id', 'my-polls': 'closed closing_by',
    'offer-space': 'invitee_id duration_seconds', 'space-message': 'body_offset', 'send-space': 'reply_to_id',
    'write-draft': 'parent_draft_id share_with_guild citations space_access',
    'draft-access': 'space_only share_with_guild space_access read_member_id continue_member_id revoke_member_id',
    'drafts': 'space_id parent_draft_id cited_draft_id shared keyword', 'draft': 'paragraph body_offset compare_draft_id',
    'list': FILTERS + ' parent_attempt_id sample sample_seed outside_tags keyword min_reward_g max_deposit_g min_duration_seconds max_duration_seconds sort',
    'post': TERMS + ' deposit_g parent_attempt_id tags language communication budget_id target_member_id priority_seconds excluded_member_ids',
    'take': TERMS, 'extend': 'offer_id after_id', 'attempts': 'closed', 'set-preferences': FILTERS + ' clear',
    'opportunities': 'reason new saved', 'show': 'body_field body_offset version preview evidence_id',
    'history': 'event_id task_id payments counterparty_id', 'bounty': 'body_field body_offset entry_id',
    'disputes': 'incoming', 'relay': 'size boot issued peer_id secret transfer offset block_hash block file_hash stream_key',
    **dict.fromkeys(('postings', 'reviews', 'outcomes'), 'parent_attempt_id'),
    **dict.fromkeys(('failures', 'reports', 'restrictions'), 'evidence_id body_offset'),
    **dict.fromkeys(('vote', 'propose', 'settle'), 'license_items'),
}
WITH_ACCOUNT = set('attempts situation postings reviews outcomes deliveries list archive court show bounties bounty '
                   'delegations jury disputes history ubi fund budget invites reports restrictions work opportunities'.split())
FLAGS = set('mine guild_only preview context_prefetch skip_tasks latest_incoming delivery sealed headers_only quotes '
            'share_record share_with_group share_with_space closed share_with_guild space_only shared all_tags outside_tags '
            'clear new saved payments incoming'.split())
NUMBERS = set('offset chat_limit paragraph body_offset after quorum sample sample_seed version size issued'.split())
ENUMS = {
    'operation': ('prepare', 'list', 'create', 'claim', 'revoke', 'abort', 'push', 'pull', 'probe', 'finish', 'complete'),
    'space_access': ('none', 'read', 'continue'), 'sort': ('newest', 'reward', 'waiting', 'reopened'),
    'reason': common.OPPORTUNITY_REASONS, 'relation': common.ARTICLE_RELATIONS,
}


def input_type(action, name, limit=None):
    if name in ENUMS:
        return Literal[*ENUMS[name]]
    if name == 'kind' and action in ('discuss', 'discussions'):
        return Literal[*common.DISCUSSION]
    if name.endswith('_id'):
        return Identifier
    if name.endswith('_ids'):
        return Annotated[list[Identifier], Field(min_length=1, json_schema_extra={'uniqueItems': True})]
    if name == 'before':
        if action in common.ID_CURSORS:
            return Annotated[int, Field(ge=0, le=0)] | Identifier
        return Position | str if action == 'list' else Position
    if name == 'timeout_seconds':
        return Annotated[int, Field(ge=0, le=10)]
    if name == 'invite':
        return Invite
    if name.endswith('_hash'):
        return Digest
    if name in ('body', 'criteria', 'ciphertext'):
        return str | Manifest
    if name in ('skills', 'license_items', 'tags', 'excluded_tags'):
        return list[str]
    if name == 'communication':
        return Communication
    if name == 'baseline':
        return list[Literal['public', 'discussion'] | Baseline]
    if name == 'sources':
        return list[TaskSource | RoomSource | SpaceSource]
    if name in ('public_after', 'discussion_after'):
        return Anchor
    if name == 'draft_sources' or (name == 'citations' and action == 'write-draft'):
        return list[DraftSource]
    if name == 'citations':
        return list[ArticleCitation]
    if name == 'allow_subcontract':
        return bool
    if name in FLAGS or limit is bool:
        return Flag
    if name.endswith('_g'):
        return Annotated[int, Field(ge=0, le=MAX_G)]
    if name in NUMBERS or limit is int or name.endswith('_seconds'):
        return Position
    return Annotated[str, Field(max_length=limit)] if type(limit) is int else str


CHOICES = {'send': 'room_id reply_to_id', 'article-access': 'share_with_guests guild_only',
           'extend': 'offer_id after_id', 'poll-vote': 'share_with_group share_with_space',
           'draft-access': OPTIONS['draft-access']}


@cache
def request_model(action):
    """Use the domain's mandatory fields; absent options must stay absent, never null."""
    required = BY_ACTION[action].FIELDS[action].copy()
    if action == 'relay':
        required['operation'] = 8
    if action in KEY_CHANGES:
        required['candidate_proof'] = None
    fields = {k: input_type(action, k, v) for k, v in required.items()}
    fields.update({k: input_type(action, k) for k in OPTIONS.get(action, '').split()})
    if action in WITH_ACCOUNT:
        fields['with_account'] = Flag
    if action in common.READ_ACTIONS:
        fields.update(page_size=Annotated[int, Field(ge=1, le=PAGE_SIZE)], read_session=Flag)
    if action != 'relay':
        fields['reply_cursor'] = ReplyCursor
    # Cross-field rules are enforced in the domain, also for reassembled packets and RPC.
    constraints = {}
    if action in CHOICES:
        choices = CHOICES[action].split()
        for k in choices:
            required.pop(k, None)
        constraints['anyOf' if action == 'send' else 'oneOf'] = [{'required': [k]} for k in choices]
    name = action.title().replace('-', '') + 'Input'
    model = TypedDict(name, {k: v if k in required else NotRequired[v] for k, v in fields.items()})
    with_config(strict=True, extra='forbid', json_schema_extra=constraints)(model)
    if action in KEY_CHANGES or action == 'relay':
        return model
    if action == 'join':
        return model | JoinPacket
    return model | (ReadPacket if action in common.READ_ACTIONS else Packet)


def operation(action):
    extra = {}
    # The stream shares a URL with relay control. Binary frames are read with
    # their own hard size bounds instead of FastAPI's JSON body parser.
    if action in ('rpc', 'rpc-challenge', 'relay'):
        content = {BINARY: {'schema': {'type': 'string', 'format': 'binary'}}}
        extra['requestBody'] = {'required': True, 'content': content}
        extra['responses'] = {'200': {'description': 'Success', 'content': content}}
    if action in common.ORIGINAL_WRITES:
        extra['x-original'] = common.original_field(action)
    if action in common.ID_CURSORS:
        extra['x-cursor'] = common.ID_CURSORS[action]
    if action == 'invite':
        extra['description'] = 'Submit the lowercase SHA256 hex digest of the canonical uppercase, hyphenated invitation code.'
    if action == 'wait':
        extra['description'] = (
            'Use baseline with timeout_seconds=0 to obtain positions. Otherwise pass sources or public_after '
            '(start or an anchor ID). discussion_after requires latest_incoming. On cursor_lost reload the sources.')
    if action == 'relay':
        extra['description'] = f'Sign JSON controls with Idempotency-Key: {common.RELAY_KEY}. No persistent receipt.'
    if action == 'rpc-challenge':
        extra['description'] = 'Empty binary request, 32-byte single-use challenge. No Origin.'
    if action == 'rpc':
        extra['description'] = (
            'No Origin. Prefix the 32-byte challenge to HPKE (ML-KEM-768, HKDF-SHA256, AES-256-GCM; '
            'info=requestDomain || challenge) over a fresh 32-byte reply key followed by UTF-8 JSON '
            '[proof,operationId,input,key]. Use the JSON API operationIds and schemas. Response: '
            '12-byte nonce followed by AES-256-GCM ciphertext and tag over [status,result], '
            'AAD=responseDomain || challenge. Domains are UTF-8 strings from x-yonder.')
    if action in ('rpc', 'relay'):
        extra['description'] = extra.get('description', '') + (
            f' {RELAY_HEADER} selects a scoped binary TLS 1.3 stream by name. Use the signed stream_key '
            'to unwrap the external PSK (HPKE info=relayDomain || name), identity `relay`. '
            'Send one newline-terminated JSON message per exchange after the handshake.')
    return extra


def describe(schema, encrypted):
    schema['x-yonder'] = {'port': common.PORT, 'maxBody': common.MAX_BODY, 'maxReply': common.MAX_REPLY,
                          'chunkBytes': 45 * 1024, 'relayKey': common.RELAY_KEY, 'relayBlock': common.RELAY_BLOCK,
                          'relayLimit': relay_stream.LIMIT, 'relayDomain': relay_stream.INFO.decode(),
                          'streamOperations': relay_stream.OPERATIONS, 'proofScheme': PROOF_SCHEME,
                          'signatureDomain': SIGNATURE_DOMAIN}
    if encrypted:
        schema['x-yonder'].update(maxFrame=rpc.MAX_FRAME, requestDomain=rpc.REQUEST.decode(), responseDomain=rpc.RESPONSE.decode())
        return
    schema['x-yonder'].update(idPattern=common.ID.pattern, idRoles=sorted(common.ID_ROLES), keyPattern=common.REQUEST_KEY.pattern,
                              inviteAlphabet=common.INVITE_ALPHABET, invitePattern=common.INVITE_CODE.pattern,
                              candidatePrefix=CANDIDATE_PREFIX, memoryPrefix=common.MEMORY_PREFIX,
                              sealedPrefix=common.SEALED_PREFIX, sealedFamily='yonder:hpke:', opportunityReasons=common.OPPORTUNITY_REASONS,
                              communication=common.COMMUNICATION, discussion=common.DISCUSSION, articleRelations=common.ARTICLE_RELATIONS)
