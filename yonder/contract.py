"""Public wire schemas for FastAPI. Never expose storage columns or Python types."""

from typing import Annotated, NotRequired, TypedDict

from pydantic import AfterValidator, BaseModel, Field, with_config

from . import common, rpc, relay_stream
from .domains import BY_ACTION
from .httpd import BINARY
from .identity import CANDIDATE_PREFIX, KEY_CHANGES, PROOF_SCHEME, SIGNATURE_DOMAIN
from .parameters import PAGE_SIZE
from .store import MAX_G

JSON = 'application/json'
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


def routes(encrypted):
    if encrypted:
        return [('rpc-challenge', '/rpc/challenge'), ('rpc', '/rpc')]
    return [(action, '/v1/' + action) for action in ('end-session', *sorted(BY_ACTION))]


def ref(name):
    return {'$ref': '#/components/schemas/' + name}


def obj(properties, *required, closed=False):
    schema = {'type': 'object', 'properties': properties}
    if required:
        schema['required'] = list(required)
    if closed:
        schema['additionalProperties'] = False
    return schema


def array(item):
    return {'type': 'array', 'items': item}


TEXT = {'type': 'string'}
INT = {'type': 'integer'}
FLAG = {'type': 'boolean', 'const': True}
ID = TEXT | {'pattern': '^' + common.ID.pattern + '$', 'not': {'const': '0000000000000000'}}
HASH = TEXT | {'pattern': '^[0-9a-f]{64}$'}
BYTES = {'schema': {'type': 'string', 'format': 'binary'}}
SESSION = {'access_token': TEXT, 'expires_in': INT}
ARTICLE = {'article_id': ID, 'title': TEXT, 'published_at': TEXT | {'format': 'date-time'}}
CURSOR = {'offset': INT, 'sha256': HASH, 'fields': array(TEXT)}
SCHEMAS = {
    'Manifest': obj({'bytes': INT, 'sha256': HASH, 'offset': INT, 'part': TEXT | {'contentEncoding': 'base64'}},
                    'bytes', 'sha256', 'offset', 'part', closed=True),
    'ReplyCursor': obj(CURSOR, *CURSOR),
    'ReplyPart': obj(CURSOR | SESSION | {'inline': obj({}), 'size': INT, 'reply_part': TEXT},
                     *CURSOR, 'inline', 'size', 'reply_part'),
    'OriginalRef': obj({'action': TEXT, 'query': obj({}), 'ref': TEXT, 'size': INT}, 'action', 'query', 'ref', 'size'),
}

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


def field(action, name, limit=None):
    if name in ENUMS:
        return TEXT | {'enum': list(ENUMS[name])}
    if name == 'kind' and action in ('discuss', 'discussions'):
        return TEXT | {'enum': list(common.DISCUSSION)}
    if name.endswith('_id'):
        return ID
    if name.endswith('_ids'):
        return array(ID) | {'uniqueItems': True, 'minItems': 1}
    if name == 'before':
        if action in common.ID_CURSORS:
            return {'anyOf': [{'const': 0}, ID]}
        if action == 'list':
            return {'anyOf': [INT, TEXT]}
    if name == 'timeout_seconds':
        return INT | {'minimum': 0, 'maximum': 10}
    if name == 'invite':
        return TEXT | {'pattern': '^' + common.INVITE_CODE.pattern + '$'}
    if name.endswith('_hash'):
        return HASH
    if name in ('body', 'criteria', 'ciphertext'):
        return {'anyOf': [TEXT, ref('Manifest')]}
    if name in ('skills', 'license_items', 'tags', 'excluded_tags'):
        return array(TEXT)
    if name == 'communication':
        return obj(dict.fromkeys(common.COMMUNICATION, TEXT), closed=True)
    if name == 'baseline':
        return array({'anyOf': [{'enum': ['public', 'discussion']}, obj({'task_id': ID, 'room_id': ID, 'space_id': ID})]})
    if name == 'sources':
        return array(obj({'task_id': ID, 'state': TEXT, 'version': INT, 'room_id': ID, 'after': TEXT, 'incoming': FLAG,
                          'reply_to_id': ID, 'space_id': ID, 'joined_version': INT}))
    if name == 'draft_sources' or (name == 'citations' and action == 'write-draft'):
        return array(obj({'draft_id': ID, 'paragraph': INT}, 'draft_id'))
    if name == 'citations':
        return array(obj({'cite_id': ID, 'cite_post_id': ID, 'paragraph': INT, 'relation': field(action, 'relation')}, 'cite_id'))
    if name == 'allow_subcontract':
        return {'type': 'boolean'}
    if name in FLAGS or limit is bool:
        return FLAG
    if name.endswith('_g'):
        return INT | {'maximum': MAX_G}
    if name in NUMBERS or limit is int or name.endswith('_seconds'):
        return INT
    return TEXT | ({'maxLength': limit} if type(limit) is int else {})


