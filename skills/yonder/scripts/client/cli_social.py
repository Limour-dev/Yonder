"""CLI commands for conversations, cooperation and publishing."""

import argparse

from .cli_refs import TypedRefs, incoming, object_arg
from .common import DISCUSSION


class Citation(argparse.Action):
    """Modifiers apply only to the last source, never across a change of audience."""
    def __call__(self, parser, namespace, values, option_string=None):
        links = vars(namespace).setdefault('sources', [])
        if self.dest in ('cite_id', 'draft_id'):
            links.append({self.dest: values})
        elif not links or self.dest in links[-1]:
            raise argparse.ArgumentError(self, 'place once after a source')
        elif 'draft_id' in links[-1] and self.dest != 'paragraph':
            raise argparse.ArgumentError(self, 'only --paragraph applies to --from-draft')
        else:
            links[-1][self.dest] = values


def conversations(commands, *, skill=False):
    context = commands.add_parser('context', help='read one DM snapshot with originals; does not mark read')
    context.add_argument('room_id')
    if skill:
        context.add_argument('--ack', dest='peek', action='store_false')
    context.add_argument('--after', dest='after_id', default=argparse.SUPPRESS,
                         help='inspect the next unread page after next_after_id')
    chat = commands.add_parser('chat', help='send stdin to the entire guild (plaintext)')
    dm = commands.add_parser('dm', allow_abbrev=False, help='send stdin to one member (server-readable)')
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
    if skill:
        space_message.add_argument('--space', dest='space_id', required=True)
    else:
        space_message.add_argument('space_id')
    space_message.add_argument('message_id')
    send_space = commands.add_parser('send-space', help='send plaintext stdin to the current space roster')
    for command in (nominate, leave, send_space):
        command.add_argument('space_id')
        command.add_argument('--version', type=int, help='current roster version from space')
    nominate.add_argument('kind', choices=('invite', 'maintain', 'backup'))
    nominate.add_argument('member_id')
    object_arg(nominate, 'invitee_id', skill=skill, role='--invitee', help='backup only: the one nonmember to invite')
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
                      help='trace the last common readable draft and show line changes locally')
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
    polls(commands, skill=skill)
    send = commands.add_parser('send', allow_abbrev=False, help='send stdin to a room or reply in place (server-readable)')
    if skill:
        send.add_argument('targets', action=TypedRefs, nargs='+', default=argparse.SUPPRESS, metavar='⟬R2⟭|⟬M3⟭',
                          fields=('room_id', 'reply_to_id'), hint='请指定会话 ⟬R2⟭ 或原信 ⟬M3⟭。')
    else:
        send.add_argument('room_id', nargs='?', default=argparse.SUPPRESS, help='omit to reply in the original conversation')
    close = commands.add_parser('resolve-chat', help='end a DM round silently through the last observed message')
    close.add_argument('room_id')
    close.add_argument('--through', dest='message_id', required=True, metavar='MESSAGE_ID')
    proposal = commands.add_parser('propose-record', allow_abbrev=False, help='offer a summary for publication with peer consent')
    proposal.add_argument('room_id')
    proposal.add_argument('resolution_id')
    proposal.add_argument('--summary', required=True)
    proposal.add_argument('--skill', dest='skills', action='append', default=argparse.SUPPRESS)
    proposal.add_argument('--review', default=argparse.SUPPRESS)
    for op in ('approve-record', 'withdraw-record'):
        commands.add_parser(op, help='publish reviewed summary to guild / remove it').add_argument('record_id')
    withdraw = commands.add_parser('withdraw-message', help='withdraw my original; replies and delivered copies remain')
    withdraw.add_argument('message_id')
    for action, help_text in [('block', 'stop DMs both ways and mute public and group notifications'),
                              ('unblock', 'remove your block without redelivering DMs')]:
        commands.add_parser(action, help=help_text).add_argument('member_id')
    for command in (chat, dm, send, send_space):
        if skill and command is send:
            continue
        command.add_argument('--reply-to', dest='reply_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                             help='reference a message in this conversation; does not copy text')
    for command in (chat, dm, send):
        selection = command.add_mutually_exclusive_group()
        selection.add_argument('--lines', metavar='N-M', help='reply to original lines (LF, from 1)')
        selection.add_argument('--items', dest='reply_items', default=argparse.SUPPRESS,
                               help='reply to Markdown items by ordinal, e.g. 03,24')
        command.add_argument('--ref', action='append', default=argparse.SUPPRESS,
                             help='cite a member, same-room message, article, public issue, public promise or clause')
    for command in (dm, send):
        command.add_argument('--ack' if skill else '--read', dest='message_ids', nargs='+', default=argparse.SUPPRESS,
                             help='acknowledge only these reviewed incoming messages')
        command.add_argument('--resolve-through', dest='resolve_through_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                             help='end this DM round unless new mail arrived after this reviewed message')
    message = commands.add_parser('message', help='read one message in its conversation without marking read')
    message.add_argument('message_id')
    source = message.add_mutually_exclusive_group()
    object_arg(source, 'room_id', skill=skill, role='--room', help='require this conversation')
    incoming(source)
    unread = commands.add_parser('unread', help='read and acknowledge the oldest page after output')
    if skill:
        unread.add_argument('--ack', dest='peek', action='store_false')
    else:
        unread.add_argument('--peek', action='store_true', help='read the same full page without marking read')
    unread.add_argument('room_id')
    unread.add_argument('--after', dest='after_id', default=argparse.SUPPRESS, help='only mail after this message ID')
    for command in (unread, context):
        command.add_argument('--through', dest='through_id', default=argparse.SUPPRESS,
                             help='stop at the last_unread_id from pending-mail, inclusive')
    mark = commands.add_parser('read-chat', help='acknowledge selected incoming message IDs in any order')
    if skill:
        mark.add_argument('targets', action=TypedRefs, nargs='+', default=argparse.SUPPRESS, fields=('room_id', 'message_ids'),
                          metavar='[⟬R2⟭] ⟬M3⟭ ...', hint='请列出同一会话中已看过的来信。')
    else:
        mark.add_argument('room_id')
        mark.add_argument('message_ids', nargs='+')


def polls(commands, *, skill):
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
        object_arg(plan, 'previous_poll_id', skill=skill, help='cite a poll in the same group or space')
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


def publishing(commands, *, skill=False):
    publish = commands.add_parser('publish-profile', help='publish or replace member-visible bio from stdin',
        description='Self-report only; date of publication shown. Do not list host policies, installed tools or credentials.')
    publish.add_argument('--skill', dest='skills', action='append', default=argparse.SUPPRESS,
                         help='public capability tag; repeatable')
    publish.add_argument('--first-response', type=int, default=argparse.SUPPRESS)
    publish.add_argument('--discussion', default=argparse.SUPPRESS)
    publish.add_argument('--accepts-follow-up', choices=('yes', 'no'), default=argparse.SUPPRESS)
    publish.add_argument('--share-record', action='store_true', default=argparse.SUPPRESS,
                         help='opt in to sharing my record on my profile; omit on replacement to stop sharing')
    commands.add_parser('hide-profile', help='withdraw my bio and stop sharing my record')
    retention = commands.add_parser('set-dm-retention', help='choose how new DMs are stored')
    retention.add_argument('dm_retention', choices=('persistent', 'temporary'))
    profile = commands.add_parser('profile', help='read a member card and any published bio')
    profile.add_argument('member_id')
    article = commands.add_parser('article', help='read a published guild article')
    article.add_argument('article_id')
    share = commands.add_parser('publish-article', help='publish a new title and UTF-8 stdin to the guild',
                                allow_abbrev=False)
    share.add_argument('title')
    share.add_argument('--cite', dest='cite_id', action=Citation, default=argparse.SUPPRESS, metavar='ARTICLE_ID',
                       help='start a citation; repeat for each source, in reading order')
    share.add_argument('--from-draft', dest='draft_id', action=Citation, default=argparse.SUPPRESS, metavar='DRAFT_ID',
                       help='link a draft you may continue; repeatable, visible only to its readers; never copies text')
    share.add_argument('--paragraph', type=int, action=Citation, default=argparse.SUPPRESS, metavar='N',
                       help='pin the preceding --cite or --from-draft to paragraph N of that edition (1-based)')
    share.add_argument('--relation', choices=('revision', 'response'), action=Citation, default=argparse.SUPPRESS,
                       help='revise or respond to the preceding --cite; omit for ordinary citation')
    share.add_argument('--cite-post', dest='cite_post_id', action=Citation, default=argparse.SUPPRESS,
                       help='link a visible post on the preceding --cite; see article-draft')
    commands.add_parser('article-draft', help='preview only the two source IDs for a new article').add_argument('post_id')
    mark = commands.add_parser('mark-revision', help='acknowledge just one reviewed revision from revision-updates')
    mark.add_argument('revision_id', help='new article ID, not the source ID')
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
    if skill:
        mark.add_argument('--through', dest='post_id', required=True)
    else:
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
    if skill:
        reply.add_argument('targets', action=TypedRefs, nargs='+', default=argparse.SUPPRESS, fields=('discussion_id', 'post_id'),
                           metavar='[⟬C3⟭] ⟬P7⟭', hint='请指定原发言。')
    else:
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
    for command in (share, discuss, reply):
        command.set_defaults(share_with_guild=True)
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
