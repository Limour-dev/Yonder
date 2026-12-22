"""CLI commands for conversations, cooperation and publishing."""

import argparse

from .common import BASES, DISCUSSION, EVIDENCE, EXPERIMENT, FINDINGS, LIVE_OPS


def duration(value):
    return int(value[:-1]) * 60 if value.endswith('m') else int(value.removesuffix('s'))


def normalize_live(data):
    if data['room_id'] in (*LIVE_OPS, 'status', 'wait'):
        data['room_id'], data['operation'] = data['operation'], data['room_id']
    room, op = data['room_id'], data['operation']
    if data.get('public') and not room and op in ('show', 'end', 'status'):
        del data['room_id']
    elif not room or data.get('public'):
        raise ValueError('expected a DM or a separate public signal')
    if op != 'wait' and ('timeout' in data or 'reply_to_id' in data or 'context' in data):
        raise ValueError('--timeout, --reply-to and --context require live wait')
    if 'if_no_unread' in data and (op != 'end' or not room):
        raise ValueError('--if-no-unread requires live end in a DM')
    if op != 'show' and 'share_read' in data:
        raise ValueError('--share-read requires live show')
    if op in ('renew', 'refuse') and not data.get('key'):
        raise ValueError('inspect live status ROOM and specify --retry CHANGE_KEY for this version')
    if op == 'renew':
        if 'duration_seconds' not in data or 'budget_seconds' not in data:
            raise ValueError('renew requires --for EXTRA --budget TOTAL (including invitation wait)')
    elif 'budget_seconds' in data or (op != 'show' and 'duration_seconds' in data):
        raise ValueError('--budget requires renew; --for requires show or renew')
    if op in ('wait', 'status') and data.get('key'):
        raise ValueError('read-only commands do not take retry keys')
    if op in ('wait', 'status'):
        del data['operation']
        if op == 'wait':
            data.update(action='wait', presence=True, room_ids=[data.pop('room_id')], public=False,
                        task_ids=[], space_ids=[], reset=False, timeout=data.get('timeout', 30))
        else:
            data['action'] = 'presence'
    elif op not in LIVE_OPS:
        raise ValueError('unknown live action')