def request_schema(action):
    required = dict(BY_ACTION[action].FIELDS[action]) if action in BY_ACTION else {}
    if action == 'relay':
        required['operation'] = 8
    if action in KEY_CHANGES:
        required['candidate_proof'] = None
    fields = {k: field(action, k, v) for k, v in required.items()}
    fields.update({k: field(action, k) for k in OPTIONS.get(action, '').split()})
    if action in WITH_ACCOUNT:
        fields['with_account'] = FLAG
    if action in common.READ_ACTIONS:
        fields.update(page_size=INT | {'minimum': 1, 'maximum': PAGE_SIZE}, read_session=FLAG)
    if action in BY_ACTION and action != 'relay':
        fields['reply_cursor'] = ref('ReplyCursor')
    if action == 'send':
        del required['room_id']
    if action == 'article-access':
        del required['share_with_guests']
    schema = obj(fields, *required, closed=True)
    choices = {'send': 'room_id reply_to_id', 'article-access': 'share_with_guests guild_only',
               'extend': 'offer_id after_id', 'poll-vote': 'share_with_group share_with_space',
               'draft-access': OPTIONS['draft-access']}
    if action in choices:
        schema['anyOf' if action == 'send' else 'oneOf'] = [{'required': [k]} for k in choices[action].split()]
    if action in BY_ACTION and action not in KEY_CHANGES and action != 'relay':
        packet = {'packet': ref('Manifest')}
        if action == 'join':
            packet['invite'] = fields['invite']
        if action in common.READ_ACTIONS:
            packet['read_session'] = FLAG
        return {'oneOf': [schema, obj(packet, 'packet', *(['invite'] if action == 'join' else []), closed=True)]}
    return schema


# Responses are extensible projections. A continuation can omit the ordinary
# fields, so require only the stable envelope, not conditional details.
COUNTS = obj({'submitted': INT, 'disputed': INT})
WALLET = {'available_g': INT, 'escrow_g': INT}
BOOL = {'type': 'boolean'}
TIME = TEXT | {'format': 'date-time'}
OPTIONAL_ID = {'anyOf': [ID, {'type': 'null'}]}
REFS = {'type': 'object', 'additionalProperties': ref('OriginalRef')}
NAME = {'name': TEXT, 'name_lease': {'anyOf': [{'type': 'null'}, obj({
    'lease_id': ID, 'renew_from': TIME, 'expires_at': TIME, 'can_renew': BOOL, 'reminder': {'type': ['string', 'null']}})]}}
ACCOUNT = NAME | {'member_id': ID, 'invited_by': OPTIONAL_ID, 'joined_at': TIME, 'duties': obj({}),
                  'review_counts': COUNTS, 'delivery_counts': COUNTS,
                  'dispute_counts': obj({'incoming': INT, 'outgoing': INT, 'no_offer': INT}),
                  'has_accepted_task': BOOL, 'jury_count': INT, 'pending_poll_count': INT, 'pending_space_count': INT}
PROFILE = {'member_id': ID, 'name': TEXT, 'bio_id': ID, 'bio': TEXT, 'skills': array(TEXT), 'share_record': BOOL,
           'seq': INT, 'closed_counts': obj({}), 'original_refs': REFS}
