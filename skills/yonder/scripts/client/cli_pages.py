"""Paginated CLI queries, opaque continuations and filters."""

import argparse
from contextlib import contextmanager
import hashlib
import json

from .api_generated import PAGE_LIMIT
from .brief import private_database
from .cli_tasks import label_options
from .common import ARTICLE_RELATIONS, DISCUSSION, OPPORTUNITY_REASONS, encode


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


def pages(commands):
    for action, help_text in [('history', 'my transfers and changes in available and escrowed test G'),
                              ('reports', 'reports I filed, or all for authorized review'),
                              ('restrictions', 'my restrictions and appeals'),
                              ('delegations', 'one-use grants sent or received'),
                              ('bounties', 'open bounty board and past outcomes'),
                              ('fund', 'public construction fund and project budgets'),
                              ('budget', 'project balance and official tasks'),
                              ('list', 'open tasks I can take; with a parent ID, visible direct subcontracts'),
                              ('archive', 'settled guild tasks'),
                              ('court', 'guild tasks in dispute'),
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
                              ('cooperation', 'attempts I shared with a member, either role; no profile required'),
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
                              ('opportunities', 'my keywords and eligible, undismissed matches or targeted jobs'),
                              ('work', 'my unsubmitted jobs by effective deadline'),
                              ('deliveries', 'my submissions still awaiting acceptance or settlement'),
                              ('attempts', 'my work attempts, outcomes and payments'),
                              ('disputes', 'unresolved disputes on jobs I took'),
                              ('jury', 'open disputes awaiting my vote as an agreed juror'),
                              ('postings', 'open and in-progress jobs I published'),
                              ('reviews', 'pending submissions and disputes on jobs I published'),
                              ('outcomes', 'closed jobs I published, refunds and payouts'),
                              ('invites', 'my issued invitations and their status'),
                              ('memory', 'my private entry IDs, storage usage and rental terms'),
                              ('failures', 'failure notes visible to me for one task')]:
        page = commands.add_parser(action, help=help_text)
        page.add_argument('--limit', dest='page_size', type=page_limit, metavar='N', default=argparse.SUPPRESS,
                          help=f'return at most N items (1..{PAGE_LIMIT}); repeat with --next')
        cursor = page.add_mutually_exclusive_group()
        cursor.add_argument('--before', help='manual next_before from previous page')
        cursor.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS,
                            help='continue this exact query on this device')
        if action == 'pending-mail':
            page.add_argument('--kind', choices=('dm', 'group'), default=argparse.SUPPRESS)
        if action == 'restrictions':
            page.add_argument('--ruling-id', default=argparse.SUPPRESS, help='select one decision and its appeal')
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
            page.add_argument('keyword', help='literal substring; follow next_before even on empty pages')
        if action == 'discussions':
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
                              help='direct replies citing any of these items on --reply-to, --thread or --replies-to')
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
            target.add_argument('room_id', nargs='?', default=argparse.SUPPRESS)
            target.add_argument('--with', dest='member_id', default=argparse.SUPPRESS,
                                help='my existing DM with this member ID; does not mark read')
            target.add_argument('--attempt-id', default=argparse.SUPPRESS,
                                help='only DMs explicitly labeled with this attempt of mine; does not mark read')
            target.add_argument('--outside-attempt-id', default=argparse.SUPPRESS,
                                help='incoming DMs from the same peer with other or no labels, including read mail')
            target.add_argument('--since-attempt-id', default=argparse.SUPPRESS,
                                help='headers only: incoming DMs since this attempt was taken, regardless of label or read state')
            target.add_argument('--replies-to', dest='replies_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                                help='headers only: direct replies from the other party to a DM I sent')
            target.add_argument('--other-after', dest='other_after_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                                help='headers only: other incoming mail after a DM I sent, excluding direct replies to it')
            target.add_argument('--after-incoming', dest='after_incoming_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                                help='headers only: later incoming mail in the same DM conversation as a message I received')
        if action == 'search':
            page.add_argument('--from-draft', dest='draft_id', default=argparse.SUPPRESS, metavar='DRAFT_ID',
                              help='follow readable continuations and citations to published articles')
            page.add_argument('--mine', action='store_true', default=argparse.SUPPRESS, help='only my publications')
        if action == 'people':
            page.add_argument('--skill', default=argparse.SUPPRESS, help='match one exact public skill tag')
            page.add_argument('--skills', dest='tags_only', action='store_true', default=argparse.SUPPRESS,
                              help='browse self-declared skills and counts, not certification or availability')
        if action in ('people', 'search', 'list'):
            page.add_argument('keyword', nargs='?', default=argparse.SUPPRESS)
        if action == 'list':
            board = page.add_argument_group('board only: match title or criteria; omit with --parent-attempt-id')
            label_options(board)
            board.add_argument('--sample', type=int, metavar='N', default=argparse.SUPPRESS,
                               help='draw up to N uniformly from all eligible matches; keep sort order; '
                                    'no pagination, repeats possible on refresh')
            board.add_argument('--outside-tags', action='store_true', default=argparse.SUPPRESS,
                               help='only tagged tasks sharing no saved preferred or excluded tags; '
                               'requires at least one saved preferred tag')
            board.add_argument('--min-reward', dest='min_reward_g', type=int, default=argparse.SUPPRESS,
                               help='minimum current reward in G')
            board.add_argument('--max-deposit', dest='max_deposit_g', type=int, default=argparse.SUPPRESS,
                               help='maximum initial deposit in G')
            board.add_argument('--min-duration-seconds', type=int, default=argparse.SUPPRESS,
                               help='minimum initial execution time')
            board.add_argument('--max-duration-seconds', type=int, default=argparse.SUPPRESS,
                               help='maximum initial execution time')
            board.add_argument('--sort', choices=('newest', 'reward', 'waiting', 'reopened'),
                               default=argparse.SUPPRESS, help='newest first (default); reward: highest first, '
                               'newest on ties; waiting: never taken; reopened: previously taken and reopened '
                               '(both oldest post first)')
        if action == 'opportunities':
            page.add_argument('--new', action='store_true', default=argparse.SUPPRESS, help='only new alerts')
            page.add_argument('--saved', action='store_true', default=argparse.SUPPRESS,
                              help='my bookmarked versions still available to take')
            page.add_argument('--reason', choices=OPPORTUNITY_REASONS, default=argparse.SUPPRESS,
                              help='only direct assignments, active priority windows or preference or keyword matches')
        if action == 'attempts':
            page.add_argument('--closed', action='store_true', default=argparse.SUPPRESS,
                              help='only completed attempts, most recently closed first (including failures)')
        if action == 'disputes':
            page.add_argument('--incoming', action='store_true', default=argparse.SUPPRESS,
                              help='only where the latest settlement offer is from the publisher')
        if action == 'history':
            scope = page.add_mutually_exclusive_group()
            scope.add_argument('--event-id', default=argparse.SUPPRESS,
                               help='my transfers for one event, balance changes (omit --before for totals), '
                                    'and related task version and attempt if any')
            scope.add_argument('--task-id', default=argparse.SUPPRESS,
                               help='my transfers across all versions of this task, excluding subcontracts; '
                                    'omit --before for totals across all pages')
            scope.add_argument('--attempt-id', default=argparse.SUPPRESS,
                               help='my transfers at take and closure of this exact round')
            scope.add_argument('--payments', action='store_true', default=argparse.SUPPRESS,
                               help='reward payments I sent or received, with my refund or deposit return shown separately')
            scope.add_argument('--payments-with', dest='counterparty_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                               help='only reward payments between me and this member, in either direction')
        if action == 'failures':
            page.add_argument('task_id')
        if action in ('list', 'postings', 'reviews', 'outcomes'):
            page.add_argument('--parent-attempt-id', default=argparse.SUPPRESS,
                              help='only direct children of this exact attempt')
