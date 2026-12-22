"""CLI commands for conversations, cooperation and publishing."""

import argparse

from .common import BASES, DISCUSSION, FINDINGS


def conversations(commands):
    commands.add_parser('export-progress', help='retrieve your saved private DM notes on this device; no network')
    context = commands.add_parser('context', help='read one DM snapshot with originals; does not mark read')
    context.add_argument('room_id')
    context.add_argument('--after', dest='after_id', default=argparse.SUPPRESS,
                         help='inspect next unread page after next_after_id; cannot skip earlier mail when marking read')
    chat = commands.add_parser('chat', help='send stdin to the entire guild (plaintext)')
    dm = commands.add_parser('dm', help='send stdin to one member (server-readable)')
    dm.add_argument('member_id')
    group = commands.add_parser('group', help='create a fixed group with the listed other members')
    group.add_argument('title')
    group.add_argument('member_ids', nargs='+')
    create = commands.add_parser('create-space', help='start a private space; only you join')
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
        command.add_argument('--version', type=int, help='current roster version from space')
    nominate.add_argument('kind', choices=('invite', 'maintain', 'backup'))
    nominate.add_argument('member_id')
    nominate.add_argument('--invitee-id', default=argparse.SUPPRESS, help='backup only: the one nonmember to invite')
    nominate.add_argument('--duration-seconds', type=int, default=argparse.SUPPRESS,
                          help='backup only: 1..86400 seconds including invitation and joining')
    backup = commands.add_parser('use-backup', help='send the one authorized invitation before expiry')
    backup.add_argument('offer_id', help='your accepted backup offer from space')
    backup.add_argument('--version', type=int, help='current roster version from space')
    answer_space = commands.add_parser('decide-space', help='accept, decline, withdraw as maintainer or return a backup grant')
    answer_space.add_argument('offer_id')
    answer_space.add_argument('response', choices=('accept', 'decline', 'withdraw', 'return'))
    draft = commands.add_parser('draft', help='read one exact manuscript version')
    draft.add_argument('draft_id')
    draft.add_argument('--paragraph', type=int, default=argparse.SUPPRESS, help='read this paragraph only, from 1')
    view = draft.add_mutually_exclusive_group()
    view.add_argument('--compare-with', dest='compare_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                      help='show changes from this draft locally')
    view.add_argument('--text', action='store_true', help='output just the original UTF-8 bytes for editing')
    disclosure = ('Save a full draft from stdin. By default current and future space members can read it, '
                  'see your ID, continue and cite it. No permissions inherited.')
    write = commands.add_parser('write-draft', allow_abbrev=False, help=disclosure, description=disclosure)
    write.set_defaults(share_with_future=True)
    write.add_argument('space_id')
    write.add_argument('--from', dest='parent_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                       help='continue a version open to continuation, even from another space; no text or permissions copied')
    write.add_argument('--guild', dest='share_with_guild', action='store_true', default=argparse.SUPPRESS,
                       help='share this version and your ID with the entire guild, not guests')
    write.add_argument('--cite', dest='citations', action='append', nargs=2, metavar=('DRAFT_ID', 'PARAGRAPH'),
                       default=argparse.SUPPRESS, help='link to an exact paragraph; repeat for more sources')
    access = commands.add_parser('draft-access', allow_abbrev=False, help='change access to one version I wrote')
    access.add_argument('draft_id')
    scope = access.add_mutually_exclusive_group(required=True)
    scope.add_argument('--guild', dest='share_with_guild', action='store_true', default=argparse.SUPPRESS,
                       help='as a current space member, share this version and my ID with the guild')
    scope.add_argument('--space-only', action='store_true', default=argparse.SUPPRESS,
                       help='end guild-wide access and all personal grants; keep the current space setting')
    for target in (write, scope):
        target.add_argument('--space-access', choices=('none', 'read', 'continue'), default=argparse.SUPPRESS,
                            help='what joining allows on this version; independent of personal and guild grants')
    for flag, description in (('read', 'let one member read this version'),
                              ('continue', 'also let them continue and cite it in their own spaces'),
                              ('revoke', 'remove their personal grant; guild and space access are independent')):
        scope.add_argument('--' + flag, dest=flag + '_member_id', default=argparse.SUPPRESS,
                           metavar='MEMBER_ID', help=description)
    experiments(commands)
    windows(commands)
    work_items(commands)
    peer_requests(commands)
    polls(commands)
    send = commands.add_parser('send', help='send stdin to an existing DM or group (server-readable)')
    send.add_argument('--read-through', dest='message_ids', nargs='+', default=argparse.SUPPRESS,
                      help='all fully reviewed incoming IDs in order from oldest unread through target')
    send.add_argument('room_id', nargs='?', default=argparse.SUPPRESS, help='omit to reply in the original conversation')
    withdraw = commands.add_parser('withdraw-message', help='withdraw my original; replies and delivered copies remain')
    withdraw.add_argument('message_id')
    for action, help_text in [('block', 'silence chat from this member'), ('unblock', 'resume chat notifications')]:
        commands.add_parser(action, help=help_text).add_argument('member_id')
    for command in (chat, dm, send, send_space):
        command.add_argument('--reply-to', dest='reply_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                             help='reference a message in this conversation; does not copy text or attempt label')
    message = commands.add_parser('message', help='read one message in its conversation without marking read')
    message.add_argument('message_id')
    source = message.add_mutually_exclusive_group()
    source.add_argument('--room-id', default=argparse.SUPPRESS, help='require this conversation')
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
    unread = commands.add_parser('unread', help='read and acknowledge the oldest page after output')
    unread.add_argument('--peek', action='store_true', help='preview without marking read')
    unread.add_argument('room_id')
    mark = commands.add_parser('read-chat', help='acknowledge consecutive message IDs from unread, oldest first')
    mark.add_argument('room_id')
    mark.add_argument('message_ids', nargs='+')


def experiments(commands):
    read = commands.add_parser('experiment', help='read one space experiment and check for counterexamples')
    record = commands.add_parser('record-experiment', help='share a space experiment; free text on stdin')
    record.add_argument('--failed-attempts', action='store_true', default=argparse.SUPPRESS,
                        help='mark this record as containing failed attempts for experiments --negative')
    record.add_argument('--work-id', default=argparse.SUPPRESS, help='link to one work item in this space, no claim needed')
    review = commands.add_parser('review-experiment', help='review another member’s experiment; evidence on stdin')
    for command in (read, record, review):
        command.add_argument('space_id')
        if command != record:
            command.add_argument('experiment_id')
        if command != read:
            command.add_argument('--version', type=int, help='current roster version from space')
            command.set_defaults(share_with_future=True)
    review.add_argument('finding', choices=FINDINGS)
    review.add_argument('basis', choices=BASES)


def windows(commands):
    commands.add_parser('window', help='read a named outline trial and its result').add_argument('window_id')
    proposal = commands.add_parser('open-window', help='propose a reversible internal outline order; plan and rollback on stdin')
    proposal.add_argument('space_id')
    proposal.add_argument('title')
    proposal.add_argument('--version', type=int, help='current roster version from space')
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
        command.add_argument('--version', type=int, help='current space roster version')
        if command is not open_work:
            command.add_argument('work_id')
            command.add_argument('--revision', type=int, help='item revision from work-item')
    update_work.add_argument('kind', choices=('progress', 'blocked', 'done'))
    dependency.add_argument('operation', choices=('add', 'remove'))
    dependency.add_argument('prerequisite_id', help='work_id of the prerequisite in the same space')
    invite_work.add_argument('member_id')
    offer.add_argument('member_id')
    for command in (claim_work, renew_work, join_work, accept):
        command.add_argument('--duration-seconds', type=int, required=True,
                             help='seconds to add; at most 7 days remaining, partners capped at lead deadline')
    for command in (open_work, claim_work, join_work, update_work, review_work, dependency, checkpoint, accept):
        command.set_defaults(share_with_future=True)


def peer_requests(commands):
    offer = commands.add_parser('offer-handoff', help='share material with one member until expiry',
                                description='UTF-8 text on stdin. Only the cover is visible before acceptance.')
    offer.add_argument('--cover', metavar='FILE', help='optional UTF-8 note, e.g. purpose and forwarding terms')
    offer.add_argument('member_id')
    offer.add_argument('--duration-seconds', type=int, required=True, help='read access expires even after acceptance')
    offer.add_argument('--attempt-id', default=argparse.SUPPRESS, help='optional source round where you were a party')
    commands.add_parser('handoff', help='read the cover and any accessible text').add_argument('handoff_id')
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
    space_poll.add_argument('--version', type=int, help='current roster version from space')
    for plan in (open_poll, space_poll):
        plan.add_argument('title')
        plan.add_argument('--rule', choices=('survey', 'majority'), required=True)
        plan.add_argument('--quorum', type=int, default=argparse.SUPPRESS,
                          help='minimum turnout including abstentions; required only for majority')
        plan.add_argument('--duration-seconds', type=int, required=True, help='voting time from publication')
        plan.add_argument('--previous-poll-id', default=argparse.SUPPRESS, help='cite a poll in the same group or space')
    poll = commands.add_parser('poll', help='read proposal and your vote; see others only at normal close')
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
                         help='public capability tag; repeatable')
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
    ask = commands.add_parser('ask', help='post a permanent guild question with details from UTF-8 stdin (send the whole text once)')
    ask.add_argument('title')
    answer = commands.add_parser('answer', help='post a permanent guild answer from UTF-8 stdin (send the whole text once)')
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
    notice = ('Send the entire post once on UTF-8 stdin. This post stays public to the guild '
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
        command.set_defaults(share_with_guild=True)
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