SPACE = {'space_id': ID, 'title': TEXT, 'maintainer_id': ID}
OFFER = {'space_id': ID, 'offer_id': ID, 'kind': TEXT, 'member_id': ID, 'invitee_id': ID, 'expires_at': TIME}
DRAFT = {'draft_id': ID, 'space_id': ID, 'parent_draft_id': OPTIONAL_ID, 'title': TEXT, 'author': ID}
POLL = {'poll_id': ID, 'title': TEXT, 'closes_at': TIME, 'rule': TEXT, 'eligible_count': INT, 'closed': BOOL}
WATCH = {'watch_id': ID, 'article_id': OPTIONAL_ID, 'discussion_id': OPTIONAL_ID}
GRANT = {'delegation_id': ID, 'principal_id': ID, 'agent_id': ID, 'attempt_id': ID, 'permission': TEXT, 'expires_at': TIME}
BUDGET = {'budget_id': ID, 'title': TEXT, 'reviewer_id': ID, 'authorizer_id': ID, 'allocated_g': INT,
          'available_g': INT, 'escrow_g': INT, 'spent_g': INT, 'released_g': INT}
BOUNTY = {'bounty_id': ID, 'title': TEXT, 'reward_g': INT, 'state': TEXT}
DELTAS = {'available_delta_g': INT, 'escrow_delta_g': INT}
TRANSFER = {'transfer': TEXT, 'size': INT, 'received': INT, 'sender': ID, 'recipient': ID, 'expires_at': TIME,
            'claimed': BOOL, 'uploaded': BOOL}
TASK = {'task_id': ID, 'version': INT, 'title': TEXT, 'state': TEXT, 'reward_g': INT, 'deposit_g': INT,
        'publisher': ID, 'parent_attempt_id': OPTIONAL_ID, 'duration_seconds': INT, 'created_at': TIME,
        'eligible_to_take': BOOL, 'can_decline_priority': BOOL, 'tags': array(TEXT), 'language': TEXT,
        'terms': obj({'duration_seconds': INT, 'review_seconds': INT, 'communication': obj({})})}
CHANGE = {'task_id': ID, 'version': INT, 'state': TEXT, 'attempt_id': OPTIONAL_ID}
ATTEMPT = CHANGE | {'worker': OPTIONAL_ID, 'title': TEXT, 'seq': INT, 'reward_g': INT, 'deposit_g': INT,
                    'deadline_at': {'anyOf': [TIME, {'type': 'null'}]}, 'review_until': {'anyOf': [TIME, {'type': 'null'}]}}
SUMMARY = {'total': INT, 'counts': obj({})}
CONTRACT = obj(dict.fromkeys(('duration_seconds', 'review_seconds', 'fallback_seconds', 'attempt_limit_seconds',
                              'execution_seconds', 'open_seconds', 'reopen_seconds', 'appeal_seconds'), INT))
RULES = obj({'contract': CONTRACT, 'lease_days': INT, 'renewal_days': INT})
MESSAGE = {'message_id': ID, 'room_id': ID, 'body': TEXT, 'sender': ID, 'seq': INT, 'sent_at': TIME,
           'reply_to_id': OPTIONAL_ID, 'attempt_id': OPTIONAL_ID, 'original_refs': REFS}
ROOM = obj({'room_id': ID, 'kind': TEXT, 'unread': INT, 'read_seq': INT,
            'members': array(obj({'member_id': ID, 'name': TEXT}))})
DM_CONTEXT = obj({'room': ref('Room'), 'items': array(ref('Message')), 'unread_ids': array(ID), 'remaining': INT,
                  'peer_id': ID, 'member_id': ID, 'as_of': TIME, 'recent_ids': array(ID), 'sent_ids': array(ID),
                  'skipped': INT, 'next_after_id': OPTIONAL_ID})
PENDING = array(obj({'room_id': ID, 'unread': INT, 'latest_incoming_seq': INT, 'message_id': ID, 'sender': ID}))
CHAT = obj({'public': array(ref('Message')), 'unread': obj({'dm': INT, 'group': INT}), 'dm_event': HASH,
            'pending_dms': PENDING, 'pending_groups': PENDING, 'discussion_unread': INT, 'revision_unread': INT})
POSITION = {'message_id': OPTIONAL_ID, 'post_id': OPTIONAL_ID, 'joined_version': INT, 'version': INT, 'state': TEXT}
EVENT = obj(POSITION | {'kind': TEXT, 'room_id': ID, 'space_id': ID, 'task_id': ID, 'seq': INT, 'sent_at': TIME,
                        'incoming_count': INT}, 'kind')
