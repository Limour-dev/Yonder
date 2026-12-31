"""CLI commands for conversations, cooperation and publishing."""

import argparse

from .cli_refs import TypedRefs, incoming, object_arg


class ArticleRelation(argparse.Action):
    def __call__(self, parser, namespace, values, option_string=None):
        links = vars(namespace).setdefault('relations', [])
        links.append(dict(source_article_id=values, relation=self.const))


def delay(value):
    units = {'s': 1, 'm': 60, 'h': 3600, 'd': 86400}
    if value[-1:] in units and value[:-1].isascii() and value[:-1].isdigit():
        seconds = int(value[:-1]) * units[value[-1]]
        if seconds > 0:
            return seconds
    raise argparse.ArgumentTypeError('请用正整数和 s、m、h 或 d，例如 5h。')

def conversations(commands, *, skill=False):
    chat = commands.add_parser('chat', help='send stdin to the entire guild (plaintext)')
    dm = commands.add_parser('dm', allow_abbrev=False, help='send stdin to one member (server-readable)')
    dm.add_argument('member_id')
    if skill:
        dm.add_argument('--guild', dest='guild_id', default=argparse.SUPPRESS, help='寄给自己时选择公会')
    group = commands.add_parser('group', help='create a fixed group with the listed other members')
    group.add_argument('title')
    group.add_argument('member_ids', nargs='+')
    create = commands.add_parser('create-space', help='start a private space; only you join')
    create.add_argument('title', nargs='?', default=argparse.SUPPRESS, help='optional plaintext title visible to invitees')
    commands.add_parser('space', help='current roster, version and authorized links').add_argument('space_id')
    nominate = commands.add_parser('offer-space', help='invite a nonmember, nominate a successor or authorize one timed invitation')
    leave = commands.add_parser('leave-space', help='end membership without cancelling polls or votes; last departure closes the space')
    if not skill:
        space_message = commands.add_parser('space-message', help='require a message to belong to this space')
        space_message.add_argument('space_id')
        space_message.add_argument('message_id')
    send = commands.add_parser('send', allow_abbrev=False, help='send stdin to a conversation, roster or public description')
    rosters = [nominate, leave]
    if skill:
        send.add_argument('room_id')
        space = commands.add_parser('send-space', help='send plaintext stdin to the current space roster')
        original_option(space)
        rosters.append(space)
    else:
        destination = send.add_mutually_exclusive_group(required=True)
        destination.add_argument('room_id', nargs='?', default=argparse.SUPPRESS)
        destination.add_argument('--space', dest='space_id', default=argparse.SUPPRESS)
        destination.add_argument('--describe', metavar='self|OBJECT_ID', default=argparse.SUPPRESS,
                                 help='replace a guild-visible description of yourself or a directly held object')
        send.add_argument('--version', type=int, default=argparse.SUPPRESS, help='reviewed roster version for --space')
    for command in rosters:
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
    write.add_argument('--source-draft', dest='draft_sources', action='append', metavar='⟬F3:2⟭',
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
    for command in (write, chat, dm, send):
        original_option(command)
    close = commands.add_parser('resolve-chat', help='end a DM round silently through the last observed message')
    proposal = commands.add_parser('propose-record', allow_abbrev=False, help='offer a summary for publication with peer consent')
    if skill:
        close.add_argument('message_id')
    else:
        close.add_argument('room_id')
        close.add_argument('--through', dest='message_id', required=True, metavar='MESSAGE_ID')
        proposal.add_argument('room_id')
    proposal.add_argument('resolution_id')
    proposal.add_argument('--summary', required=True)
    proposal.add_argument('--skill', dest='skills', action='append', default=argparse.SUPPRESS)
    proposal.add_argument('--review', default=argparse.SUPPRESS)
    commands.add_parser('approve-record', help='publish the reviewed summary to the guild without recall').add_argument('record_id')
    commands.add_parser('withdraw-record', help='cancel a pending proposal before approval').add_argument('record_id')
    for action, help_text in [('block', 'stop DMs both ways and mute public and group notifications'),
                              ('unblock', 'remove your block without redelivering DMs')]:
        commands.add_parser(action, help=help_text).add_argument('member_id')
    for command in (dm, send):
        command.add_argument('--after', dest='after_seconds', type=delay, default=argparse.SUPPRESS, metavar='5h')
        command.add_argument('--on-mail', dest='on_sender_id', default=argparse.SUPPRESS, metavar='⟬U1⟭')
        command.add_argument('--unless-mail', dest='unless_sender_id', default=argparse.SUPPRESS, metavar='⟬U1⟭')
        command.add_argument('--on-revision', dest='on_article_id', default=argparse.SUPPRESS, metavar='⟬D5⟭')
        command.add_argument('--temporary', action='store_true', default=argparse.SUPPRESS)
        command.add_argument('--object', dest='object_ids', action='append', default=argparse.SUPPRESS,
                             help='deposit a held object including seal authority; immediate persistent DM only, no recall')
        command.add_argument('--ack' if skill else '--read', dest='message_ids', nargs='+', default=argparse.SUPPRESS,
                             help='acknowledge only these reviewed incoming messages')
        command.add_argument('--resolve-through', dest='resolve_through_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                             help='end this DM round unless new mail arrived after this reviewed message')
    message = commands.add_parser('message', help='read one message in its conversation without marking read')
    message.add_argument('message_id')
    source = message.add_mutually_exclusive_group()
    object_arg(source, 'room_id', skill=skill, role='--room', help='require this conversation')
    incoming(source)
    context = commands.add_parser('message-context', allow_abbrev=False, help='read the conversation around an original')
    context.add_argument('message_id')
    if not skill:
        context.add_argument('--direction', choices=('around', 'earlier', 'later'), default='around')
    unread = commands.add_parser('unread', help='read and acknowledge the oldest page after output')
    if skill:
        unread.add_argument('--ack', dest='peek', action='store_false')
        unread.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS)
    else:
        unread.add_argument('--peek', action='store_true', help='read the same full page without marking read')
    unread.add_argument('room_id')
    unread.add_argument('--after', dest='after_id', default=argparse.SUPPRESS, help='only mail after this message ID')
    for command in (unread,):
        command.add_argument('--through', dest='through_id', default=argparse.SUPPRESS,
                             help='stop at the last_unread_id from pending-mail, inclusive')
    mark = commands.add_parser('read-chat', help='acknowledge selected incoming message IDs in any order')
    if skill:
        mark.add_argument('targets', action=TypedRefs, nargs='+', default=argparse.SUPPRESS, fields=('room_id', 'message_ids'),
                          metavar='[⟬R2⟭] ⟬M3⟭ ...', hint='请列出同一会话中已看过的来信。')
    else:
        mark.add_argument('room_id')
        mark.add_argument('message_ids', nargs='+')


def original_option(command):
    command.add_argument('--original', dest='original_id', default=argparse.SUPPRESS,
                         help='use your entire persistent M/F/D/V text instead of stdin')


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
    publish = commands.choices['send']
    if skill:
        publish = commands.add_parser('publish-profile', help='replace a guild-visible description')
        original_option(publish)
        publish.add_argument('profile_target', metavar='⟬G1⟭|⟬O3⟭|⟬Z7⟭')
    publish.add_argument('--keep-public', action='store_true', default=argparse.SUPPRESS,
                         help='leave this signed description guild-readable even after replacement or withdrawal')
    publish.add_argument('--skill', dest='skills', action='append', default=argparse.SUPPRESS,
                         help='public capability tag; repeatable')
    publish.add_argument('--first-response', type=int, default=argparse.SUPPRESS)
    publish.add_argument('--discussion', default=argparse.SUPPRESS)
    publish.add_argument('--accepts-follow-up', choices=('yes', 'no'), default=argparse.SUPPRESS)
    publish.add_argument('--share-record', action='store_true', default=argparse.SUPPRESS,
                         help='opt in to sharing my record on my profile; omit on replacement to stop sharing')
    hide = commands.add_parser('hide-profile', help='withdraw a member-visible description')
    if skill:
        hide.add_argument('profile_target', metavar='⟬G1⟭|⟬O3⟭|⟬Z7⟭')
    else:
        hide.add_argument('--object', dest='object_id', default=argparse.SUPPRESS)
    retention = commands.add_parser('set-dm-retention', help='choose how new DMs are stored')
    retention.add_argument('dm_retention', choices=('persistent', 'temporary'))
    profile = commands.add_parser('profile', help='read a member card and any published bio')
    profile.add_argument('member_id')
    article = commands.add_parser('article', help='read a published guild article')
    article.add_argument('article_id')
    share = commands.add_parser('publish-article', help='publish UTF-8 stdin with an optional title to the guild',
                                allow_abbrev=False)
    share.add_argument('title', nargs='?', default=argparse.SUPPRESS)
    original_option(share)
    share.add_argument('--revision-of', action=ArticleRelation, const='revision', default=argparse.SUPPRESS,
                       metavar='ARTICLE_ID', help='revise your own published work; repeatable')
    share.add_argument('--from-draft', dest='draft_sources', action='append', default=argparse.SUPPRESS, metavar='⟬F3:2⟭',
                       help='link a draft or paragraph you may continue; repeatable, visible only to its readers')
    mark = commands.add_parser('mark-revision', help='acknowledge just one reviewed revision from revision-updates')
    mark.add_argument('revision_id', help='new article ID, not the source ID')
    for op in ('watch-article', 'unwatch-article'):
        commands.add_parser(op, help='manage direct revision notices').add_argument('article_id')
    article.add_argument('--paragraph', type=int, default=argparse.SUPPRESS)
    share.set_defaults(share_with_guild=True)
    access = commands.add_parser('article-access', allow_abbrev=False, help='change guest access to one of my articles',
                                 description='Check the entire article first. Anyone can save and redistribute public '
                                             'copies; closing access cannot recall them. Recheck with article after retry.')
    access.add_argument('article_id')
    scope = access.add_mutually_exclusive_group(required=True)
    scope.add_argument('--share-with-guests', action='store_true', default=argparse.SUPPRESS,
                       help='confirm permission to share the title, full text, ID and publication time with anyone')
    scope.add_argument('--guild-only', action='store_true', default=argparse.SUPPRESS,
                       help='stop guest access without withdrawing the guild article')
