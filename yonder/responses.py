"""Member response models. Visibility, paging and original-text reads select fields.

Require the stable envelope, validate present fields and retain additional projections.
Only guest responses use a closed, filtering model.
"""

from functools import cache
from typing import Annotated, Literal, NotRequired, Required, TypedDict

from pydantic import Field, with_config

from . import codes, common
from .contract import Digest, DraftCitation, Empty, Identifier as ID, RelayId, TaskState, WITH_ACCOUNT
from .domains import BY_ACTION
from .identity import KEY_CHANGES
from .sessions import TOKEN_PATTERN, TTL

Time = Annotated[str, Field(json_schema_extra={'format': 'date-time'})]
AccessToken = Annotated[str, Field(pattern=f'^{TOKEN_PATTERN}$')]
SessionLifetime = Annotated[int, Field(gt=0, le=TTL, description='Read session lifetime in seconds')]


class OriginalRef(TypedDict):
    action: str
    query: dict
    ref: str
    size: int


@with_config(strict=True, extra='forbid')
class ReplyPart(TypedDict):
    fields: list[str]
    sha256: Digest
    offset: int
    inline: dict
    size: int
    reply_part: str
    access_token: NotRequired[AccessToken]
    expires_in: NotRequired[SessionLifetime]


@with_config(strict=True, extra='forbid')
class PacketProgress(TypedDict):
    packet_offset: int
    access_token: NotRequired[AccessToken]
    expires_in: NotRequired[SessionLifetime]


@with_config(strict=True, extra='forbid')
class BodyProgress(TypedDict):
    body_offset: int


def projection(name, /, **fields):
    return with_config(strict=True, extra='allow')(TypedDict(name, fields, total=False))


Refs = dict[str, OriginalRef]
Counts = projection('Counts', submitted=int, disputed=int)
Lease = projection('Lease', lease_id=ID, renew_from=Time, expires_at=Time, can_renew=bool, reminder=str | None)
NAME = dict(name=str, name_lease=Lease | None)
ACCOUNT = dict(**NAME, member_id=ID, invited_by=ID | None, joined_at=Time, duties=dict,
               review_counts=Counts, delivery_counts=Counts, has_accepted_task=bool, jury_count=int,
               dispute_counts=projection('DisputeCounts', incoming=int, outgoing=int, no_offer=int),
               pending_poll_count=int, pending_space_count=int)
WALLET = dict(available_g=int, escrow_g=int)
PROFILE = dict(member_id=ID, name=str, bio_id=ID, bio=str, skills=list[str], share_record=bool,
               seq=int, closed_counts=dict, original_refs=Refs)
SPACE = dict(space_id=ID, title=str, maintainer_id=ID)
OFFER = dict(offer_id=ID, kind=Literal[*codes.OFFER], member_id=ID, invitee_id=ID | None, expires_at=Time | None)


class Backup(Empty):
    offer_id: ID
    member_id: ID
    invitee_id: ID
    expires_at: Time
    accepted_at: Time | None
    sent_offer_id: ID | None


class VoteCounts(Empty):
    yes: int
    no: int
    abstain: int


class Vote(Empty):
    vote_id: ID
    member_id: ID
    choice: Literal[*codes.CHOICE]
    reason: NotRequired[str | None]
    original_refs: NotRequired[Refs]


DRAFT = dict(draft_id=ID, space_id=ID | None, parent_draft_id=ID | None, author_id=ID, written_at=Time,
             space_access=str | None, personal_grant=str | None, guild_readable=bool, can_continue=bool,
             continued=bool, cited=bool, has_articles=bool)
POLL_OPENED = dict(poll_id=ID, closes_at=Time, rule=Literal[*codes.RULE], eligible_count=int, quorum=int | None,
                   previous_poll_id=ID | None)
POLL = dict(**POLL_OPENED, title=str, opened_at=Time, proposer_id=ID, closed=bool, vote_count=int,
            my_choice=Literal[*codes.CHOICE] | None, room_id=ID, room_title=str, seq=int,
            space_id=ID, space_title=str, space_version=int, cancelled_at=Time | None)
