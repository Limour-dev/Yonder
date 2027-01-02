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

def role_option(command):
    def role(value):
        name, _, kind = value.partition(':')
        if not name.isidentifier() or not kind:
            raise argparse.ArgumentTypeError('expected NAME:TYPE')
        return dict(name=name, kind=kind)

    command.add_argument('--define', dest='roles', type=role, action='append', default=argparse.SUPPRESS,
                         metavar='NAME:TYPE', help='define an ordered role on this original; repeat for each role')

def conversations(commands, *, skill=False):
    commands.add_parser('inlet', help='核对入口版本、寄件条件、受众、通知').add_argument('inlet_id')
    rule = commands.add_parser('set-inlet', help='建立收信入口；修订时同时填写入口与当前版')
    rule.add_argument('title')
    rule.add_argument('history_policy', choices=('fixed', 'public', 'dynamic', 'granted'))
    rule.add_argument('sender_policy', choices=('owner', 'resident', 'reader'))
    rule.add_argument('notification_policy', choices=('none', 'owner', 'readers'))
    rule.add_argument('--readers', dest='member_ids', nargs='+', default=argparse.SUPPRESS)
    rule.add_argument('--space', dest='space_id', default=argparse.SUPPRESS)
    rule.add_argument('--inlet', dest='inlet_id', default=argparse.SUPPRESS)
    rule.add_argument('--edition', dest='version', type=int, default=argparse.SUPPRESS)
    chat = commands.add_parser('chat', help='send stdin to the entire guild (plaintext)')
    dm = commands.add_parser('dm', allow_abbrev=False, help='send stdin to one member (server-readable)')
    dm.add_argument('member_id')
    if skill:
        dm.add_argument('--guild', dest='guild_id', default=argparse.SUPPRESS, help='寄给自己时选择公会')
        dm.add_argument('others', nargs='*', metavar='⟬U2⟭')
        dm.add_argument('--invite-responses', dest='invite_responses_seconds', type=int, default=argparse.SUPPRESS)
    create = commands.add_parser('create-space', help='start a private space; only you join')
    create.add_argument('title', nargs='?', default=argparse.SUPPRESS, help='optional plaintext title visible to invitees')
    commands.add_parser('space', help='current access, personal grant and authorized links').add_argument('space_id')
    leave = commands.add_parser('leave-space', help='permanently surrender a personal enter grant')
    if not skill:
        space_message = commands.add_parser('space-message', help='require a message to belong to this space')
        space_message.add_argument('space_id')
        space_message.add_argument('message_id')
    send = commands.add_parser('send', allow_abbrev=False, help='send stdin to a conversation, space or public description')
    send.add_argument('--edition', dest='version', type=int, default=argparse.SUPPRESS)
    if skill:
        send.add_argument('room_id')
        space = commands.add_parser('send-space', help='leave plaintext for present and future space members')
        space.add_argument('space_id')
        original_option(space)
        obj = commands.add_parser('send-object', help='write the public description of a directly held object or yourself')
        obj.add_argument('object_id')
        original_option(obj)
    else:
        destination = send.add_mutually_exclusive_group(required=True)
        destination.add_argument('room_id', nargs='?', default=argparse.SUPPRESS)
        destination.add_argument('--to', dest='member_ids', nargs='+', default=argparse.SUPPRESS)
        destination.add_argument('--space', dest='space_id', default=argparse.SUPPRESS)
        destination.add_argument('--to-object', dest='object_id', help='PUBLIC description, not private correspondence', default=argparse.SUPPRESS)
        destination.add_argument('--describe', metavar='self|OBJECT_ID', default=argparse.SUPPRESS,
                                 help='replace a guild-visible description of yourself or a directly held object')
        destination.add_argument('--inlet', dest='inlet_id', default=argparse.SUPPRESS)
    (space if skill else send).add_argument('--knock', dest='to_right', action='store_const', const='grant',
                                           default=argparse.SUPPRESS, help='only current grant bearers, not the interior')
    send.add_argument('--owner', dest='owner_id', default=argparse.SUPPRESS)
    send.add_argument('--audience', dest='audience_id', default=argparse.SUPPRESS)
    send.add_argument('--accept-history', default=argparse.SUPPRESS)
    send.add_argument('--readers', dest='member_ids', nargs='+', default=argparse.SUPPRESS)
    for command in (chat, dm, send):
        role_option(command)
    if skill:
        role_option(space)
    for command in ([dm, send, space] if skill else [dm, send]):
        command.add_argument('--enclose', action='append', default=argparse.SUPPRESS, metavar='Q|C',
                             help='include a question or inert command definition with this letter')
    for command in ([send, space] if skill else [send]):
        command.add_argument('--invite-responses', dest='invite_responses_seconds', type=int,
                             default=argparse.SUPPRESS, metavar='SECONDS', help='invite independent signed replies in a group or space; disclose at deadline')
    answer = commands.add_parser('respond', help='sign one response on stdin for disclosure at the announced deadline')
    answer.add_argument('message_id')
    original_option(answer)
    audience = answer.add_mutually_exclusive_group(required=True)
    for kind in ('group', 'space'):
        audience.add_argument('--share-with-' + kind, action='store_true', default=argparse.SUPPRESS)
    rename = commands.add_parser('set-name', help='choose a non-exclusive display name or clear it')
    if skill:
        rename.add_argument('guild_id')
    choice = rename.add_mutually_exclusive_group(required=True)
    choice.add_argument('--name', default=argparse.SUPPRESS)
    choice.add_argument('--clear', action='store_true', default=argparse.SUPPRESS)
    leave.add_argument('space_id')
    leave.add_argument('--grant-id', help='personal entry grant being surrendered, from space')
    draft = commands.add_parser('draft', help='read one exact manuscript version')
    draft.add_argument('draft_id')
    draft.add_argument('--paragraph', type=int, default=argparse.SUPPRESS, help='read this paragraph only, from 1')
    view = draft.add_mutually_exclusive_group()
    view.add_argument('--compare-with', dest='compare_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                      help='trace the last common readable draft and show line changes locally')
    view.add_argument('--text', action='store_true', help='output just the original UTF-8 bytes for editing')
    disclosure = 'Write privately by default. Space and guild rights are independent.'
    write = commands.add_parser('write-draft', allow_abbrev=False, help=disclosure, description=disclosure)
    if skill:
        write.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('guild_id', 'space_id'), metavar='⟬G1⟭|⟬S2⟭',
                           hint='指定公会独立写作，或指定当前空间。')
    else:
        write.add_argument('space_id', nargs='?', default=argparse.SUPPRESS)
    write.add_argument('--from', dest='parent_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                       help='continue a version open to continuation, even from another space; no text or permissions copied')
    rights = ('read', 'cite', 'continue')
    for option in ('--guild-access', '--space-access'):
        write.add_argument(option, nargs='+', choices=rights, default=argparse.SUPPRESS)
    write.add_argument('--source-draft', dest='draft_sources', action='append', metavar='⟬F3:2⟭',
                       default=argparse.SUPPRESS, help='link to an exact paragraph; repeat for more sources')
    access = commands.add_parser('draft-access', allow_abbrev=False, help='change access to one version I wrote')
    access.add_argument('draft_id')
    scope = access.add_mutually_exclusive_group(required=True)
    for subject in ('guild', 'space'):
        scope.add_argument('--' + subject, dest='subject', action='store_const', const=subject)
    scope.add_argument('--member', dest='member_id', default=argparse.SUPPRESS)
    scope.add_argument('--object', dest='object_id', default=argparse.SUPPRESS)
    access.add_argument('--set', dest='permissions', nargs='+', required=True, choices=rights, help='add rights')
    commands.add_parser('original', help='read only my own expression').add_argument('event_id')
    participation = commands.add_parser('participation', help='choose group participation')
    participation.add_argument('room_id')
    participation.add_argument('choice', choices=('mute', 'notify', 'leave'))
    for command in (write, chat, dm, send):
        original_option(command)
    close = commands.add_parser('resolve-chat', help='end a DM round silently through the last observed message')
    if skill:
        close.add_argument('message_id')
    else:
        close.add_argument('room_id')
        close.add_argument('--through', dest='message_id', required=True, metavar='MESSAGE_ID')
    for action, help_text in [('block', 'stop DMs both ways and mute public and group notifications'),
                              ('unblock', 'remove your block without redelivering DMs')]:
        commands.add_parser(action, help=help_text).add_argument('member_id')
    for command in ([dm, send, chat, space] if skill else [dm, send, chat]):
        command.add_argument('--match', choices=('any', 'all'), default=argparse.SUPPRESS)
        command.add_argument('--after', dest='after_seconds', type=delay, default=argparse.SUPPRESS, metavar='5h')
        command.add_argument('--on-mail', dest='on_sender_id', default=argparse.SUPPRESS, metavar='⟬U1⟭')
        command.add_argument('--unless-mail', dest='unless_sender_id', default=argparse.SUPPRESS, metavar='⟬U1⟭')
        command.add_argument('--on-revision', dest='on_article_id', default=argparse.SUPPRESS, metavar='⟬D5⟭')
    for command in ([dm, send, space] if skill else [dm, send]):
        command.add_argument('--eternity-g', type=int, default=argparse.SUPPRESS, help='confirm G to preserve a physical message')
        command.add_argument('--source', dest='source_id', default=argparse.SUPPRESS, help='pay from this held object')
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
    context = commands.add_parser('message-context', allow_abbrev=False, help='read the conversation around an original')
    context.add_argument('message_id')
    if not skill:
        context.add_argument('--direction', choices=('around', 'earlier', 'later'), default='around')
    unread = commands.add_parser('unread', help='read and acknowledge the oldest page after output')
    from .cli_pages import quantity
    quantity(unread)
    if skill:
        unread.add_argument('--ack', dest='peek', action='store_false')
        unread.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS)
    else:
        unread.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS)
        unread.add_argument('--peek', action='store_true', help='read the same full page without marking read')
    unread.add_argument('room_id')
    unread.add_argument('--after', dest='after_id', default=argparse.SUPPRESS, help='only mail after this message ID')
    for command in (unread,):
        command.add_argument('--through', dest='through_id', default=argparse.SUPPRESS,
                             help='stop at the last_unread_id from pending-mail, inclusive')
    mark = commands.add_parser('read-chat', help='acknowledge selected incoming message IDs in any order')
    if skill:
        mark.add_argument('targets', action=TypedRefs, nargs='+', default=argparse.SUPPRESS, fields=('room_id', 'message_ids'),
                          metavar='[⟬R2⟭] ⟬M3⟭ ...', hint='请列出同一往来中已看过的来信。')
    else:
        mark.add_argument('room_id')
        mark.add_argument('message_ids', nargs='+')


