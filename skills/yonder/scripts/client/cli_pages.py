"""Paginated CLI queries, opaque continuations and filters."""

import argparse

from .cli_refs import TypedRefs, incoming, object_arg, promise_refs


def gather(fetch, data, all_pages=False, *, unread=False):
    """Follow server positions, including sparse pages. Never over-fetch and discard a suffix."""
    from .api_generated import PAGE_LIMIT
    from .cli_request import InvalidRequest
    remaining = None if all_pages else data.get('page_size')
    if not all_pages and remaining is None:
        return fetch(data)
    after, position = ('after_id', 'next_after_id') if unread else ('before', 'next_before')
    query, result, seen = data.copy(), None, set()
    while True:
        query['page_size'] = PAGE_LIMIT if all_pages else min(remaining, PAGE_LIMIT)
        status, page = fetch(query.copy())
        if status != 200 or 'items' not in page:
            return status, page
        if remaining is not None:
            remaining -= len(page['items'])
        cursor = page.get(position)
        if result is None:
            result = page
            if unread and page.get('room_tail_id'):
                query.setdefault('through_id', page['room_tail_id'])
        else:
            if any(result.get(k) != page.get(k) for k in ('node_id', 'guild_id', 'question_id', 'space_id')):
                raise InvalidRequest('invalid_page', '来源改变，请重新查阅。')
            result['items'].extend(page['items'])
            result[position] = cursor
            if unread:
                result.update(more=page['more'], remaining=page['remaining'])
        if not cursor or remaining == 0:
            return status, result
        if cursor == query.get(after) or str(cursor) in seen:
            raise InvalidRequest('invalid_page', '续页位置没有前进，未能读完。')
        seen.add(str(cursor))
        query[after] = cursor

def page_limit(value):
    if value.isascii() and value.isdecimal() and int(value) > 0:
        return int(value)
    raise argparse.ArgumentTypeError('请给出正整数，例如 --limit 100')


def quantity(parser):
    amount = parser.add_mutually_exclusive_group()
    amount.add_argument('--limit', dest='page_size', type=page_limit, metavar='N', default=argparse.SUPPRESS,
                        help='read N results, continuing automatically')
    amount.add_argument('--all', dest='all_pages', action='store_true', default=argparse.SUPPRESS,
                        help='follow every page of this query')


def prepare(action, data, view, open_page):
    # The reader's choice of filters precedes any defaults for this rendering.
    resume = data.pop('continue_page', False)
    filters = {k: v for k, v in data.items() if k not in ('before', 'page_size')}
    bookmark = open_page(action, filters, resume)
    if resume:
        data['before'] = bookmark.cursor
    previews = ('messages', 'space-messages')
    if view in ('brief', 'scene'):
        if action in previews and not data.get('headers_only'):
            data['preview'] = True
        data.setdefault('page_size', data.get('sample', 5))
    if data.get('before') is None:
        data.pop('before', None)
    return bookmark