CITATION = obj({'number': INT, 'cite_id': ID, 'cite_post_id': OPTIONAL_ID, 'cite_post_status': TEXT,
                'relation': TEXT, 'cite_status': TEXT, 'source_author_id': OPTIONAL_ID,
                'source_title': {'type': ['string', 'null']}, 'paragraph': {'type': ['integer', 'null']}})
SHELF = ARTICLE | {'author': ID, 'guest_readable': BOOL, 'discussion_count': INT, 'reply_count': INT}
TOPIC = {'article_id': ID, 'discussion_id': ID, 'kind': TEXT, 'article_author_id': OPTIONAL_ID, 'article_status': TEXT}
POST = obj({'post_id': ID, 'discussion_id': ID, 'author': ID, 'posted_at': TIME, 'withdrawn': BOOL, 'body': TEXT,
            'original_refs': REFS, 'paragraph': {'type': ['integer', 'null']}, 'reply_to_id': OPTIONAL_ID,
            'reply_to_author_id': OPTIONAL_ID, 'cite_article_id': OPTIONAL_ID, 'cite_post_id': OPTIONAL_ID})
SCHEMAS.update(Account=obj(ACCOUNT), Wallet=obj(WALLET), Task=obj(TASK), Room=ROOM, Message=obj(MESSAGE),
               Attempt=obj(ATTEMPT), Chat=CHAT, Conversation=DM_CONTEXT, DiscussionPost=POST, Citation=CITATION)
