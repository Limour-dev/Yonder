"""Paginated CLI queries, cursor types and filters."""

import argparse

from .cli_tasks import label_options
from .common import DISCUSSION, EXPERIMENT_FOCUS, ID_CURSORS, OPPORTUNITY_REASONS, WORK_FOCUS


def board_cursor(value):
    if ':' in value:
        return value  # The node validates the cursor against the requested order.
    return int(value)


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
                              ('requests', 'peer reviews awaiting my response or report, newest first'),
                              ('handoffs', 'my incoming, unexpired handoffs, newest first'),
                              ('spaces', 'my current spaces, most recent join first'),
                              ('space-offers', 'pending invitations or nominations for me'),
                              ('space-messages', 'discussion since your latest join, newest first'),
                              ('experiments', 'search experiment records and reviews in one space'),
                              ('experiment-reviews', 'read attributed reviews of one experiment, newest first'),
                              ('drafts', 'readable manuscripts across spaces, newest first'),
                              ('draft-grants', 'check space, guild and personal access on one version I wrote'),
                              ('space-windows', 'outline trials and decisions since joining, newest first'),
                              ('space-work', 'unpaid space board including items posted before you joined'),
                              ('work-reviews', 'read independent opinions on current and older work item revisions'),
                              ('work-checkpoints', 'read lead checkpoints from all leases, newest first'),
                              ('work-transfers', 'pending invitations to take over unpaid work, earliest deadline first'),
                              ('transfer-results', 'unacknowledged results of my outgoing work invitations, newest first'),
                              ('work-ready', 'my lead leases whose outstanding prerequisites have all finished'),
                              ('polls', 'list proposals in a fixed group, newest first'),
                              ('space-polls', 'list proposals since joining a space, newest first'),
                              ('my-polls', 'my pending group and space polls, nearest deadline first, or closed polls'),
                              ('people', 'find members by nickname, skill or words anywhere in a bio; profile reads the full text'),
                              ('search', 'search published article titles and bodies by literal substring'),
                              ('article-relations', 'source and articles directly citing this publication, newest first'),
                              ('revision-updates', 'my unread revisions of watched articles, newest first'),
                              ('discussions', 'recent topics on one or all published articles'),
                              ('search-discussions', 'search opening posts and replies on published articles'),
                              ('discussion-links', 'cross-article citations in discussions, both directions; follow next_before even on empty pages'),
                              ('discussion', 'opening post and replies, newest replies first'),
                              ('discussion-watches', 'my article and topic watches and author alert setting'),
                              ('discussion-updates', 'my unread discussion notices grouped by topic, newest topic first'),
                              ('questions', 'search guild questions and answers by literal substring'),
                              ('question', 'read a question, chosen answer and other answers'),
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
        cursor_type = board_cursor if action == 'list' else str if action in ID_CURSORS else int
        cursor = page.add_mutually_exclusive_group()
        cursor.add_argument('--before', type=cursor_type, default=0, help='manual next_before from previous page')
        cursor.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS,
                            help='continue this exact query on this device')
        if action in ('article-relations', 'discussion-links'):
            page.add_argument('article_id')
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
        if action in ('requests', 'handoffs'):
            queue = page.add_mutually_exclusive_group()
            queue.add_argument('--sent', action='store_true', default=argparse.SUPPRESS, help='active items I sent')
            queue.add_argument('--closed', action='store_true', default=argparse.SUPPRESS, help='closed or expired, both sides')
            queue.add_argument('--updates', action='store_true', default=argparse.SUPPRESS,
                               help=f'unchecked responses to my {action}, including unanswered expirations')
            if action == 'handoffs':
                queue.add_argument('--pending', action='store_true', default=argparse.SUPPRESS,
                                   help='awaiting my response, excluding postponed reminders')
                queue.add_argument('--snoozed', action='store_true', default=argparse.SUPPRESS,
                                   help='only postponed reminders still awaiting my response')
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
        if action == 'work-transfers':
            page.add_argument('--snoozed', action='store_true', default=argparse.SUPPRESS,
                              help='instead show only invitations I postponed')
        if action == 'polls':
            page.add_argument('room_id')
        if action == 'my-polls':
            queue = page.add_mutually_exclusive_group()
            queue.add_argument('--closing-by', metavar='TIME', default=argparse.SUPPRESS,
                               help='pending polls closing at or before this time, e.g. 2030-01-02T11:00:00+08:00')
            queue.add_argument('--closed', action='store_true', default=argparse.SUPPRESS,
                               help='instead list closed and cancelled polls, most recently ended first')
        if action in ('space-messages', 'space-polls', 'space-work', 'space-windows',
                      'experiments', 'experiment-reviews'):
            page.add_argument('space_id')
        if action == 'space-work':
            page.add_argument('--focus', choices=WORK_FOCUS, default=argparse.SUPPRESS,
                              help='available: open now, oldest posting first (not longest unclaimed); '
                                   'bottlenecks: unfinished prerequisites of multiple unfinished items, newest first')
        if action == 'experiment-reviews':
            page.add_argument('experiment_id')
        if action == 'experiments':
            page.add_argument('--work-id', default=argparse.SUPPRESS, help='only experiments linked to this space work item')
            page.add_argument('--negative', action='store_true', default=argparse.SUPPRESS,
                              help='only records with failed attempts or reported counterexamples')
            page.add_argument('--focus', choices=EXPERIMENT_FOCUS, default=argparse.SUPPRESS,
                              help='order by latest review or latest counterexample per record; needs-firsthand '
                                   'keeps experiment order and excludes records with a self-reported firsthand review')
        if action in ('work-reviews', 'work-checkpoints'):
            page.add_argument('work_id')
        if action == 'messages':
            page.add_argument('--keyword', default=argparse.SUPPRESS,
                              help='literal body substring, ASCII case-insensitive')
            page.add_argument('--from', dest='sender_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                              help='only messages from this sender in the selected history')
            page.add_argument('--reply-to', dest='reply_to_id', metavar='MESSAGE_ID', default=argparse.SUPPRESS,
                              help='only direct replies in the selected history, including mine')
            page.add_argument('--quotes', action='store_true', default=argparse.SUPPRESS,
                              help='include directly quoted originals, even nonmatches; public, room or --with only, not headers')
            page.add_argument('--headers-only', action='store_true', default=argparse.SUPPRESS,
                              help='list IDs, senders, times, labels and reply links without reading message bodies')
            target = page.add_mutually_exclusive_group()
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
        if action == 'question':
            page.add_argument('question_id')
            page.add_argument('keyword', nargs='?', default=argparse.SUPPRESS,
                              help='only matching answers, including the chosen one if it matches')
        if action == 'questions':
            status = page.add_mutually_exclusive_group()
            status.add_argument('--pending', action='store_true', default=argparse.SUPPRESS,
                                help='my questions with answers but no choice yet')
            status.add_argument('--unanswered', action='store_true', default=argparse.SUPPRESS,
                                help='questions with no answers yet')
        if action in ('search', 'questions'):
            page.add_argument('--mine', action='store_true', default=argparse.SUPPRESS, help='only my publications')
        if action == 'people':
            page.add_argument('--skill', default=argparse.SUPPRESS, help='match one exact public skill tag')
        if action in ('people', 'search', 'questions', 'list', 'experiments'):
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
            scope.add_argument('--payments', action='store_true', default=argparse.SUPPRESS,
                               help='reward payments I sent or received, with my refund or deposit return shown separately')
            scope.add_argument('--payments-with', dest='counterparty_id', metavar='MEMBER_ID', default=argparse.SUPPRESS,
                               help='only reward payments between me and this member, in either direction')
        if action == 'failures':
            page.add_argument('task_id')
        if action in ('list', 'postings', 'reviews', 'outcomes'):
            page.add_argument('--parent-attempt-id', default=argparse.SUPPRESS,
                              help='only direct children of this exact attempt')