Poll = projection('Poll', **POLL)
PollOutcome = Literal['cancelled', 'survey', 'no_quorum', 'no_valid_votes', 'tie', 'passed', 'rejected']
WATCH = dict(watch_id=ID, article_id=ID | None, discussion_id=ID | None)
GRANT = dict(delegation_id=ID, principal_id=ID, agent_id=ID, attempt_id=ID, permission=str, expires_at=Time)
Budget = projection('Budget', budget_id=ID, title=str, reviewer_id=ID, authorizer_id=ID, allocated_g=int,
                    available_g=int, escrow_g=int, spent_g=int, released_g=int)
BOUNTY = dict(bounty_id=ID, title=str, reward_g=int, state=str)
DELTAS = dict(available_delta_g=int, escrow_delta_g=int)
TRANSFER = dict(transfer=str, size=int, received=int, sender=ID, recipient=ID, expires_at=Time, claimed=bool, uploaded=bool)
DisputeTerms = projection('DisputeTerms', max_publisher_refund_g=int, fallback_refund_g=int, fallback_seconds=int,
                          allocation_rule=str, when=str, who=str, requires=str, visibility=str, release=str)
Terms = projection('Terms', duration_seconds=int, review_seconds=int, communication=dict,
                   tags=list[str], language=str, eligible=str, priority_until=Time, dispute=DisputeTerms,
                   subcontract=bool | dict, window_rule=str, attempt_limit_seconds=int, execution_seconds=int,
                   open_seconds=int, reopen_seconds=int, license_rule=dict)
TASK = dict(task_id=ID, version=int, title=str, state=str, reward_g=int, deposit_g=int, publisher=ID,
            parent_attempt_id=ID | None, duration_seconds=int, created_at=Time, eligible_to_take=bool,
            can_decline_priority=bool, tags=list[str], language=str | None, terms=Terms)
CHANGE = dict(task_id=ID, version=int, state=str, attempt_id=ID | None)
ATTEMPT = dict(**CHANGE, worker=ID | None, title=str, seq=int, reward_g=int, deposit_g=int,
               deadline_at=Time | None, review_until=Time | None, pending_timeout=bool,
               incoming_extension_seconds=int, child_reviews=int, original_refs=Refs)
SUMMARY = dict(total=int, counts=dict)
Task = projection('Task', **TASK)
Attempt = projection('Attempt', **ATTEMPT)
Account = projection('Account', **ACCOUNT)
Wallet = projection('Wallet', **WALLET)
Periods = projection('Periods', duration_seconds=int, review_seconds=int, fallback_seconds=int,
                     attempt_limit_seconds=int, execution_seconds=int, open_seconds=int,
                     reopen_seconds=int, appeal_seconds=int)
Rules = projection('Rules', contract=Periods, lease_days=int, renewal_days=int)
WorkSummary = projection('WorkSummary', total=int, counts=dict[str, int], as_of=Time,
                         first=Attempt | None, next_working=Attempt | None)
AlertSummary = projection('AlertSummary', total=int, reason_counts=dict[str, int], earliest_priority_until=Time)
ReviewWindow = projection('ReviewWindow', count=int, task_id=ID, attempt_id=ID, review_until=Time)
ReviewPhases = projection('ReviewPhases', ready=ReviewWindow, upcoming=ReviewWindow)
ReviewWindows = projection('ReviewWindows', publisher=ReviewPhases, worker=ReviewPhases)
MESSAGE = dict(message_id=ID, room_id=ID, body=str, sender=ID, seq=int, sent_at=Time,
               name=str, profile_published=bool, preview=str, truncated=bool,
               reply_to_id=ID | None, attempt_id=ID | None, original_refs=Refs)