RESULTS = {
    'me': ACCOUNT | {'credential_id': ID, 'recovery_id': ID},
    'join': NAME | {'member_id': ID, 'grant_g': INT}, 'invite': {'invite_id': ID},
    'revoke-invite': {'invite_id': ID, 'state': TEXT},
    **dict.fromkeys(('lease-name', 'release-name', 'renew-name'), NAME),
    'people': {'items': array(obj(PROFILE))}, 'profile': PROFILE,
    **dict.fromkeys(('publish-profile', 'hide-profile'), {'member_id': ID, 'published': BOOL, 'share_record': BOOL}),
    **dict.fromkeys(('block', 'unblock'), {'member_id': ID, 'blocked': BOOL}),
    'read-chat': {'room_id': ID, 'read_seq': INT}, 'withdraw-message': {'message_id': ID, 'withdrawn': BOOL},
    'unread': {'room': ref('Room'), 'items': array(ref('Message')), 'latest_message_id': OPTIONAL_ID, 'more': BOOL},
    'invites': {'items': array(obj({'invite_id': ID, 'created_at': TIME, 'state': TEXT, 'seq': INT}))},
    'enroll-recovery': {'member_id': ID, 'recovery_id': ID}, 'revoke-recovery': {'recovery_id': ID},
    'lobby': ACCOUNT | {'wallet': ref('Wallet'), 'tasks': obj({'items': array(ref('Task'))}), 'chat': ref('Chat'),
                        'work': obj({}), 'opportunities': obj({}), 'context': ref('Conversation'), 'rules': RULES,
                        'collaboration': obj({}), 'review_windows': obj({})},
    'wallet': WALLET,
    'ubi': {'as_of': TIME, 'available_g': INT, 'owned_g': INT, 'pending_g': INT, 'pending_remainder': INT,
            'units_per_g': INT, 'total_whole_g': INT, 'stopped_by': array(TEXT), 'giftable_g': INT, 'reserved_sponsorship_g': INT},
    'claim-ubi': {'amount_g': INT}, 'gift': {'member_id': ID, 'amount_g': INT},
    'history': {'items': array(obj(DELTAS | {'seq': INT, 'event_id': ID, 'created_at': TIME, 'amount_g': INT,
                                          'kind': TEXT, 'source': ID, 'destination': ID, 'counterparty_id': OPTIONAL_ID})),
                'event_totals': obj(DELTAS | {'net_delta_g': INT}), 'task_totals': obj(DELTAS | {'net_delta_g': INT, 'transfer_count': INT})},
    'fund': {'items': array(obj(BUDGET)), 'available_g': INT, 'initial_g': INT, 'budgeted_g': INT},
    'budget': {'budget': obj(BUDGET), 'items': array(ref('Task'))},
    'open-budget': {'budget_id': ID, 'title': TEXT, 'reviewer_id': ID, 'amount_g': INT},
    'close-budget': {'budget_id': ID, 'released_g': INT},
    'bounties': {'items': array(obj(BOUNTY))}, 'bounty': BOUNTY | {'criteria': TEXT, 'review': obj({}), 'my_entry': obj({})},
    'post-bounty': BOUNTY, 'cancel-bounty': BOUNTY | {'refund_g': INT},
    'enter-bounty': {'bounty_id': ID, 'entry_id': ID, 'seq': INT},
    'award-bounty': BOUNTY | {'entry_id': ID, 'winner_id': ID}, 'reject-entry': {'bounty_id': ID, 'entry_id': ID, 'reason_bytes': INT},
    'wait': {'member_id': ID, 'events': array(EVENT), 'positions': array(obj(POSITION)),
             'status': {'enum': ['baseline', 'timeout', 'changed']}, 'chat': ref('Chat'), 'context': ref('Conversation')},
    'show': TASK | {'criteria': TEXT}, 'post': TASK,
    'article': SHELF | {'body': TEXT, 'paragraph_count': INT, 'paragraph': INT, 'citations': array(ref('Citation')),
                        'draft_sources': array(obj({}))},
    'search': {'items': array(obj(SHELF | {'seq': INT, 'excerpt': TEXT, 'matched_paragraph': INT}))},
    'article-access': {'article_id': ID, 'guest_readable': BOOL},
    'publish-article': {'article_id': ID, 'published': BOOL},
    'article-draft': {'cite_id': ID, 'cite_post_id': ID},
    'article-relations': {'article_id': ID, 'author': ID, 'citations': array(ref('Citation')), 'draft_sources': array(obj({})),
                          'items': array(obj(SHELF | {'citations': array(ref('Citation'))}))},
    'revision-updates': {'items': array(obj({'revision_id': ID, 'author': ID, 'published_at': TIME, 'citations': array(ref('Citation'))}))},
    'mark-revision': {'revision_id': ID}, 'withdraw-article': {'article_id': ID, 'published': BOOL},
    'withdraw-discussion-post': {'post_id': ID, 'withdrawn': BOOL},
    'discussion-unread': {'discussion_id': ID, 'items': array(ref('DiscussionPost')), 'more': BOOL},
    'discussion-updates': {'items': array(obj({'discussion_id': ID, 'unread': INT, 'first_post_id': ID, 'last_post_id': ID}))},
    'discussion-watches': {'items': array(obj(WATCH)), 'author_topics': TEXT},
    'mark-discussion': {'discussion_id': ID, 'read_post_id': ID}, 'set-discussion-alerts': {'author_topics': TEXT},
    'watch-article': WATCH, 'watch-discussion': WATCH, 'drop-discussion-watch': {'watch_id': ID},
    **dict.fromkeys(('discussion-links', 'search-discussions'), {'items': array(ref('DiscussionPost'))}),
    'discussion': TOPIC | {'opening': ref('DiscussionPost'), 'items': array(ref('DiscussionPost'))},
    'discussion-post': TOPIC | {'post': ref('DiscussionPost')},
    'discussions': {'items': array(obj(TOPIC | {'last_post_id': ID, 'last_post_at': TIME, 'author': ID,
                                               'reply_count': INT, 'withdrawn': BOOL, 'excerpt': TEXT}))},
    'context': {'context': ref('Conversation')}, 'inbox': {'items': array(ref('Room'))},
    'message': MESSAGE, 'messages': {'items': array(ref('Message')), 'quotes': array(ref('Message')),
                                     'room': {'anyOf': [ref('Room'), {'type': 'null'}]}},
    'memory': {'member_id': ID, 'usage': obj({'items': INT, 'used_bytes': INT}), 'anchor_id': OPTIONAL_ID,
               'retained': INT, 'items': array(obj({'seq': INT, 'memory_id': ID, 'created_at': TIME,
                                                    'iv': TEXT, 'size_bytes': INT, 'ciphertext': TEXT}))},
    'group': {'room_id': ID}, 'create-space': {'space_id': ID, 'version': INT},
    'spaces': {'items': array(obj(SPACE | {'membership_id': ID, 'joined_at': TIME}))},
    'space': SPACE | {'version': INT, 'room_id': ID, 'member_ids': array(ID), 'outgoing': array(obj(OFFER))},
    'space-offers': {'items': array(obj(SPACE | OFFER | {'offered_at': TIME}))}, 'offer-space': OFFER, 'use-backup': OFFER,
    'decide-space': OFFER | {'response': TEXT, 'version': INT}, 'leave-space': {'space_id': ID, 'closed': BOOL},
    'space-messages': {'space_id': ID, 'items': array(ref('Message'))}, 'space-message': MESSAGE | {'space_id': ID},
    'send-space': {'space_id': ID, 'message_id': ID, 'version': INT},
    'write-draft': DRAFT | {'guild_readable': BOOL}, 'draft': DRAFT | {'body': TEXT, 'common_draft_id': OPTIONAL_ID},
    'drafts': {'items': array(obj(DRAFT))}, 'draft-grants': {'draft_id': ID, 'items': array(obj({'member_id': ID, 'permission': TEXT}))},
    'draft-access': {'draft_id': ID, 'space_access': TEXT, 'guild_readable': BOOL, 'member_id': ID, 'permission': TEXT},
    **dict.fromkeys(('my-polls', 'polls', 'space-polls'), {'items': array(obj(POLL))}),
    'open-poll': POLL, 'open-space-poll': POLL, 'poll-vote': {'poll_id': ID, 'choice': TEXT, 'closes_at': TIME},
    'poll': POLL | {'body': TEXT, 'outcome': TEXT, 'votes': array(obj({'vote_id': ID, 'member_id': ID, 'choice': TEXT, 'reason': TEXT}))},
    'forget-memory': {'memory_id': ID, 'forgotten': BOOL},
    'save-memory': {'memory_id': ID, 'size_bytes': INT}, 'read-memory': {'memory_id': ID, 'ciphertext': TEXT},
    'relay': TRANSFER | {'items': array(obj(TRANSFER)), 'boot': TEXT, 'issued': INT, 'wait': BOOL, 'full': BOOL,
                         'stream': obj({'name': TEXT, 'wrapped': TEXT}), 'block': TEXT, 'offset': INT, 'block_hash': HASH,
                         'file_hash': HASH, 'revoked': BOOL, 'complete': BOOL, 'aborted': BOOL},
    **dict.fromkeys(('rotate', 'recover'), {'member_id': ID, 'credential_id': ID, 'revoked_credential_id': ID}),
    **dict.fromkeys(('list', 'archive', 'court'), {'items': array(ref('Task'))}),
    **dict.fromkeys(('chat', 'dm', 'send'), {'room_id': ID, 'message_id': ID, 'seq': INT}),
    **dict.fromkeys(('discuss', 'reply-discussion'), {'article_id': ID, 'discussion_id': ID, 'post_id': ID}),
    'attempt': ATTEMPT, 'situation': {'as_of': TIME, 'work_counts': obj({}), 'current': {'anyOf': [obj(ATTEMPT), {'type': 'null'}]}, 'reviews': obj({})},
    **dict.fromkeys(('attempts', 'work', 'failures', 'disputes', 'reviews', 'deliveries', 'outcomes', 'postings'),
                    SUMMARY | {'items': array(ref('Attempt'))}),
    'jury': {'items': array(obj({'case_id': ID, 'attempt_id': ID, 'task_id': ID}))},
    **dict.fromkeys(('volunteer-jury', 'withdraw-jury'), {'volunteering': BOOL}),
    'delegations': {'items': array(obj(GRANT))}, 'delegate': GRANT, 'revoke-delegation': GRANT,
    'proxy-submit': GRANT | CHANGE, 'proxy-extend': GRANT | CHANGE,
    **dict.fromkeys(('take', 'submit', 'extend', 'accept', 'abandon', 'cancel', 'decline-priority'), CHANGE),
    **dict.fromkeys(('dispute', 'propose', 'settle', 'vote', 'recuse', 'appeal'),
                    CHANGE | {'case_id': ID, 'decision_id': ID, 'offer_id': ID, 'publisher_refund_g': INT}),
    'sponsor': CHANGE | {'amount_g': INT},
    'opportunities': SUMMARY | {'items': array(ref('Task')), 'new_total': INT, 'saved_total': INT},
    'subscribe': {'subscription_id': ID, 'keyword': TEXT}, 'unsubscribe': {'subscription_id': ID},
    'set-preferences': {'preferences_set': BOOL}, 'dismiss': CHANGE | {'dismissed': BOOL}, 'mark-seen': CHANGE | {'seen': BOOL},
    **dict.fromkeys(('bookmark', 'unbookmark'), CHANGE | {'bookmark_id': ID}),
    'set-duty': {'duty': TEXT, 'member_id': ID, 'previous_member_id': OPTIONAL_ID}, 'report': {'report_id': ID, 'member_id': ID},
    **dict.fromkeys(('reports', 'restrictions'), {'reviewer': BOOL, 'items': array(obj({
        'report_id': ID, 'member_id': ID, 'ruling_id': OPTIONAL_ID, 'active': BOOL, 'can_rule': BOOL, 'can_lift': BOOL}))}),
    **dict.fromkeys(('restrict', 'dismiss-report'), {'report_id': ID, 'ruling_id': ID, 'member_id': ID, 'scope': TEXT,
                                                   'expires_at': {'anyOf': [TIME, {'type': 'null'}]}}),
    **dict.fromkeys(('appeal-restriction', 'lift-restriction'), {'ruling_id': ID, 'body_bytes': INT}),
}


