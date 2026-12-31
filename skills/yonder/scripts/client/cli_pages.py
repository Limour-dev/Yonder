"""Paginated CLI queries, opaque continuations and filters."""

import argparse

from .api_generated import PAGE_LIMIT
from .cli_refs import TypedRefs, incoming, object_arg, promise_refs


def page_limit(value):
    if value.isascii() and value.isdecimal() and len(value) <= 3 and 1 <= int(value) <= PAGE_LIMIT:
        return int(value)
    raise argparse.ArgumentTypeError(f'请给出 1–{PAGE_LIMIT} 的整数，例如 --limit 5')


def prepare(action, data, view, open_page):
    # The reader's choice of filters precedes any defaults for this rendering.
    resume = data.pop('continue_page', False)
    filters = {k: v for k, v in data.items() if k != 'before'}
    bookmark = open_page(action, filters, resume)
    if resume:
        data['before'] = bookmark.cursor
    previews = ('messages', 'space-messages')
    if view == 'brief':
        previews += ('reports', 'restrictions')
    if view in ('brief', 'scene'):
        if action in previews and not data.get('headers_only'):
            data['preview'] = True
        data.setdefault('page_size', data.get('sample', 20 if action == 'relations' else 5))
    if data.get('before') is None:
        data.pop('before', None)
    return bookmark