Message = projection('Message', **MESSAGE)
Room = projection('Room', room_id=ID, kind=str, title=str | None, seq=int, unread=int, read_seq=int,
                  members=list[projection('RoomMember', member_id=ID, name=str)])
Conversation = projection('Conversation', room=Room, items=list[Message], unread_ids=list[ID], remaining=int,
                          peer_id=ID, member_id=ID, as_of=Time, recent_ids=list[ID], sent_ids=list[ID],
                          skipped=int, next_after_id=ID | None)
Pending = projection('Pending', room_id=ID, unread=int, latest_incoming_seq=int, message_id=ID, sender=ID)
Chat = projection('Chat', public=list[Message], unread=projection('UnreadCounts', dm=int, group=int), dm_event=Digest,
                  pending_dms=list[Pending], pending_groups=list[Pending], discussion_unread=int, revision_unread=int)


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
Citation = projection('Citation', number=int, cite_id=ID, cite_post_id=ID | None, cite_post_status=str,
                      relation=str, cite_status=str, source_author_id=ID | None, source_title=str | None,
                      paragraph=int | None)
SHELF = dict(article_id=ID, title=str, published_at=Time, author=ID, guest_readable=bool,
             discussion_count=int, reply_count=int, last_discussion_at=Time | None)
TOPIC = dict(article_id=ID, discussion_id=ID, kind=str, article_author_id=ID | None, article_status=str)
DiscussionPost = projection('DiscussionPost', post_id=ID, discussion_id=ID, author=ID, posted_at=Time,
                            withdrawn=bool, body=str, original_refs=Refs, paragraph=int | None,
                            reply_to_id=ID | None, reply_to_author_id=ID | None, cite_article_id=ID | None,
                            cite_post_id=ID | None)
Transfer = projection('Transfer', **DELTAS, seq=int, event_id=ID, created_at=Time, amount_g=int,
                      kind=str, source=ID | None, destination=ID | None, counterparty_id=ID | None)
Totals = projection('Totals', **DELTAS, net_delta_g=int, transfer_count=int)
Report = projection('Report', report_id=ID, member_id=ID, ruling_id=ID | None, active=bool, can_rule=bool, can_lift=bool)

