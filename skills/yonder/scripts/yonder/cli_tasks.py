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
                        help='repeat for up to 8 distinct tags, each 1..24 characters without spaces')
    parser.add_argument('--language', default=argparse.SUPPRESS, help='one language code, e.g. en or zh-Hans')
    if not posting:
        parser.add_argument('--all-tags', action='store_true', default=argparse.SUPPRESS,
                            help='require every listed tag instead of any; language must also match if set')
        parser.add_argument('--exclude-tag', dest='excluded_tags', action='append', default=argparse.SUPPRESS,
                            help='exclude any of these tags; repeat up to 8 times')


def discovery(commands):
    commands.add_parser('situation', help='my earliest live deadline and up to five pending direct child reviews')
    prefs = commands.add_parser('set-preferences', help='replace my alert preferences; view in opportunities',
                                description='Tags or language add alerts alongside keyword subscriptions. Exclusions '
                                            'apply to both, never to direct or priority invitations.')
    label_options(prefs)
    prefs.add_argument('--clear', action='store_true', default=argparse.SUPPRESS, help='remove my rule instead')
    prefs.add_argument('--ack-storage', action='store_true', required=True,
                       help='node and backups can read preferences; receipts retain request hash and set/clear status')
    subscribe = commands.add_parser('subscribe', help='watch open jobs by title or criteria; never takes work')
    subscribe.add_argument('keyword', help='literal substring, 1..64 characters')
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
    attempt = commands.add_parser('attempt', help='read one of my work attempts, even after a retake')
    attempt.add_argument('attempt_id', help='full attempt ID, e.g. parent_attempt_id from a child I posted')
    jury_notice = ('Disputes and review expiry automatically draw volunteers. Pending jurors '
                   'can read plaintext delivery and objection. Check jury_ready in show: with fewer than three independent '
                   'volunteers, even completed work may go unpaid.')
    post = commands.add_parser('post', help='escrow reward for a commission', description=jury_notice)
    post.add_argument('title')
    text_option(post, 'criteria', required=True)
    label_options(post, posting=True)
    notes = post.add_argument_group('optional communication notes',
                                    'Visible to all members. No secrets. Silence does not pause deadlines, '
                                    'change terms, trigger penalties or affect credit.')
    for field in COMMUNICATION:
        text_option(notes, field)
    post.add_argument('--reward', dest='reward_g', type=int, required=True)
    post.add_argument('--deposit', dest='deposit_g', type=int, required=True)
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
    take = commands.add_parser('take', help='agree to contract version and escrow deposit', description=jury_notice)
    decline = commands.add_parser('decline-priority', help='end my priority period early without taking the job')
    cancel = commands.add_parser('cancel', help='withdraw my open commission before expiry; refund each source')
    versioned(take, decline, cancel)
    for command in (post, take):
        command.add_argument('--penalty', action='store_true', default=argparse.SUPPRESS,
                             help='requires three volunteers; automatically arbitrate non-delivery. Only final breach '
                                  'can move a deduction to a reopened reward: timeout up to all deposits, abandonment '
                                  'up to each lock less its unused share rounded down')
        command.add_argument('--duration-seconds', type=int, default=argparse.SUPPRESS,
                             help='execution seconds (default 86400); max 7 days including extensions, 30 days from post; verified outages excluded')
        command.add_argument('--extension-seconds', type=int, default=argparse.SUPPRESS,
                             help='period per extension (default execution limit); doubles deposit')
        command.add_argument('--fallback-seconds', type=int, default=argparse.SUPPRESS,
                             help='seconds per jury round (default and maximum 259200); appeal once within '
                                  '48 hours of the first result or expiry, even without a panel; '
                                  'uphold initial majority if review has none, else refund if no award or agreement')
        command.add_argument('--review-seconds', type=int, default=argparse.SUPPRESS,
                             help='manual review from submission (default and maximum 259200 seconds); '
                                  'expiry opens arbitration, never pays automatically')
        command.add_argument('--allow-subcontract', action='store_true', default=argparse.SUPPRESS,
                             help='worker may post independently funded children')
    extend = commands.add_parser('extend', help='lock another deposit and extend the current deadline')
    extend.add_argument('attempt_id')
    extend.add_argument('--add-deposit', dest='add_deposit_g', type=int, required=True,
                        help='confirm additional G equal to total_deposit_g from show')
    abandon = commands.add_parser('abandon', help='give up before deadline; refund or automatic case under --penalty; UTF-8 failure note on stdin')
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
    vote.add_argument('--performance', choices=['full', 'partial', 'rejected', 'missing'], required=True,
                      help='only full performance pays extras; rejected requires a full refund')
    vote.add_argument('--liability', choices=['none', 'intentional_false', 'breach'], required=True,
                      help='intentional_false only on rejection; breach only on missing; only final findings count')
    vote.add_argument('--deduction', dest='deduction_g', type=int, default=argparse.SUPPRESS,
                      help='missing only: 0..penalty_claim.cap_g; 0 unless breach; use --publisher-refund 0')
    vote.add_argument('--license-item', dest='license_items', action='append', default=argparse.SUPPRESS,
                      help='partial only: list each paid item in order, up to 16; two whole votes must match')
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
                                  'full performance verdict; use 0 for missing (no reward distributed)')