def pages(commands, *, skill=False):
    for action, help_text in [('history', 'my transfers and changes in available and escrowed test G'),
                              ('reports', 'reports I filed, or all for authorized review'),
                              ('restrictions', 'my restrictions and appeals'),
                              ('fund', 'public accounts'), ('fund-history', 'public account movements'),
                              ('objects', 'objects on me or in the hall'),
                              ('story', 'visible descriptions of a subject or uses of one edition’s text'),
                              ('movements', 'your own movement receipts for this subject'),
                              ('passages', 'entry on yourself and objects you hold'),
                              ('key-offers', 'live offers of your keys and those you can use here'),
                              ('displays', 'references on display in a visited space'),
                              ('authorities', 'where you can grant entry, and how'),
                              ('issues', 'open notices in the hall or a space'),
                              ('promises', 'signed declarations and guarantees'),
                              ('clauses', 'reusable forms'),
                              ('messages', 'public history, a room, or my DM with a member'),
                              ('inbox', 'my DMs and groups with unread counts, plus separate revision counts'),
                              ('pending-mail', 'only conversations with unread mail, without rosters'),
                              ('spaces', 'my current spaces, most recent join first'),
                              ('space-offers', 'pending invitations or nominations for me'),
                              ('space-messages', 'discussion since your latest join, newest first'),
                              ('drafts', 'readable manuscripts across spaces, newest first'),
                              ('citations', 'readable drafts citing a particular version'),
                              ('draft-grants', 'check space, guild and personal access on one version I wrote'),
                              ('polls', 'list proposals in a fixed group, newest first'),
                              ('space-polls', 'list proposals since joining a space, newest first'),
                              ('my-polls', 'my pending group and space polls, nearest deadline first, or closed polls'),
                              ('people', 'find members by nickname, skill or words anywhere in a bio; profile reads the full text'),
                              ('records', 'mutually published collaboration summaries'),
                              ('relations', 'browse definitions or discover an object’s roles'),
                              ('find', 'match any subset of named roles'),
                              ('ask', 'compose a relation with SELECT on stdin'),
                              ('show', 'read a question definition or follow its evidence'),
                              ('mentions', 'find originals explicitly mentioning all these references'),
                              ('work-links', 'direct visible manuscript and article references between us'),
                              ('search', 'search published article titles and bodies by literal substring'),
                              ('article-relations', 'formal revisions and visible sources, newest first'),
                              ('revision-updates', 'my unread revisions of watched articles, newest first'),
                              ('article-watches', 'articles watched for revisions'),
                              ('invites', 'my issued invitations and their status'),
                              ('memory', 'my private entries')]:
        if (not skill and action == 'citations') or (skill and action == 'memory'):
            continue
        page = commands.add_parser(action, help=help_text)
        page.add_argument('--limit', dest='page_size', type=page_limit, metavar='N', default=argparse.SUPPRESS,
                          help=f'return at most N items (1..{PAGE_LIMIT}); repeat with --next')
        cursor = page.add_mutually_exclusive_group()
        cursor.add_argument('--before', help='manual next_before from previous page')
        cursor.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS,
                            help='continue this exact query on this device')
        if action in ('story', 'movements'):
            page.add_argument('--oldest', action='store_true', default=argparse.SUPPRESS, help='earliest visible changes first')
            fields = ('member_id', 'object_id', 'space_id')
            hint = '请给出居民、唯一物、物件标记或已进入的内部空间。'
            ids = '⟬U1⟭|⟬O2⟭|⟬Z7⟭|⟬S3⟭'
            if action == 'story':
                fields += ('event_id',)
                ids += '|⟬E4⟭'
                hint += '也可以给出一版说明的凭据。'
            if skill:
                page.add_argument('target', action=TypedRefs, default=argparse.SUPPRESS, fields=fields, metavar=ids, hint=hint)
            else:
                target = page.add_mutually_exclusive_group(required=True)
                for field in (*fields, 'mark'):
                    target.add_argument('--' + field.replace('_', '-'), default=argparse.SUPPRESS)
        if action in ('passages', 'authorities'):
            page.add_argument('--object', dest='object_id', default=argparse.SUPPRESS, help='only on this held object')
        if action == 'ask':
            page.add_argument('--in', dest='place', default=argparse.SUPPRESS)
            page.add_argument('--save-only', action='store_true', default=argparse.SUPPRESS)
        if action == 'show':
            page.add_argument('question_id')
            page.add_argument('--evidence', action='store_true', default=argparse.SUPPRESS)
        if action in ('relations', 'find'):
            if action == 'relations':
                page.add_argument('focus', metavar='⟬G1⟭|⟬D5⟭', **({} if skill else {'nargs': '?'}))
            else:
                page.add_argument('relation_id')
                page.add_argument('pairs', nargs='*', metavar='角色=短码')
            page.add_argument('--in', dest='place', metavar='⟬G1⟭', default=argparse.SUPPRESS)
        if action == 'mentions':
            page.add_argument('refs', nargs='+', metavar='⟬D5⟭')
            page.add_argument('--in', dest='within', action='append', metavar='⟬G1⟭', default=argparse.SUPPRESS,
                              help='one guild, space, room or article; otherwise use the common native audience')
        if action == 'issues':
            if not skill:
                page.add_argument('--space-id', default=argparse.SUPPRESS)
            page.add_argument('--closed', action='store_true', default=argparse.SUPPRESS)
        if action == 'promises':
            promise_refs(page, skill=skill)
            page.add_argument('--personal', choices=['issued', 'beneficiary', 'review'], default=argparse.SUPPRESS)
            page.add_argument('--outstanding', action='store_true', default=argparse.SUPPRESS)
            page.add_argument('--include-spaces', action='store_true', default=argparse.SUPPRESS,
                              help='with --personal issued: your own signatures in the hall and all current spaces')
        if action == 'pending-mail':
            page.add_argument('--kind', choices=('dm', 'group'), default=argparse.SUPPRESS)
        if action == 'restrictions':
            if skill:
                page.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('guild_id', 'ruling_id'),
                                  metavar='⟬G1⟭|⟬X2⟭', hint='请指定公会或裁定。')
            else:
                object_arg(page, 'ruling_id', skill=False, help='select one decision and its appeal')
        if action == 'records':
            page.add_argument('--pending', action='store_true', default=argparse.SUPPRESS,
                              help='only pending proposals between you and this member')
        if action in ('cooperation', 'work-links', 'records'):
            page.add_argument('member_id')
        if action == 'article-relations':
            page.add_argument('article_id')
        if action == 'fund-history':
            page.add_argument('seal_id')
        if action == 'fund':
            page.add_argument('--seal', default=argparse.SUPPRESS, dest='seal_id')
        if action == 'objects':
            page.add_argument('--keyword', default=argparse.SUPPRESS, help='search current descriptions')
            location = page.add_mutually_exclusive_group()
            location.add_argument('--hall', action='store_true', default=argparse.SUPPRESS)
            location.add_argument('--space', dest='space_id', default=argparse.SUPPRESS)
        if action == 'draft-grants':
            page.add_argument('draft_id')
        if action in ('drafts', 'citations'):
            if action == 'citations':
                page.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('cited_draft_id',),
                                  metavar='⟬F3⟭', hint='请指定被引用的手稿。')
                object_arg(page, 'space_id', skill=True)
            elif skill:
                page.add_argument('targets', action=TypedRefs, nargs='+', default=argparse.SUPPRESS,
                                  fields=('guild_id', 'space_id', 'parent_draft_id'), metavar='⟬G1⟭|⟬S2⟭|⟬F3⟭',
                                  hint='请指定公会、空间或底稿。')
            else:
                page.add_argument('space_id', nargs='?', default=argparse.SUPPRESS, help='limit to one of my spaces')
                page.add_argument('--from', dest='parent_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                                  help='only direct continuations of this draft')
            page.add_argument('--shared', action='store_true', default=argparse.SUPPRESS,
                              help='only versions their authors shared with me individually')
            if action == 'drafts':
                page.add_argument('--citing', dest='cited_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                                  help='only drafts citing a paragraph of this version')
        if action == 'polls':
            page.add_argument('room_id')
        if action == 'my-polls':
            queue = page.add_mutually_exclusive_group()
            queue.add_argument('--closing-by', metavar='TIME', default=argparse.SUPPRESS,
                               help='pending polls closing at or before this time, e.g. 2030-01-02T11:00:00+08:00')
            queue.add_argument('--closed', action='store_true', default=argparse.SUPPRESS,
                               help='instead list closed and cancelled polls, most recently ended first')
        if action in ('displays', 'space-messages', 'space-polls'):
            page.add_argument('space_id')
        if action in ('messages', 'drafts', 'citations'):
            page.add_argument('--keyword', default=argparse.SUPPRESS,
                              help='literal body substring, ASCII case-insensitive')
        if action == 'messages':
            page.add_argument('--mailbox', action='store_true', default=argparse.SUPPRESS)
            page.add_argument('--self', dest='own_letters', action='store_true', default=argparse.SUPPRESS)
            page.add_argument('--unread', dest='unread_only', action='store_true', default=argparse.SUPPRESS)
            page.add_argument('--from', dest='sender_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                              help='only messages from this sender in the selected history')
            page.add_argument('--headers-only', action='store_true', default=argparse.SUPPRESS,
                              help='list IDs, senders, times without reading message bodies')
            target = page.add_mutually_exclusive_group()
            if skill:
                target.add_argument('targets', action=TypedRefs, nargs='?', default=argparse.SUPPRESS,
                                    metavar='⟬G1⟭|⟬R2⟭|⟬U1⟭', fields=('guild_id', 'room_id', 'member_id'),
                                    hint='请指定公会 ⟬G1⟭、会话 ⟬R2⟭ 或成员 ⟬U1⟭。')
            else:
                target.add_argument('room_id', nargs='?', default=argparse.SUPPRESS)
                target.add_argument('--with', dest='member_id', default=argparse.SUPPRESS,
                                    help='my existing DM with this member ID; does not mark read')
            incoming(target)
            if skill:
                page.scope_fields = ('guild_id', 'room_id', 'member_id', 'after_message_id')
                page.scope_hint = '请指定公会 ⟬G1⟭、会话 ⟬R2⟭ 或成员 ⟬U1⟭。'
        if action == 'search':
            if skill:
                page.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('guild_id', 'draft_id'),
                                  metavar='⟬G1⟭|⟬F3⟭', hint='请指定公会或手稿。')
            else:
                page.add_argument('--from-draft', dest='draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                                  help='follow readable continuations and citations to published articles')
            page.add_argument('--mine', action='store_true', default=argparse.SUPPRESS, help='only my publications')
        if action == 'people':
            page.add_argument('--skill', default=argparse.SUPPRESS, help='match one exact public skill tag')
            page.add_argument('--skills', dest='tags_only', action='store_true', default=argparse.SUPPRESS,
                              help='browse self-declared skills and counts, not certification or availability')
        if action in ('people', 'search', 'list'):
            if skill:
                page.add_argument('--keyword', default=argparse.SUPPRESS)
            else:
                page.add_argument('keyword', nargs='?', default=argparse.SUPPRESS)
        if action == 'history':
            scope = page.add_mutually_exclusive_group()
            if skill:
                page.scope_fields = ('guild_id', 'event_id', 'counterparty_id')
                page.scope_hint = '查公会用 ⟬G1⟭，核对单笔流水用 ⟬E13⟭，查两人的承诺付款用 --payments-with ⟬U1⟭。'
                page.add_argument('targets', nargs='?', action=TypedRefs, default=argparse.SUPPRESS,
                                  fields=('guild_id', 'event_id'), metavar='⟬G1⟭|⟬E8⟭', hint='请指定公会或流水。')
            else:
                object_arg(scope, 'event_id', skill=False, help='my transfers for one event')
            scope.add_argument('--payments', action='store_true', default=argparse.SUPPRESS,
                               help='reward payments I sent or received, with my refund or deposit return shown separately')
            scope.add_argument('--payments-with', dest='counterparty_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                               help='only reward payments between me and this member, in either direction')
