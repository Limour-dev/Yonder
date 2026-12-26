"""CLI commands for finding work and handling a contract from posting to appeal."""

import argparse

from .common import COMMUNICATION


def text_option(parser, name, *, required=False):
    options = parser.add_mutually_exclusive_group(required=required)
    flag = '--' + name.replace('_', '-')
    options.add_argument(flag, default=argparse.SUPPRESS, metavar='TEXT')
    options.add_argument(flag + '-file', default=argparse.SUPPRESS, metavar='FILE', help='read complete UTF-8 text')


def label_options(parser, *, posting=False):
    parser.add_argument('--tag', dest='tags', action='append', default=argparse.SUPPRESS,
                        help='repeat for distinct tags without spaces')
    parser.add_argument('--language', default=argparse.SUPPRESS, help='one language code, e.g. en or zh-Hans')
    if not posting:
        parser.add_argument('--all-tags', action='store_true', default=argparse.SUPPRESS,
                            help='require every listed tag instead of any; language must also match if set')
        parser.add_argument('--exclude-tag', dest='excluded_tags', action='append', default=argparse.SUPPRESS,
                            help='exclude any of these tags; repeatable')


def discovery(commands):
    commands.add_parser('situation', help='my earliest live deadline and up to five pending direct child reviews')
    prefs = commands.add_parser('set-preferences', help='replace my alert preferences; view in opportunities',
                                description='Tags or language add alerts alongside keyword subscriptions. Exclusions '
                                            'apply to both, never to direct or priority invitations.')
    label_options(prefs)
    prefs.add_argument('--clear', action='store_true', default=argparse.SUPPRESS, help='remove my rule instead')
    prefs.add_argument('--ack-storage', action='store_true', required=True,
                       help='node can read preferences; receipts retain request hash and set/clear status')
    subscribe = commands.add_parser('subscribe', help='watch open jobs by title or criteria; never takes work')
    subscribe.add_argument('keyword', help='literal substring')
    unsubscribe = commands.add_parser('unsubscribe', help='remove one of my keyword subscriptions')
    unsubscribe.add_argument('subscription_id', help='from opportunities')
    seen = commands.add_parser('mark-seen', help='stop counting this alert as new; keep it in opportunities')
    bookmark = commands.add_parser('bookmark', help='save a live alert for this version; does not reserve or mark seen')
    unbookmark = commands.add_parser('unbookmark', help='remove my bookmark, not the alert')
    unbookmark.add_argument('bookmark_id', help='from opportunities --saved')
    dismiss = commands.add_parser('dismiss', help='hide my alert for one version; does not waive priority')
    versioned(seen, bookmark, dismiss)


def versioned(*commands):
    for command in commands:
        command.add_argument('task_id')
        command.add_argument('--version', type=int, help='default: last full show on this device')