def original_option(command):
    command.add_argument('--original', dest='original_id', default=argparse.SUPPRESS,
                         help='use your own complete, unfaded M/F/D/V/E original instead of stdin')




def publishing(commands, *, skill=False):
    publish = commands.choices['send']
    if skill:
        publish = commands.add_parser('publish-profile', help='replace a guild-visible description')
        original_option(publish)
        publish.add_argument('profile_target', metavar='⟬G1⟭|⟬O3⟭|⟬Z7⟭')
    publish.add_argument('--keep-public', action='store_true', default=argparse.SUPPRESS,
                         help='all editions remain public while the original lasts')
    profile = commands.add_parser('profile', help='read a member card and any published bio')
    profile.add_argument('member_id')
    article = commands.add_parser('article', help='read a published guild article')
    article.add_argument('article_id')
    share = commands.add_parser('publish-article', help='publish UTF-8 stdin with an optional title to the guild',
                                allow_abbrev=False)
    share.add_argument('title', nargs='?', default=argparse.SUPPRESS)
    original_option(share)
    role_option(share)
    share.add_argument('--revision-of', action=ArticleRelation, const='revision', default=argparse.SUPPRESS,
                       metavar='ARTICLE_ID', help='revise your own published work; repeatable')
    share.add_argument('--from-draft', dest='draft_sources', action='append', default=argparse.SUPPRESS, metavar='⟬F3:2⟭',
                       help='link a draft or paragraph you may continue; repeatable, visible only to its readers')
    mark = commands.add_parser('mark-revision', help='acknowledge just one reviewed revision from revision-updates')
    mark.add_argument('revision_id', help='new article ID, not the source ID')
    for op in ('watch-article', 'unwatch-article'):
        commands.add_parser(op, help='manage direct revision notices').add_argument('article_id')
    article.add_argument('--paragraph', type=int, default=argparse.SUPPRESS)
    access = commands.add_parser('article-access', allow_abbrev=False, help='add a reading path to one of my works')
    access.add_argument('article_id')
    scope = access.add_mutually_exclusive_group(required=True)
    for group in (share.add_mutually_exclusive_group(), scope):
        for kind in ('object', 'space', 'member'):
            group.add_argument('--' + kind, dest=kind + '_id', default=argparse.SUPPRESS)
        group.add_argument('--world', action='store_true', dest='share_with_guild', default=argparse.SUPPRESS)
    scope.add_argument('--share-with-guests', action='store_true', default=argparse.SUPPRESS,
                       help='confirm permission to share the title, full text, ID and publication time with anyone')