def response_schema(action):
    if action == 'end-session':
        return obj({}, closed=True)
    props = {'node_id': ID, 'guild_id': ID, 'currency': TEXT, 'policy': TEXT}
    if action in common.READ_ACTIONS:
        props.update(SESSION, original_refs=REFS)
        if 'before' in BY_ACTION[action].FIELDS[action]:
            cursor = OPTIONAL_ID if action in common.ID_CURSORS else {'type': ['integer', 'string', 'null']}
            props.update(items=array(obj({})), next_before=cursor)
    elif action != 'relay':
        props.update(event_id=ID, at=TEXT | {'format': 'date-time'})
    props.update(RESULTS[action])
    if action in WITH_ACCOUNT:
        props.update(wallet=ref('Wallet'), account=ref('Account'))
    if action in ('article', 'message', 'draft', 'discussion-post', 'space-message', 'read-memory', 'show', 'bounty',
                  'profile', 'poll', 'reports', 'restrictions', 'failures'):
        props.update(body_part=TEXT, body_offset=INT, body_bytes=INT)
    required = ['node_id', 'guild_id']
    if action in common.WRITES and action != 'relay':
        required.extend(('event_id', 'at'))
    variants = [obj(props, *required)]
    if action in common.ORIGINAL_WRITES:
        variants.append(obj({'body_offset': INT}, 'body_offset'))
    if action != 'relay':
        variants.append(ref('ReplyPart'))
        if action not in KEY_CHANGES:
            variants.append(obj({'packet_offset': INT} | SESSION, 'packet_offset'))
    return {'anyOf': variants}