RESULTS = {
    'me': dict(**ACCOUNT, credential_id=ID, recovery_id=ID | None),
    'join': dict(**NAME, member_id=ID, grant_g=int), 'invite': dict(invite_id=ID),
    'revoke-invite': dict(invite_id=ID, state=str),
    **dict.fromkeys(('lease-name', 'release-name', 'renew-name'), NAME),
    'people': dict(items=list[projection('Profile', **PROFILE)]), 'profile': PROFILE,
    **dict.fromkeys(('publish-profile', 'hide-profile'), dict(member_id=ID, published=bool, share_record=bool)),
    **dict.fromkeys(('block', 'unblock'), dict(member_id=ID, blocked=bool)),
    'read-chat': dict(room_id=ID, read_seq=int), 'withdraw-message': dict(message_id=ID, withdrawn=bool),
    'unread': dict(room=Room, items=list[Message], latest_message_id=ID | None, more=bool),
    'invites': dict(items=list[projection('Invitation', invite_id=ID, created_at=Time, state=str, seq=int)]),
    'enroll-recovery': dict(member_id=ID, recovery_id=ID), 'revoke-recovery': dict(recovery_id=ID),
    'lobby': dict(**ACCOUNT, wallet=Required[Wallet], tasks=projection('Tasks', items=list[Task], next_before=int | None),
                  chat=Required[Chat], work=WorkSummary, opportunities=AlertSummary, context=Conversation | None,
                  rules=Rules, collaboration=dict, review_windows=ReviewWindows),
    'wallet': WALLET,
    'ubi': dict(as_of=Time, available_g=int, owned_g=int, pending_g=int, pending_remainder=int, units_per_g=int,
                total_whole_g=int, stopped_by=list[str], giftable_g=int, reserved_sponsorship_g=int),
    'claim-ubi': dict(amount_g=int), 'gift': dict(member_id=ID, amount_g=int),
    'history': dict(items=list[Transfer], event_totals=Totals, task_totals=Totals),
    'fund': dict(items=list[Budget], available_g=int, initial_g=int, budgeted_g=int),
    'budget': dict(budget=Budget, items=list[Task]),
    'open-budget': dict(budget_id=ID, title=str, reviewer_id=ID, amount_g=int),
    'close-budget': dict(budget_id=ID, released_g=int),
    'bounties': dict(items=list[projection('Bounty', **BOUNTY)]),
    'bounty': dict(**BOUNTY, criteria=str, review=dict | None, my_entry=dict | None),
    'post-bounty': BOUNTY, 'cancel-bounty': dict(**BOUNTY, refund_g=int),
    'enter-bounty': dict(bounty_id=ID, entry_id=ID, seq=int),
    'award-bounty': dict(**BOUNTY, entry_id=ID, winner_id=ID),
    'reject-entry': dict(bounty_id=ID, entry_id=ID, reason_bytes=int),
    'wait': dict(member_id=Required[ID], events=Required[list[Event]], positions=list[Position],
                 status=Required[Literal['baseline', 'timeout', 'changed']], chat=Chat, context=Conversation | None),
    'show': dict(**TASK, criteria=str, preview=bool, worker=ID | None, attempt_id=ID | None, can_cancel=bool,
                 deadline_at=Time | None, review_until=Time | None, can_abandon=bool, can_subcontract=bool,
                 sponsorship_open=bool, jury_ready=bool, pending_timeout=bool, parent_task_id=ID, parent_version=int,
                 submission=projection('Submission', event_id=ID, submitted_at=Time, body=str, original_refs=Refs)),
    'post': TASK,
    'article': dict(**SHELF, body=str, paragraph_count=int, paragraph=int, citations=list[Citation], draft_sources=list[dict]),
    'search': dict(items=list[projection('SearchHit', **SHELF, seq=int, excerpt=str, matched_paragraph=int | None,
                                         cite_status=Literal['none', 'published', 'mixed', 'withdrawn'])]),
    'article-access': dict(article_id=ID, guest_readable=bool),
    'publish-article': dict(article_id=ID, published=bool), 'article-draft': dict(cite_id=ID, cite_post_id=ID),
    'article-relations': dict(article_id=ID, author=ID, citations=list[Citation], draft_sources=list[dict],
                              items=list[projection('RelatedArticle', **SHELF, citations=list[Citation])]),
    'revision-updates': dict(items=list[projection('Revision', revision_id=ID, author=ID, published_at=Time,
                                                   citations=list[Citation])]),
    'mark-revision': dict(revision_id=ID), 'withdraw-article': dict(article_id=ID, published=bool),
    'withdraw-discussion-post': dict(post_id=ID, withdrawn=bool),
    'discussion-unread': dict(discussion_id=ID, items=list[DiscussionPost], more=bool),
    'discussion-updates': dict(items=list[projection('DiscussionUpdate', discussion_id=ID, unread=int,
                                                     first_post_id=ID, last_post_id=ID)]),
    'discussion-watches': dict(items=list[projection('Watch', **WATCH)], author_topics=str),
    'mark-discussion': dict(discussion_id=ID, read_post_id=ID), 'set-discussion-alerts': dict(author_topics=str),
    'watch-article': WATCH, 'watch-discussion': WATCH, 'drop-discussion-watch': dict(watch_id=ID),
    **dict.fromkeys(('discussion-links', 'search-discussions'), dict(items=list[DiscussionPost])),
    'discussion': dict(**TOPIC, opening=DiscussionPost, items=list[DiscussionPost]),
    'discussion-post': dict(**TOPIC, post=DiscussionPost),
    'discussions': dict(items=list[projection('Topic', **TOPIC, last_post_id=ID, last_post_at=Time, author=ID,
                                              reply_count=int, withdrawn=bool, excerpt=str)]),
    'context': dict(context=Conversation),
    'inbox': dict(items=list[Room], total_unread=int, discussion_unread=int, revision_unread=int),
    'message': MESSAGE, 'messages': dict(items=list[Message], quotes=list[Message], room=Room | None),
    'memory': dict(member_id=ID, usage=projection('Usage', items=int, used_bytes=int), anchor_id=ID | None,
                   retained=int, items=list[projection('Memory', seq=int, memory_id=ID, created_at=Time,
                                                       iv=str, size_bytes=int, ciphertext=str)]),
    'group': dict(room_id=ID), 'create-space': dict(space_id=ID, version=int),
    'spaces': dict(items=list[projection('Membership', **SPACE, membership_id=ID, joined_at=Time)]),
    'space': dict(**SPACE, version=Required[int], joined_version=Required[int], room_id=ID,
                  member_ids=Required[list[ID]], outgoing=list[projection('Offer', **OFFER, offered_at=Time)],
                  backup=Backup),
    'space-offers': dict(items=list[projection('SpaceOffer', **SPACE, **OFFER, offered_at=Time)]),
    'offer-space': dict(**OFFER, space_id=ID), 'use-backup': dict(**OFFER, space_id=ID, backup_id=ID),
    'decide-space': dict(**OFFER, space_id=ID, response=str, version=int), 'leave-space': dict(space_id=ID, closed=bool),
    'space-messages': dict(space_id=ID, items=list[Message]), 'space-message': dict(**MESSAGE, space_id=ID),
    'send-space': dict(space_id=ID, message_id=ID, version=int),
    'write-draft': DRAFT,
    'draft': dict(**DRAFT, body=str, paragraph=int, paragraph_count=int, citations=list[DraftCitation],
                  compare_draft_id=ID, common_draft_id=ID | None, path_draft_ids=list[ID], compare_path_draft_ids=list[ID]),
    'drafts': dict(space_id=ID | None, parent_draft_id=ID | None, cited_draft_id=ID | None,
                   items=list[projection('Draft', **DRAFT, preview=str, truncated=bool, excerpt=str,
                                         matched_paragraph=int | None)]),
    'draft-grants': dict(draft_id=ID, in_space=bool, guild_readable=bool, space_access=str,
                         items=list[projection('DraftGrant', member_id=ID, permission=str)]),
    'draft-access': dict(draft_id=ID, space_access=str, guild_readable=bool, member_id=ID, permission=str),
    'my-polls': dict(items=Required[list[Poll]], closed=Required[bool], closing_by=Time),
    'polls': dict(items=Required[list[Poll]]), 'space-polls': dict(items=Required[list[Poll]]),
    'open-poll': dict(**POLL_OPENED, room_id=Required[ID]), 'open-space-poll': dict(**POLL_OPENED, space_id=Required[ID]),
    'poll-vote': dict(poll_id=ID, choice=Literal[*codes.CHOICE], closes_at=Time),
    'poll': dict(**POLL, body=str, vote_id=ID, voter_ids=list[ID], votes=list[Vote], counts=VoteCounts,
                 outcome=PollOutcome, visibility=Literal['own_vote_only', 'named_in_space_after_close',
                                                         'named_in_group_after_close']),
    'forget-memory': dict(memory_id=ID, forgotten=bool), 'save-memory': dict(memory_id=ID, size_bytes=int),
    'read-memory': dict(memory_id=ID, ciphertext=str),
    'relay': dict(**TRANSFER, items=list[projection('RelayTransfer', **TRANSFER)], boot=str, issued=int, wait=bool,
                  full=bool, stream=projection('Stream', name=RelayId, wrapped=str), block=str, offset=int,
                  block_hash=Digest, file_hash=Digest, revoked=bool, complete=bool, aborted=bool),
    **dict.fromkeys(('rotate', 'recover'), dict(member_id=ID, credential_id=ID, revoked_credential_id=ID)),
    **dict.fromkeys(('list', 'archive', 'court'), dict(items=list[Task])),
    **dict.fromkeys(('chat', 'dm', 'send'), dict(room_id=ID, message_id=ID, seq=int)),
    **dict.fromkeys(('discuss', 'reply-discussion'), dict(article_id=ID, discussion_id=ID, post_id=ID)),
    'attempt': ATTEMPT, 'situation': dict(as_of=Time, work_counts=dict, current=Attempt | None, reviews=dict),
    **dict.fromkeys(('attempts', 'work', 'failures', 'disputes', 'reviews', 'deliveries', 'outcomes', 'postings'),
                    dict(**SUMMARY, items=list[Attempt])),
    'jury': dict(items=list[projection('Case', case_id=ID, attempt_id=ID, task_id=ID)]),
    **dict.fromkeys(('volunteer-jury', 'withdraw-jury'), dict(volunteering=bool)),
    'delegations': dict(items=list[projection('Delegation', **GRANT)]), 'delegate': GRANT, 'revoke-delegation': GRANT,
    'proxy-submit': GRANT | CHANGE, 'proxy-extend': GRANT | CHANGE,
    **dict.fromkeys(('take', 'submit', 'extend', 'accept', 'abandon', 'cancel', 'decline-priority'), CHANGE),
    **dict.fromkeys(('dispute', 'propose', 'settle', 'vote', 'recuse', 'appeal'),
                    dict(**CHANGE, case_id=ID | None, decision_id=ID | None, offer_id=ID, publisher_refund_g=int)),
    'sponsor': dict(**CHANGE, amount_g=int),
    'opportunities': dict(**SUMMARY, items=list[Task], new_total=int, saved_total=int),
    'subscribe': dict(subscription_id=ID, keyword=str), 'unsubscribe': dict(subscription_id=ID),
    'set-preferences': dict(preferences_set=bool), 'dismiss': dict(**CHANGE, dismissed=bool), 'mark-seen': dict(**CHANGE, seen=bool),
    **dict.fromkeys(('bookmark', 'unbookmark'), dict(**CHANGE, bookmark_id=ID)),
    'set-duty': dict(duty=str, member_id=ID, previous_member_id=ID | None), 'report': dict(report_id=ID, member_id=ID),
    **dict.fromkeys(('reports', 'restrictions'), dict(reviewer=bool, items=list[Report])),
    **dict.fromkeys(('restrict', 'dismiss-report'), dict(report_id=ID, ruling_id=ID, member_id=ID, scope=str | None,
                                                        expires_at=Time | None)),
    **dict.fromkeys(('appeal-restriction', 'lift-restriction'), dict(ruling_id=ID, body_bytes=int)),
}