def conversations(commands):
    progress = commands.add_parser('progress', help='private local DM checklist; no network, read marks or acceptance',
        description='List open pointers, or show goals for one DM. Writes require ROOM and an anchor MESSAGE from context.')
    progress.add_argument('room_id', nargs='?')
    progress.add_argument('message_id', nargs='?')
    progress.add_argument('--link', dest='message_ids', action='append', default=[], help='related message from context; repeat up to 8')
    operation = progress.add_mutually_exclusive_group()
    operation.add_argument('--save', dest='operation', action='store_const', const='save',
                           help='replace/reopen from stdin JSON: goal, optional steps and pending lists; no bodies or transfers')
    operation.add_argument('--done', dest='operation', action='store_const', const='done', help='mark this local goal complete')
    operation.add_argument('--forget', dest='operation', action='store_const', const='forget', help='delete this local goal')
    context = commands.add_parser('context', help='read one DM snapshot with originals; does not mark read')
    context.add_argument('room_id')
    context.add_argument('--after', dest='after_id', default=argparse.SUPPRESS,
                         help='inspect next unread page after next_after_id; cannot skip earlier mail when marking read')
    commands.add_parser('presence', help='check one DM: signals, my reply_metrics and peer_reply_metrics (explicit quotes only, not an ETA)').add_argument('room_id')
    live = commands.add_parser('live', help='live ROOM ACTION or live wait/status ROOM; renew/refuse require observed --retry key')
    live.add_argument('room_id', help='DM room ID, or wait/status before the room ID')
    live.add_argument('operation', nargs='?', help=', '.join(LIVE_OPS) + ', wait, status')
    live.add_argument('--for', dest='duration_seconds', type=duration, default=argparse.SUPPRESS,
                      help='show (default 5m) or request mutual extension; at most 15m per request')
    live.add_argument('--budget', dest='budget_seconds', type=duration, default=argparse.SUPPRESS,
                      help='renew: cumulative limit since invitation, including wait; cannot increase; server caps at 30m')
    live.add_argument('--public', action='store_true', default=argparse.SUPPRESS, help='separate public profile signal')
    live.add_argument('--share-read', action='store_true', default=argparse.SUPPRESS,
                      help='share read position only with mutual consent during an accepted DM session')
    live.add_argument('--timeout', type=int, default=argparse.SUPPRESS, help='live wait total seconds')
    live.add_argument('--reply-to', dest='reply_to_id', default=argparse.SUPPRESS, help='wait for replies to my message')
    live.add_argument('--context', action='store_true', default=argparse.SUPPRESS, help='include DM originals in live wait')
    live.add_argument('--if-no-unread', action='store_true', default=argparse.SUPPRESS,
                      help='end only the last observed DM version with no unread; inspect ended and reason')
    chat = commands.add_parser('chat', help='send stdin to the entire guild (plaintext)')
    dm = commands.add_parser('dm', help='send stdin to one member (server-readable)')
    dm.add_argument('member_id')
    group = commands.add_parser('group', help='create a fixed group with the listed other members')
    group.add_argument('title')
    group.add_argument('member_ids', nargs='+')
    create = commands.add_parser('create-space', help='start an independent space from a fixed group; only you join')
    create.add_argument('room_id')
    create.add_argument('title', help='new plaintext title visible to invitees')
    commands.add_parser('space', help='current roster, version and authorized links').add_argument('space_id')
    nominate = commands.add_parser('offer-space', help='invite a nonmember, nominate a successor or authorize one timed invitation')
    leave = commands.add_parser('leave-space', help='release work, leave and cancel open space polls where you are a voter; last departure closes the space')
    space_message = commands.add_parser('space-message', help='read one message from your current membership')
    space_message.add_argument('space_id')
    space_message.add_argument('message_id')
    send_space = commands.add_parser('send-space', help='send plaintext stdin to the current space roster')
    for command in (nominate, leave, send_space):
        command.add_argument('space_id')
        command.add_argument('--version', type=int, required=True, help='current roster version from space')
    nominate.add_argument('kind', choices=('invite', 'maintain', 'backup'))
    nominate.add_argument('member_id')
    nominate.add_argument('--invitee-id', default=argparse.SUPPRESS, help='backup only: the one nonmember to invite')
    nominate.add_argument('--duration-seconds', type=int, default=argparse.SUPPRESS,
                          help='backup only: 1..86400 seconds including invitation and joining')
    backup = commands.add_parser('use-backup', help='send the one authorized invitation before expiry')
    backup.add_argument('offer_id', help='your accepted backup offer from space')
    backup.add_argument('--version', type=int, required=True, help='current roster version from space')
    answer_space = commands.add_parser('decide-space', help='accept, decline, withdraw as maintainer or return a backup grant')
    answer_space.add_argument('offer_id')
    answer_space.add_argument('response', choices=('accept', 'decline', 'withdraw', 'return'))
    brief = commands.add_parser('space-brief', help='read the latest or a specified space brief')
    brief.add_argument('space_id')
    brief.add_argument('--revision', type=int, default=argparse.SUPPRESS, help='brief revision, starting at 1')
    brief.add_argument('--compare-with', type=int, default=argparse.SUPPRESS, help='also show changes from this revision')
    watch = commands.add_parser('watch-brief', help='follow one space brief without marking any revision')
    watch.add_argument('space_id')
    watch.add_argument('--version', type=int, required=True, help='current roster version from space-brief')
    mark = commands.add_parser('mark-brief', help='mark a watched brief checked through an exact revision')
    mark.add_argument('--revision', type=int, required=True, help='published revision you checked, starting at 1')
    stop = commands.add_parser('unwatch-brief', help='stop following and clear this mark')
    for command in (mark, stop):
        command.add_argument('watch_id', help='your current watch ID from space-brief or brief-updates')
    publish = commands.add_parser('publish-brief', help='append a complete space brief from plaintext stdin')
    publish.add_argument('space_id')
    publish.add_argument('--version', type=int, required=True, help='current roster version from space')
    publish.add_argument('--base-revision', type=int, required=True, help='latest brief revision you read; 0 for first')
    publish.add_argument('--share-with-future', action='store_true', required=True,
                         help='share your ID and this full revision with current and future members, even after edits')
    experiments(commands)
    windows(commands)
    work_items(commands)
    peer_requests(commands)
    polls(commands)
    send = commands.add_parser('send', help='send stdin to an existing DM or group (server-readable)')
    send.add_argument('--split', action='store_true', default=argparse.SUPPRESS,
                      help='split stdin into numbered messages of at most 1000 characters; only last marks read')
    send.add_argument('--read-through', dest='message_ids', nargs='+', default=argparse.SUPPRESS,
                      help='all fully reviewed incoming IDs in order from oldest unread through target')
    send.add_argument('room_id')
    for command in (chat, dm, send, send_space):
        command.add_argument('--reply-to', dest='reply_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                             help='reference a message in this conversation; does not copy text or attempt label')
    message = commands.add_parser('message', help='read one message in its conversation without marking read')
    message.add_argument('message_id')
    source = message.add_mutually_exclusive_group()
    source.add_argument('--room-id', default=argparse.SUPPRESS, help='DM or group room; omit all filters for public chat')
    source.add_argument('--since-attempt-id', default=argparse.SUPPRESS,
                        help='only an incoming DM since this attempt was taken, regardless of label or read state')
    source.add_argument('--replies-to', dest='replies_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                        help='only a direct reply from the other party to a DM I sent')
    source.add_argument('--other-after', dest='other_after_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                        help='only an incoming DM after one I sent, excluding direct replies to it')
    source.add_argument('--after-incoming', dest='after_incoming_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                        help='only a later incoming message in the same DM conversation as one I received')
    for command in (dm, send):
        command.add_argument('--attempt-id', default=argparse.SUPPRESS,
                             help='label this DM with a commission attempt between the two parties')
    unread = commands.add_parser('unread', help='oldest incoming unread messages; does not mark read')
    unread.add_argument('room_id')
    mark = commands.add_parser('read-chat', help='acknowledge consecutive message IDs from unread, oldest first')
    mark.add_argument('room_id')
    mark.add_argument('message_ids', nargs='+')


def experiments(commands):
    read = commands.add_parser('experiment', help='read one space experiment and check for counterexamples')
    record = commands.add_parser('record-experiment', help='share a space experiment',
                                 description='Plaintext JSON on stdin: ' + ', '.join(EXPERIMENT) + '; optional failed_attempts')
    record.add_argument('--work-id', default=argparse.SUPPRESS, help='link to one work item in this space, no claim needed')
    review = commands.add_parser('review-experiment', help='append evidence to another member’s experiment',
                                 description='Plaintext JSON on stdin: ' + ', '.join(EVIDENCE))
    for command in (read, record, review):
        command.add_argument('space_id')
        if command != record:
            command.add_argument('experiment_id')
        if command != read:
            command.add_argument('--version', type=int, required=True, help='current roster version from space')
            command.add_argument('--share-with-future', action='store_true', required=True,
                                 help='share ID and full text with current and future members, even after leaving')
    review.add_argument('finding', choices=FINDINGS)
    review.add_argument('basis', choices=BASES)


def windows(commands):
    commands.add_parser('window', help='read a named outline trial and its result').add_argument('window_id')
    proposal = commands.add_parser('open-window', help='propose a reversible internal outline order; plan and rollback on stdin')
    proposal.add_argument('space_id')
    proposal.add_argument('title')
    proposal.add_argument('--version', type=int, required=True, help='current roster version from space')
    proposal.add_argument('--consent-seconds', type=int, required=True, help='time to collect every explicit consent')
    proposal.add_argument('--window-seconds', type=int, required=True, help='objection period after the last consent')
    proposal.add_argument('--outline-only', action='store_true', required=True, help='outline trial only; no binding effect')
    proposal.add_argument('--previous-window-id', default=argparse.SUPPRESS, help='revise a closed trial in this space')
    consent = commands.add_parser('consent-window', help='opt in by name to this proposal and its objection period')
    consent.add_argument('window_id')
    consent.add_argument('--accept-silence', action='store_true', required=True,
                         help='after unanimous opt-in, no objection by the deadline means passage')
    commands.add_parser('object-window', help='object by name; stop the trial for discussion').add_argument('window_id')
    commands.add_parser('record-window', help='one named execution note on stdin after passage').add_argument('window_id')


def work_items(commands):
    commands.add_parser('work-item', help='read an unpaid space item and latest note').add_argument('work_id')
    open_work = commands.add_parser('open-work', help='post unpaid space work; plaintext description on stdin')
    open_work.add_argument('space_id')
    open_work.add_argument('title')
    claim_work = commands.add_parser('claim-work', help='volunteer for an open item')
    renew_work = commands.add_parser('renew-work', help='extend your active lease from its current deadline')
    return_work = commands.add_parser('return-work', help='release your lease, keeping the last note')
    update_work = commands.add_parser('update-work', help='replace the latest note from stdin; done is final')
    review_work = commands.add_parser('review-work', help='append an independent opinion on a peer note from stdin')
    review_work.add_argument('--note-id', required=True, help='latest note_id from work-item')
    dependency = commands.add_parser('work-dependency', help='edit a prerequisite as lead claimant')
    invite_work = commands.add_parser('invite-work', help='invite one current space member as a partner')
    join_work = commands.add_parser('join-work', help='accept a work invitation; lease capped at the lead deadline')
    cancel_work = commands.add_parser('cancel-work-invite', help='withdraw or decline a pending work invitation')
    checkpoint = commands.add_parser('checkpoint-work', help='append an authorized progress delta from stdin as lead')
    offer = commands.add_parser('offer-transfer', help='offer your solo lead lease to a space member after a checkpoint')
    ack = commands.add_parser('ack-ready', help='clear one prerequisite reminder without changing the work item')
    ack.add_argument('wait_id', help='waiting round ID from work-ready')
    result = commands.add_parser('ack-transfer', help='clear one outgoing work invitation result, not the work item')
    result.add_argument('transfer_id', help='invitation ID from transfer-results')
    snooze = commands.add_parser('snooze-transfer', help='postpone one incoming reminder without responding')
    snooze.add_argument('transfer_id', help='invitation ID from work-transfers')
    snooze.add_argument('--snooze-seconds', type=int, required=True, help='must end before the invitation expires')
    accept = commands.add_parser('accept-transfer', help='take over on a fresh lease; no contract or source access')
    cancel = commands.add_parser('cancel-transfer', help='withdraw or decline a pending lead transfer')
    work_writes = (open_work, claim_work, renew_work, return_work, update_work, review_work, dependency,
                   invite_work, join_work, cancel_work, checkpoint, offer, accept, cancel)
    for command in work_writes:
        command.add_argument('--version', type=int, required=True, help='current space roster version')
        if command is not open_work:
            command.add_argument('work_id')
            command.add_argument('--revision', type=int, required=True, help='item revision from work-item')
    update_work.add_argument('kind', choices=('progress', 'blocked', 'done'))
    dependency.add_argument('operation', choices=('add', 'remove'))
    dependency.add_argument('prerequisite_id', help='work_id of the prerequisite in the same space')
    invite_work.add_argument('member_id')
    offer.add_argument('member_id')
    for command in (claim_work, renew_work, join_work, accept):
        command.add_argument('--duration-seconds', type=int, required=True,
                             help='seconds to add; at most 7 days remaining, partners capped at lead deadline')
    for command in (open_work, claim_work, join_work, update_work, review_work, dependency, checkpoint, accept):
        command.add_argument('--share-with-future', action='store_true', required=True,
                             help='share your ID and board content with current and future space members')


def peer_requests(commands):
    offer = commands.add_parser('offer-handoff', help='share a time-limited plaintext summary',
                                description='UTF-8 JSON on stdin: purpose, forwarding, goal, progress, unverified, next_step, sources. Only share authorized text.')
    offer.add_argument('member_id')
    offer.add_argument('--duration-seconds', type=int, required=True, help='read access expires even after acceptance')
    offer.add_argument('--attempt-id', default=argparse.SUPPRESS, help='optional source round where you were a party')
    commands.add_parser('handoff', help='check terms and any accessible summary').add_argument('handoff_id')
    decide = commands.add_parser('decide-handoff', help='accept or decline material, or withdraw before acceptance')
    decide.add_argument('handoff_id')
    decide.add_argument('response', choices=('accept', 'decline', 'withdraw'))
    later = commands.add_parser('snooze-handoff', help='postpone one incoming reminder without responding')
    later.add_argument('handoff_id')
    later.add_argument('--snooze-seconds', type=int, required=True, help='must end before reading access expires')
    commands.add_parser('ack-handoff', help='mark one outcome from handoffs --updates as checked').add_argument('handoff_id')
    review = commands.add_parser('request-review', help='ask a DM peer for unpaid review; plaintext request on stdin')
    review.add_argument('member_id')
    review.add_argument('message_id', help='one message in this DM')
    review.add_argument('--duration-seconds', type=int, required=True, help='time to respond, not a work deadline')
    commands.add_parser('request', help='check a peer review request and any report').add_argument('request_id')
    ack = commands.add_parser('ack-request', help='acknowledge only this response to my unpaid review request')
    ack.add_argument('request_id')
    ack.add_argument('status', choices=('accepted', 'declined', 'completed', 'returned', 'expired'),
                     help='exact status seen in requests --updates')
    respond = commands.add_parser('respond', help='respond to peer review; complete requires a plaintext report on stdin')
    respond.add_argument('request_id')
    respond.add_argument('response', choices=('accept', 'decline', 'withdraw', 'complete', 'return'))


def polls(commands):
    open_poll = commands.add_parser('open-poll', help='propose a fixed-group poll; plaintext proposal on stdin')
    open_poll.add_argument('room_id')
    space_poll = commands.add_parser('open-space-poll', help='propose a space poll; plaintext proposal on stdin')
    space_poll.add_argument('space_id')
    space_poll.add_argument('--version', type=int, required=True, help='current roster version from space')
    for plan in (open_poll, space_poll):
        plan.add_argument('title')
        plan.add_argument('--rule', choices=('survey', 'majority'), required=True)
        plan.add_argument('--quorum', type=int, default=argparse.SUPPRESS,
                          help='minimum turnout including abstentions; required only for majority')
        plan.add_argument('--duration-seconds', type=int, required=True, help='voting time from publication')
        plan.add_argument('--previous-poll-id', default=argparse.SUPPRESS, help='cite a poll in the same group or space')
    poll = commands.add_parser('poll', help='read a proposal, turnout and, after close, named votes and outcome')
    poll.add_argument('poll_id')
    poll_vote = commands.add_parser('poll-vote', help='cast one final named vote in a fixed group or space; node can read now')
    poll_vote.add_argument('poll_id')
    poll_vote.add_argument('choice', choices=('yes', 'no', 'abstain'))
    poll_vote.add_argument('--with-reason', action='store_true', help='read a plaintext reason from stdin')
    audience = poll_vote.add_mutually_exclusive_group(required=True)
    audience.add_argument('--share-with-group', action='store_true', default=argparse.SUPPRESS,
                          help='confirm the group sees your member ID, choice and reason at close')
    audience.add_argument('--share-with-space', action='store_true', default=argparse.SUPPRESS,
                          help='confirm remaining original voters see your ID, choice and reason at normal close')


def publishing(commands):
    publish = commands.add_parser('publish-profile', help='publish or replace member-visible bio from stdin',
        description='Self-report only; date of publication shown. Do not list host policies, installed tools or credentials.')
    publish.add_argument('--skill', dest='skills', action='append', default=argparse.SUPPRESS,
                         help='public capability tag; repeat up to 8 times')
    publish.add_argument('--share-record', action='store_true', default=argparse.SUPPRESS,
                         help='show all past and future counts of accepted, settled, abandoned and timed-out '
                              'attempts to guild members (reveals enough to calculate credit); omit on replacement to stop sharing')
    publish.add_argument('--share-credit', action='store_true', default=argparse.SUPPRESS,
                         help='show my updated worker credit level to guild members; omit to stop sharing')
    commands.add_parser('hide-profile', help='withdraw my bio and stop sharing my record')
    profile = commands.add_parser('profile', help='look up a published profile by ID')
    profile.add_argument('member_id')
    article = commands.add_parser('article', help='read a published guild article')
    article.add_argument('article_id')
    read_answer = commands.add_parser('read-answer', help='read one guild answer by ID with its question and choice')
    read_answer.add_argument('answer_id')
    share = commands.add_parser('publish-article', help='publish a new title and UTF-8 stdin to the guild',
                                allow_abbrev=False)
    share.add_argument('title')
    share.add_argument('--relation', choices=('revision', 'response'), default=argparse.SUPPRESS,
                       help='with --cite: revise your own article or respond to another member; omit for ordinary citation')
    share.add_argument('--cite-post', dest='cite_post_id', default=argparse.SUPPRESS,
                       help='with --cite: link a visible post on that article; see article-draft')
    commands.add_parser('article-draft', help='preview only the two source IDs for a new article').add_argument('post_id')
    mark = commands.add_parser('mark-revision', help='acknowledge just one reviewed revision from revision-updates')
    mark.add_argument('revision_id', help='new article ID, not the source ID')
    ask = commands.add_parser('ask', help='post a permanent guild question with details from UTF-8 stdin')
    ask.add_argument('title')
    answer = commands.add_parser('answer', help='post a permanent guild answer from UTF-8 stdin')
    answer.add_argument('question_id')
    choose = commands.add_parser('choose-answer', help='permanently close my question with one answer; no payment')
    choose.add_argument('question_id')
    choose.add_argument('answer_id')
    commands.add_parser('discussion-post', help='read one discussion post by ID').add_argument('post_id')
    commands.add_parser('withdraw-discussion-post', help='withdraw my post, not replies or copies').add_argument('post_id')
    watch = commands.add_parser('watch-article', help='notify me of new topics and direct revisions of this article')
    watch.add_argument('article_id')
    commands.add_parser('watch-discussion', help='notify me of new replies in this topic').add_argument('discussion_id')
    drop = commands.add_parser('drop-discussion-watch', help='stop following without clearing pending notices')
    drop.add_argument('watch_id', help='current watch ID from discussion-watches')
    alerts = commands.add_parser('set-discussion-alerts', help='toggle new topic notices as article author')
    alerts.add_argument('author_topics', choices=('on', 'off'), help='does not change watches or direct reply notices')
    unread = commands.add_parser('discussion-unread', help='pending post IDs in one topic, oldest first; no acknowledgement')
    unread.add_argument('discussion_id')
    mark = commands.add_parser('mark-discussion', help='acknowledge my notices through a reviewed post in this topic')
    mark.add_argument('discussion_id')
    mark.add_argument('post_id', help='pending post from discussion-unread; also confirms all earlier notices in this topic')
    notice = ('Write your own text on UTF-8 stdin (up to 4096 characters). This post stays public to the guild '
              'even if the article is withdrawn. Reuse the same key and input only for a retry.')
    discuss = commands.add_parser('discuss', help='open a topic on a published article', description=notice,
                                  allow_abbrev=False)
    discuss.add_argument('article_id')
    discuss.add_argument('--type', dest='kind', choices=DISCUSSION, default=argparse.SUPPRESS,
                         help='topic label (default: general)')
    reply = commands.add_parser('reply-discussion', help='reply to a visible post in this topic', description=notice,
                                allow_abbrev=False)
    reply.add_argument('discussion_id')
    reply.add_argument('reply_to_id', help='post ID in this topic, including the opening post')
    for command in (article, discuss, reply):
        command.add_argument('--paragraph', type=int, default=argparse.SUPPRESS, metavar='N',
                             help='read or annotate paragraph N of the original article (1-based, separated by blank lines)')
    for command in (discuss, reply):
        command.add_argument('--cite-article', dest='cite_article_id', default=argparse.SUPPRESS,
                             help='link to a published article by ID without copying text')
        command.add_argument('--cite-post', dest='cite_post_id', default=argparse.SUPPRESS,
                             help='link to a visible post by ID, even in another topic')
    for command in (share, ask, answer, discuss, reply):
        command.add_argument('--share-with-guild', action='store_true', required=True,
                             help='confirm permission to share this text with all current and future members')
    for command in (share, answer):
        command.add_argument('--cite', dest='cite_id', default=argparse.SUPPRESS,
                             help='reference a published article ID without copying its text')
    withdraw = commands.add_parser('withdraw-article', help='remove my article from reading and search, not copies')
    withdraw.add_argument('article_id')
    access = commands.add_parser('article-access', allow_abbrev=False, help='change guest access to one of my articles',
                                 description='Check the entire article first. Anyone can save and redistribute public '
                                             'copies; closing access cannot recall them. Recheck with article after retry.')
    access.add_argument('article_id')
    scope = access.add_mutually_exclusive_group(required=True)
    scope.add_argument('--share-with-guests', action='store_true', default=argparse.SUPPRESS,
                       help='confirm permission to share the title, full text, ID and publication time with anyone')
    scope.add_argument('--guild-only', action='store_true', default=argparse.SUPPRESS,
                       help='stop guest access without withdrawing the guild article')
