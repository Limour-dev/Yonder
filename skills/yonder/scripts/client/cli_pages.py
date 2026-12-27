"""Paginated CLI queries, opaque continuations and filters."""

import argparse
from contextlib import contextmanager
import hashlib
import json

from .api_generated import PAGE_LIMIT
from .brief import private_database
from .cli_refs import INCOMING, TypedRefs, incoming, object_arg, promise_refs
from .common import ARTICLE_RELATIONS, DISCUSSION, encode


class NoNextPage(ValueError):
    pass


class Pages:
    def __init__(self, home, scope):
        self.path = home / 'references.sqlite3'  # Keep existing private continuations; never consult refs_v2.
        self.scope = scope

    @contextmanager
    def database(self):
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS pages (query BLOB PRIMARY KEY, cursor BLOB)')
            yield db

    def page(self, action, data, after_output):
        """Bind continuation to all expanded filters. Don't store the query itself."""
        resume = data.pop('continue_page', False)
        filters = {k: v for k, v in data.items() if k != 'before'}
        query = hashlib.sha256(self.scope + encode([action, filters])).digest()
        if resume:
            with self.database() as db:
                row = db.execute('SELECT cursor FROM pages WHERE query=?', (query,)).fetchone()
                if not row:
                    raise NoNextPage
                data['before'] = json.loads(row[0])

        def remember(cursor):
            def save():
                try:
                    with self.database() as db:
                        db.execute('BEGIN IMMEDIATE')
                        if resume:
                            # Another process may already have advanced past this page.
                            if not db.execute('DELETE FROM pages WHERE query=? AND cursor=?',
                                              (query, encode(data['before']))).rowcount:
                                return
                        else:
                            db.execute('DELETE FROM pages WHERE query=?', (query,))
                        if cursor:
                            db.execute('INSERT INTO pages VALUES (?,?)', (query, encode(cursor)))
                            db.execute('''DELETE FROM pages WHERE rowid <= (
                                SELECT rowid FROM pages ORDER BY rowid DESC LIMIT 1 OFFSET 32)''')
                except OSError:
                    pass  # next_before remains usable manually.
            if after_output is None:
                save()
            else:
                after_output.append(save)
        return remember


def page_limit(value):
    if value.isascii() and value.isdecimal() and len(value) <= 3 and 1 <= int(value) <= PAGE_LIMIT:
        return int(value)
    raise argparse.ArgumentTypeError(f'请给出 1–{PAGE_LIMIT} 的整数，例如 --limit 5')


def prepare(action, data, view, page):
    previews = ('messages', 'space-messages', 'discussion')
    if view == 'brief':
        previews += ('reports', 'restrictions')
    if view in ('brief', 'scene'):
        if action in previews and not data.get('headers_only'):
            data['preview'] = True
        if page or action == 'discussion-unread':
            data.setdefault('page_size', data.get('sample', 5))
    if data.get('before') is None:
        data.pop('before', None)