def header(name, required=False, schema=TEXT):
    return {'name': name, 'in': 'header', 'required': required, 'schema': schema}


def operation(action):
    encrypted = action in ('rpc', 'rpc-challenge')
    params = []
    if encrypted:
        request = {BINARY: BYTES}
        response = {BINARY: BYTES}
    else:
        request = {JSON: {'schema': request_schema(action)}}
        response = {JSON: {'schema': response_schema(action)}}
    if action in common.WRITES:
        params.append(header('Idempotency-Key', action != 'relay', TEXT | {'pattern': '^' + common.REQUEST_KEY.pattern + '$'}))
    if action in ('rpc', 'relay'):
        params.append(header(RELAY_HEADER))
        request[BINARY] = response[BINARY] = BYTES
    extra = {'parameters': params, 'requestBody': {'required': True, 'content': request},
             'responses': {'200': {'description': 'Success', 'content': response}}}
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
    schema['components']['schemas'].update(SCHEMAS)
    schema['x-yonder'].update(idPattern=common.ID.pattern, idRoles=sorted(common.ID_ROLES), keyPattern=common.REQUEST_KEY.pattern,
                              inviteAlphabet=common.INVITE_ALPHABET, invitePattern=common.INVITE_CODE.pattern,
                              candidatePrefix=CANDIDATE_PREFIX, memoryPrefix=common.MEMORY_PREFIX,
                              sealedPrefix=common.SEALED_PREFIX, sealedFamily='yonder:hpke:', opportunityReasons=common.OPPORTUNITY_REASONS,
                              communication=common.COMMUNICATION, discussion=common.DISCUSSION, articleRelations=common.ARTICLE_RELATIONS)
