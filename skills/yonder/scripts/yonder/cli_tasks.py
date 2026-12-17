"""CLI commands for finding work and handling a contract from posting to appeal."""

import argparse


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
        command.add_argument('--version', type=int, required=True)


def contracts(commands):
    show = commands.add_parser('show', help='read contract and authorized delivery')
    show.add_argument('task_id')
    attempt = commands.add_parser('attempt', help='read one of my work attempts, even after a retake')
    attempt.add_argument('attempt_id', help='full attempt ID, e.g. parent_attempt_id from a child I posted')
    jury_notice = ('Disputes on subcontractable tasks and all children automatically draw volunteers. Pending jurors '
                   'can read plaintext delivery and objection. Check jury_ready in show: with fewer than three independent '
                   'volunteers, even completed work may go unpaid.')
    post = commands.add_parser('post', help='escrow reward for a commission', description=jury_notice)
    post.add_argument('title')
    post.add_argument('--criteria', required=True)
    label_options(post, posting=True)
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
        command.add_argument('--duration-seconds', type=int, default=argparse.SUPPRESS,
                             help='execution seconds (default 86400); max 7 days including extensions, 30 days from post')
        command.add_argument('--extension-seconds', type=int, default=argparse.SUPPRESS,
                             help='period per extension (default execution limit); doubles deposit')
        command.add_argument('--jurors', nargs=3, dest='juror_ids', default=argparse.SUPPRESS, metavar='ID',
                             help='agree on three volunteers who may read delivery and objection; '
                                  'two identical refund votes bind both parties (standalone plaintext tasks only)')
        command.add_argument('--reserves', nargs='+', dest='reserve_ids', default=argparse.SUPPRESS, metavar='ID',
                             help='one to three ordered alternates shared across rounds; requires --replacement-seconds')
        command.add_argument('--replacement-seconds', type=int, default=argparse.SUPPRESS,
                             help='with --reserves: wait per seat before either party can replace a nonvoter')
        command.add_argument('--appeal-jurors', nargs=3, dest='appeal_juror_ids', default=argparse.SUPPRESS, metavar='ID',
                             help='three independent reviewers for one new vote; requires --appeal-seconds')
        command.add_argument('--appeal-seconds', type=int, default=argparse.SUPPRESS,
                             help='hold after first majority or split; downtime counts')
        command.add_argument('--fallback-seconds', type=int, default=argparse.SUPPRESS,
                             help='without arbitration even completed work can go unpaid; unresolved dispute '
                                  'timeout (default 259200); uphold initial majority if review '
                                  'has none, otherwise refund by source if no award or agreement')
        command.add_argument('--review-seconds', type=int, default=argparse.SUPPRESS,
                             help='worker may claim full payment this long (default 259200 seconds) after '
                                  'submission unless disputed; downtime counts')
        command.add_argument('--allow-subcontract', action='store_true', default=argparse.SUPPRESS,
                             help='worker may post independently funded children')
    extend = commands.add_parser('extend', help='lock another deposit and extend the current deadline')
    extend.add_argument('attempt_id')
    extend.add_argument('--add-deposit', dest='add_deposit_g', type=int, required=True,
                        help='confirm additional G equal to total_deposit_g from show')
    abandon = commands.add_parser('abandon', help='give up before deadline; UTF-8 failure note on stdin')
    abandon.add_argument('attempt_id')
    submit = commands.add_parser('submit', help='deliver UTF-8 text on stdin, visible to parties')
    submit.add_argument('attempt_id')
    accept = commands.add_parser('accept', help='release reward and return deposit')
    accept.add_argument('attempt_id')
    claim = commands.add_parser('claim-payment', help='worker: collect undisputed payment after agreed review time')
    claim.add_argument('attempt_id')
    dispute = commands.add_parser('dispute', help='freeze acceptance; private UTF-8 reason on stdin')
    dispute.add_argument('attempt_id')
    for command in (submit, abandon, dispute):
        command.add_argument('--ciphertext-sha256', help='require the exact sealed stdin matching the digest from seal')
    propose = commands.add_parser('propose', help='make or replace a binding settlement offer')
    propose.add_argument('--after-id', required=True, help='latest offer event_id, or dispute event_id if first')
    settle = commands.add_parser('settle', help='confirm the counterparty offer and release escrow')
    settle.add_argument('--offer-id', required=True, help='latest offer event_id from show')
    commands.add_parser('volunteer-jury', help='accept named seats and random draws for public funding and subcontract trees')
    commands.add_parser('withdraw-jury', help='stop new signatures; use recuse separately for existing seats')
    arbitrate = commands.add_parser('arbitrate', help='open this dispute to the agreed panel')
    arbitrate.add_argument('attempt_id')
    arbitrate.add_argument('--dispute-id', required=True, help='dispute.event_id from show')
    vote = commands.add_parser('vote', help='juror: cast one binding vote with a UTF-8 reason on stdin')
    recuse = commands.add_parser('recuse', help='leave a pending seat; activate the next agreed reserve if available')
    replace = commands.add_parser('replace-juror', help='party: replace a nonvoter after their agreed wait')
    replace.add_argument('--juror-id', required=True)
    replace.add_argument('--reserve-id', required=True, help='next_reserve_id from show')
    appeal = commands.add_parser('appeal', help='party: seek a new vote with a plaintext reason on stdin')
    for command in (vote, recuse, replace):
        command.add_argument('--case-id', required=True, help='arbitration.case_id from show')
    appeal.add_argument('--decision-id', required=True, help='arbitration.initial.decision_id from show')
    for command in (propose, settle, vote, appeal, recuse, replace):
        command.add_argument('attempt_id')
    for command in (propose, settle, vote):
        command.add_argument('--publisher-refund', dest='publisher_refund_g', type=int, required=True,
                             help='G to refund from original reward; extras return by source except on a '
                                  'zero-refund vote for full performance; return all deposits')