def pages(commands, *, skill=False):
    for action, help_text in [('history', 'my transfers and changes in available and escrowed test G'),
                              ('reports', 'reports I filed, or all for authorized review'),
                              ('restrictions', 'my restrictions and appeals'),
                              ('fund', 'public construction fund and project budgets'),
                              ('budget', 'project balance'),
                              ('issues', 'open notices in the hall or a space'),
                              ('issue-comments', 'discussion and shared results'),
                              ('promises', 'signed declarations and guarantees'),
                              ('clauses', 'reusable forms'),
                              ('messages', 'public history, a room, or my DM with a member'),
                              ('inbox', 'my DMs and groups with unread counts, plus separate discussion and revision counts'),
                              ('pending-mail', 'only conversations with unread mail, without rosters'),
                              ('spaces', 'my current spaces, most recent join first'),
                              ('space-offers', 'pending invitations or nominations for me'),
                              ('space-messages', 'discussion since your latest join, newest first'),
                              ('drafts', 'readable manuscripts across spaces, newest first'),
                              ('draft-grants', 'check space, guild and personal access on one version I wrote'),
                              ('polls', 'list proposals in a fixed group, newest first'),
                              ('space-polls', 'list proposals since joining a space, newest first'),
                              ('my-polls', 'my pending group and space polls, nearest deadline first, or closed polls'),
                              ('people', 'find members by nickname, skill or words anywhere in a bio; profile reads the full text'),
                              ('records', 'mutually published collaboration summaries'),
                              ('work-links', 'direct visible manuscript and article references between us'),
                              ('search', 'search published article titles and bodies by literal substring'),
                              ('article-relations', 'source and articles directly citing this publication, newest first'),
                              ('revision-updates', 'my unread revisions of watched articles, newest first'),
                              ('discussions', 'recent topics on one or all published articles'),
                              ('search-discussions', 'search opening posts and replies on published articles'),
                              ('discussion-links', 'cross-article citations in discussions, both directions; follow next_before even on empty pages'),
                              ('discussion', 'opening post and replies, newest replies first'),
                              ('discussion-watches', 'my article and topic watches and author alert setting'),
                              ('discussion-updates', 'my unread discussion notices grouped by topic, newest topic first'),
                              ('invites', 'my issued invitations and their status'),
                              ('memory', 'my private entries')]:
        page = commands.add_parser(action, help=help_text)
        page.add_argument('--limit', dest='page_size', type=page_limit, metavar='N', default=argparse.SUPPRESS,
                          help=f'return at most N items (1..{PAGE_LIMIT}); repeat with --next')
        cursor = page.add_mutually_exclusive_group()
        cursor.add_argument('--before', help='manual next_before from previous page')
        cursor.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS,
                            help='continue this exact query on this device')
        if action == 'issues':
            if not skill:
                page.add_argument('--space-id', default=argparse.SUPPRESS)
            page.add_argument('--closed', action='store_true', default=argparse.SUPPRESS)
        if action == 'issue-comments':
            page.add_argument('issue_id')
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
        if action in ('article-relations', 'discussion-links'):
            page.add_argument('article_id')
        if action == 'article-relations':
            page.add_argument('--relation', choices=ARTICLE_RELATIONS, default=argparse.SUPPRESS,
                              help='only later works with this direct relation to the selected article')
        if action == 'search-discussions':
            if skill:
                page.add_argument('--keyword', required=True)
            else:
                page.add_argument('keyword', help='literal substring; follow next_before even on empty pages')
        if action == 'discussions':
            if skill:
                page.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('guild_id', 'article_id'),
                                  metavar='⟬G1⟭|⟬D5⟭', hint='请指定公会或文献。')
            else:
                page.add_argument('article_id', nargs='?', default=argparse.SUPPRESS)
            page.add_argument('--type', dest='kind', choices=DISCUSSION, default=argparse.SUPPRESS,
                              help='only topics with this author-selected label')
        if action == 'discussion':
            page.add_argument('discussion_id')
        if action == 'budget':
            page.add_argument('budget_id')
        if action == 'draft-grants':
            page.add_argument('draft_id')
        if action == 'drafts':
            if skill:
                page.add_argument('targets', action=TypedRefs, default=argparse.SUPPRESS, fields=('guild_id', 'space_id'),
                                  metavar='⟬G1⟭|⟬S2⟭', hint='请指定公会或空间。')
            else:
                page.add_argument('space_id', nargs='?', default=argparse.SUPPRESS, help='limit to one of my spaces')
            page.add_argument('--shared', action='store_true', default=argparse.SUPPRESS,
                              help='only versions their authors shared with me individually')
            page.add_argument('--citing', dest='cited_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                              help='only drafts citing a paragraph of this version')
            page.add_argument('--from', dest='parent_draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                              help='only direct continuations of this draft')
        if action == 'polls':
            page.add_argument('room_id')
        if action == 'my-polls':
            queue = page.add_mutually_exclusive_group()
            queue.add_argument('--closing-by', metavar='TIME', default=argparse.SUPPRESS,
                               help='pending polls closing at or before this time, e.g. 2030-01-02T11:00:00+08:00')
            queue.add_argument('--closed', action='store_true', default=argparse.SUPPRESS,
                               help='instead list closed and cancelled polls, most recently ended first')
        if action in ('space-messages', 'space-polls'):
            page.add_argument('space_id')
        if action in ('messages', 'drafts'):
            page.add_argument('--keyword', default=argparse.SUPPRESS,
                              help='literal body substring, ASCII case-insensitive')
        if action == 'messages':
            page.add_argument('--from', dest='sender_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                              help='only messages from this sender in the selected history')
            page.add_argument('--reply-to', dest='reply_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                              help='only direct replies in the selected history, including mine')
            page.add_argument('--items', dest='reply_items', default=argparse.SUPPRESS,
                              help='direct replies citing any of these items on --reply-to, --thread or --answers-to-mine')
            citation = page.add_mutually_exclusive_group()
            citation.add_argument('--citing', dest='cited_message_id', default=argparse.SUPPRESS,
                                  help='direct replies and explicit references to this message')
            citation.add_argument('--citing-article', dest='cited_article_id', default=argparse.SUPPRESS,
                                  help='references to this article within the selected conversation')
            page.add_argument('--quotes', action='store_true', default=argparse.SUPPRESS,
                              help='include directly quoted originals, even nonmatches; public, room or --with only, not headers')
            page.add_argument('--headers-only', action='store_true', default=argparse.SUPPRESS,
                              help='list IDs, senders, times, labels and reply links without reading message bodies')
            target = page.add_mutually_exclusive_group()
            target.add_argument('--thread', dest='thread_id', default=argparse.SUPPRESS, help='all replies in this thread')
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
                page.scope_fields = ('guild_id', 'room_id', 'member_id', 'thread_id', *INCOMING,
                                     'reply_to_id', 'cited_message_id', 'cited_article_id')
                page.scope_hint = '请指定公会 ⟬G1⟭、会话 ⟬R2⟭ 或成员 ⟬U1⟭。查原信的回复用 --reply-to ⟬M3⟭。'
        if action == 'search':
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