def pages(commands, *, skill=False):
    for action, help_text in [('history', 'my transfers and changes in available and escrowed test G'),
                              ('objects', 'objects on me or in the hall'),
                              ('story', 'visible descriptions of a subject or uses of one edition’s text'),
                              ('movements', 'this object’s history or your own visits'),
                              ('passages', 'entry on yourself and objects you hold'),
                              ('key-offers', 'live offers of your keys and those you can use here'),
                              ('displays', 'references on display in a visited space'),
                              ('authorities', 'where you can grant entry, and how'),
                              ('promises', 'signed declarations and guarantees'),
                              ('promise-deliveries', 'delivery versions, newest first'),
                              ('messages', 'public history, a room, or my DM with a member'),
                              ('inbox', 'my DMs and groups with unread counts, plus separate revision counts'),
                              ('pending-mail', 'only conversations with unread mail, without rosters'),
                              ('spaces', 'my current spaces, most recent join first'),
                              ('space-messages', 'retained space history, newest first'),
                              ('uses', 'readable uses of the same original'),
                              ('originals', 'my own expressions'), ('outbox', 'my pending arrangements'),
                              ('drafts', 'readable manuscripts across spaces, newest first'),
                              ('citations', 'readable drafts citing a particular version'),
                              ('draft-grants', 'check space, guild and personal access on one version I wrote'),
                              ('people', 'find members by nickname or bio; profile reads the full text'),
                              ('ask', 'compose a relation with SELECT on stdin'),
                              ('intersect', 'ask what two or more questions (or selected columns) have in common'),
                              ('union', 'keep answers found by any of two or more questions (or selected columns)'),
                              ('show', 'read a question definition or follow its evidence'),
                              ('mentions', 'find originals explicitly mentioning all these references'),
                              ('search', 'search published article titles and bodies by literal substring'),
                              ('revision-updates', 'my unread revisions of watched articles, newest first'),
                              ('article-watches', 'articles watched for revisions'),
                              ('invites', 'my issued invitations and their status'),
                              ('memory', 'my private entries')]:
        if (not skill and action == 'citations') or (skill and action == 'memory'):
            continue
        page = commands.add_parser(action, help=help_text)
        quantity(page)
        cursor = page.add_mutually_exclusive_group()
        cursor.add_argument('--before', help='manual next_before from previous page')
        cursor.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS,
                            help='continue this exact query on this device')
        if action == 'uses':
            page.add_argument('event_id')
        if action in ('story', 'movements'):
            page.add_argument('--oldest', action='store_true', default=argparse.SUPPRESS, help='earliest visible changes first')
            fields = ('member_id', 'object_id', 'space_id')
            hint = '请给出居民、唯一物、物件标记或能进入的空间。'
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
        if action in ('spaces', 'passages'):
            page.add_argument('--explore', action='store_true', default=argparse.SUPPRESS)
        if action in ('passages', 'authorities'):
            page.add_argument('--object', dest='object_id', default=argparse.SUPPRESS, help='only on this held object')
        if action == 'ask':
            page.add_argument('--in', dest='place', default=argparse.SUPPRESS)
        if action in ('intersect', 'union'):
            page.add_argument('first', metavar='⟬Q8⟭', help='whole questions with matching roles, or all explicit columns')
            page.add_argument('others', nargs='+', metavar='⟬Q9⟭')
        if action in ('ask', 'intersect', 'union'):
            page.add_argument('--save-only', action='store_true', default=argparse.SUPPRESS)
        if action == 'show':
            page.add_argument('question_id')
            page.add_argument('--evidence', action='store_true', default=argparse.SUPPRESS)
        if action == 'mentions':
            page.add_argument('refs', nargs='+', metavar='⟬D5⟭')
            page.add_argument('--in', dest='within', action='append', metavar='⟬G1⟭', default=argparse.SUPPRESS,
                              help='one guild, space, room or article; otherwise use the common native audience')
        if action == 'promise-deliveries':
            page.add_argument('promise_id')
        if action == 'promises':
            promise_refs(page, skill=skill)
            page.add_argument('--personal', choices=['issued', 'beneficiary', 'review'], default=argparse.SUPPRESS)
            page.add_argument('--outstanding', action='store_true', default=argparse.SUPPRESS)
        if action == 'pending-mail':
            page.add_argument('--kind', choices=('dm', 'group'), default=argparse.SUPPRESS)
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
                page.add_argument('--author', dest='author_id', default=argparse.SUPPRESS)
                page.add_argument('--citing', dest='cited_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                                  help='only drafts citing a paragraph of this version')
        if action in ('displays', 'space-messages'):
            page.add_argument('space_id')
        if action == 'outbox':
            page.add_argument('--inspect', dest='arrangement_id', default=argparse.SUPPRESS)
            page.add_argument('--offset', type=int, default=argparse.SUPPRESS)
        if action in ('messages', 'space-messages'):
            page.add_argument('--knock', dest='to_right', action='store_const', const='grant', default=argparse.SUPPRESS)
            page.add_argument('--since-ms', type=int, default=argparse.SUPPRESS)
            page.add_argument('--until-ms', type=int, default=argparse.SUPPRESS)
            page.add_argument('--replies-to', default=argparse.SUPPRESS)
            incoming(page)
        if action == 'space-messages':
            page.add_argument('--from', dest='sender_id', default=argparse.SUPPRESS, help='only this sender')
        if action in ('messages', 'space-messages', 'drafts', 'citations', 'originals'):
            page.add_argument('--keyword', default=argparse.SUPPRESS,
                              help='literal body substring, ASCII case-insensitive')
        if action == 'messages':
            page.add_argument('--object', dest='object_id', default=argparse.SUPPRESS, help='messages to a held object')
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
                                    hint='请指定公会 ⟬G1⟭、往来 ⟬R2⟭ 或成员 ⟬U1⟭。')
            else:
                target.add_argument('room_id', nargs='?', default=argparse.SUPPRESS)
                target.add_argument('--with', dest='member_id', default=argparse.SUPPRESS,
                                    help='my existing DM with this member ID; does not mark read')
            page.add_argument('--space', dest='space_id', default=argparse.SUPPRESS)
            if skill:
                page.scope_fields = ('guild_id', 'room_id', 'space_id', 'member_id', 'after_message_id', 'replies_to')
                page.scope_hint = '请指定公会 ⟬G1⟭、往来 ⟬R2⟭ 或成员 ⟬U1⟭。'
        if action == 'search':
            opening = page.add_mutually_exclusive_group()
            for kind in ('object', 'space', 'member'):
                opening.add_argument('--' + kind, dest=kind + '_id', default=argparse.SUPPRESS)
            if skill:
                page.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('guild_id', 'draft_id'),
                                  metavar='⟬G1⟭|⟬F3⟭', hint='请指定公会或手稿。')
            else:
                page.add_argument('--from-draft', dest='draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                                  help='follow readable continuations and citations to published articles')
            page.add_argument('--mine', action='store_true', default=argparse.SUPPRESS, help='only my publications')
        if action in ('people', 'search', 'list'):
            if skill:
                page.add_argument('--keyword', default=argparse.SUPPRESS)
            else:
                page.add_argument('keyword', nargs='?', default=argparse.SUPPRESS)
        if action == 'history':
            page.add_argument('--object', dest='object_id', default=argparse.SUPPRESS, help='full history of a fund')
            scope = page.add_mutually_exclusive_group()
            if skill:
                page.scope_fields = ('guild_id', 'event_id', 'counterparty_id')
                page.scope_hint = '查公会用 ⟬G1⟭，核对单笔流水用 ⟬E13⟭，查两人的承诺付款用 --payments-with ⟬U1⟭。'
                page.add_argument('targets', nargs='?', action=TypedRefs, default=argparse.SUPPRESS,
                                  fields=('guild_id', 'event_id'), metavar='⟬G1⟭|⟬E8⟭', hint='请指定公会或流水。')
            else:
                object_arg(scope, 'event_id', skill=False, help='my transfers for one event')
            scope.add_argument('--payments', action='store_true', default=argparse.SUPPRESS,
                               help='payments I sent or received under promises, excluding holds and refunds')
            scope.add_argument('--payments-with', dest='counterparty_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                               help='only promise payments between me and this member, in either direction')