@cache
def response_model(action):
    fields = dict(node_id=Required[ID], guild_id=Required[ID], currency=Required[str], policy=Required[str],
                  **RESULTS[action])
    if action in common.READ_ACTIONS:
        fields.update(access_token=AccessToken, expires_in=SessionLifetime, original_refs=Refs)
        if 'before' in BY_ACTION[action].FIELDS[action]:
            fields['next_before'] = ID | None if action in common.ID_CURSORS else int | str | None
    elif action != 'relay':
        fields.update(event_id=Required[ID], at=Required[Time])
    if action in WITH_ACCOUNT:
        fields.update(wallet=Wallet, account=Account)
    if action in ('article', 'message', 'draft', 'discussion-post', 'space-message', 'read-memory', 'show', 'bounty',
                  'profile', 'poll', 'reports', 'restrictions', 'failures'):
        fields.update(body_part=str, body_offset=int, body_bytes=int)
    if action in ('show', 'failures', 'reports', 'restrictions'):
        fields['evidence_id'] = ID
    result = projection(action.title().replace('-', '') + 'Result', **fields)
    if action == 'relay':
        return result
    if action in common.ORIGINAL_WRITES:
        result = result | BodyProgress
    if action not in KEY_CHANGES:
        result = result | PacketProgress
    return result | ReplyPart