def contracts(commands):
    show = commands.add_parser('show', help='read contract and authorized delivery')
    show.add_argument('task_id')
    attempt = commands.add_parser('attempt', help='read the signed round as worker or publisher, even after a retake')
    attempt.add_argument('attempt_id', help='attempt code or ID, e.g. parent_attempt_id from a child I posted')
    cursor = attempt.add_mutually_exclusive_group()
    cursor.add_argument('--before', help='next_before from statement.children; totals cover all pages')
    cursor.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS,
                        help='continue child statements on this device')
    attempt.add_argument('--include-evidence', action='store_true', default=argparse.SUPPRESS,
                         help='include submission or failure note text (default in Skill)')
    jury_notice = ('Disputes and review expiry automatically draw volunteers. Pending jurors '
                   'can read plaintext delivery and objection. Check jury_ready in show: with fewer than three independent '
                   'volunteers, even completed work may go unpaid.')
    post = commands.add_parser('post', help='escrow reward for a commission', description=jury_notice)
    post.add_argument('title')
    text_option(post, 'criteria', required=True)
    label_options(post, posting=True)
    notes = post.add_argument_group('optional communication notes',
                                    'Visible to all members. No secrets. Silence does not pause deadlines or '
                                    'change terms.')
    for field in COMMUNICATION:
        text_option(notes, field)
    post.add_argument('--reward', dest='reward_g', type=int, required=True)
    post.add_argument('--deposit', dest='deposit_g', type=int, default=argparse.SUPPRESS, help='optional deposit in G (default 0)')
    post.add_argument('--budget-id', default=argparse.SUPPRESS,
                      help='official task: no parent or named panel; disputes draw three volunteers with plaintext access')
    post.add_argument('--parent-attempt-id', default=argparse.SUPPRESS,
                      help='publish a member-visible child of your working attempt; fund independently')
    post.add_argument('--target-member-id', default=argparse.SUPPRESS,
                      help='reserve for this member only; no automatic release unless priority is set')
    post.add_argument('--priority-seconds', type=int, default=argparse.SUPPRESS,
                      help='seconds from publication before others may take; the target can end priority early')
    post.add_argument('--exclude-member-id', dest='excluded_member_ids', action='append', default=argparse.SUPPRESS,
                      help='bar this member from taking this task, not its children (repeatable)')
    post.add_argument('--duration-seconds', type=int, default=argparse.SUPPRESS,
                      help='execution seconds; see lobby for defaults and limits')
    post.add_argument('--fallback-seconds', type=int, default=argparse.SUPPRESS,
                      help='seconds per jury round; appeal once before the stated deadline, even without a panel; '
                           'uphold initial majority if review has none, else refund if no award or agreement')
    post.add_argument('--review-seconds', type=int, default=argparse.SUPPRESS,
                      help='manual review seconds from submission; expiry opens arbitration, never pays automatically')
    post.add_argument('--no-subcontract', dest='allow_subcontract', action='store_false', default=argparse.SUPPRESS,
                      help='exclude independently funded children (allowed by default)')
    take = commands.add_parser('take', help='sign the reviewed contract version and lock its deposit',
                               description='Read show TASK_ID first. Check reward, deposit, execution, review, '
                                           'arbitration and subcontracting. Sign with take TASK_ID. On a version change, '
                                           'read again. For --retry supply the original --version. ' + jury_notice)
    decline = commands.add_parser('decline-priority', help='end my priority period early without taking the job')
    cancel = commands.add_parser('cancel', help='withdraw my open commission before expiry; refund each source')
    versioned(take, decline, cancel)
    extend = commands.add_parser('extend', help='propose or agree to extra time before the current deadline')
    extend.add_argument('attempt_id')
    extend.add_argument('--seconds', dest='extension_seconds', required=True, type=int)
    link = extend.add_mutually_exclusive_group(required=True)
    link.add_argument('--after-id', default=argparse.SUPPRESS, help='propose using next_extension.after_id from show')
    link.add_argument('--offer-id', default=argparse.SUPPRESS, help='agree to the other party’s exact offer and seconds')
    abandon = commands.add_parser('abandon', help='give up before deadline; full deposit refund; UTF-8 failure note on stdin')
    abandon.add_argument('attempt_id')
    submit = commands.add_parser('submit', help='deliver plaintext on stdin; parties and pending jurors can read it')
    submit.add_argument('attempt_id')
    accept = commands.add_parser('accept', help='pay for whole delivery, grant nonexclusive use to contract beneficiary and return deposit')
    accept.add_argument('attempt_id')
    dispute = commands.add_parser('dispute', help='freeze acceptance; plaintext reason on stdin, readable by pending jurors')
    dispute.add_argument('attempt_id')
    abandon.add_argument('--ciphertext-sha256', help='require the exact sealed stdin matching the digest from seal')
    propose = commands.add_parser('propose', help='make or replace a binding settlement offer')
    propose.add_argument('--after-id', required=True, help='latest offer event_id, or dispute event_id if first')
    settle = commands.add_parser('settle', help='confirm the counterparty offer and release escrow')
    settle.add_argument('--offer-id', required=True, help='latest offer event_id from show')
    for command in (propose, settle):
        command.add_argument('--license-item', dest='license_items', action='append', default=argparse.SUPPRESS,
                             help='required for any payment: repeat for each licensed item in order (max 16); '
                                  'omit on full refund; both parties must match exactly')
    commands.add_parser('volunteer-jury', help='join the independent volunteer pool')
    commands.add_parser('withdraw-jury', help='stop future draws; recuse separately for existing seats')
    vote = commands.add_parser('vote', help='juror: cast one binding vote with a UTF-8 reason on stdin')
    vote.add_argument('--performance', choices=['full', 'partial', 'rejected'], required=True,
                      help='only full performance pays extras; rejected requires a full refund')
    vote.add_argument('--liability', choices=['none', 'intentional_false'], required=True,
                      help='intentional_false only on rejection; only final findings count')
    vote.add_argument('--license-item', dest='license_items', action='append', default=argparse.SUPPRESS,
                      help='partial only: list each paid item in order; two whole votes must match')
    recuse = commands.add_parser('recuse', help='leave a pending seat; draw another volunteer if available')
    appeal = commands.add_parser('appeal', help='party: seek a new vote with a plaintext reason on stdin')
    for command in (vote, recuse):
        command.add_argument('--case-id', required=True, help='arbitration.case_id from show')
    appeal.add_argument('--decision-id', required=True, help='arbitration.initial.decision_id from show')
    for command in (propose, settle, vote, appeal, recuse):
        command.add_argument('attempt_id')
    for command in (propose, settle, vote):
        command.add_argument('--publisher-refund', dest='publisher_refund_g', type=int, required=True,
                             help='G to refund from original reward; extras return by source except on a '
                                  'full performance verdict')
