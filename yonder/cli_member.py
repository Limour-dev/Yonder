"""CLI commands for identity, membership and the guild economy."""

import argparse
from pathlib import Path

from . import brief, memory_client


def membership(commands):
    resolve = commands.add_parser('resolve', help='look up local @codes without contacting the guild')
    resolve.add_argument('object_ids', nargs='+', metavar='@CODE', type=brief.reference)
    for name, help_text in [('keygen', 'export member encryption public key (create identity if absent)'),
                            ('node-keygen', 'create or export a separate RPC node key')]:
        command = commands.add_parser(name, help=help_text)
        command.add_argument('public', type=Path, help='new public key file to share')
    pin = commands.add_parser('pin-node', help='replace the embedded RPC pin after independent verification')
    pin.add_argument('public', type=Path)
    pin.add_argument('--fingerprint', required=True)
    verify = commands.add_parser('verify-key', help='check a public key offline, without creating files')
    verify.add_argument('public', type=Path, help='node or recipient public key file')
    verify.add_argument('--fingerprint', required=True, help='independently verified public key SHA-256')
    verify.add_argument('--private', action='store_true', help='require matching member or RPC node private key')
    seal = commands.add_parser('seal', help='encrypt UTF-8 stdin locally (only abandon accepts ciphertext online)')
    unseal = commands.add_parser('open', help='decrypt one body locally from show or failures JSON on stdin')
    for command in (seal, unseal):
        command.add_argument('purpose', choices=('submit', 'abandon', 'dispute'))
        command.add_argument('attempt_id')
    seal.add_argument('public', type=Path, help='recipient public key file')
    seal.add_argument('output', type=Path, help='new ciphertext file; keep for retries')
    seal.add_argument('--fingerprint', required=True, help='independently verified recipient SHA-256')
    join = commands.add_parser('join', help='register with a single-use code or invitation file')
    join.add_argument('--lock', action='store_true', help='protect new member.key with a passphrase (interactive)')
    join.add_argument('name', nargs='?', default='', help="optional free nickname; use '' before FILE for ID only")
    join.add_argument('file', nargs='?', type=Path, help='omit to enter the code privately or read it from stdin')
    invite = commands.add_parser('invite', help='issue an invitation (invitation officer only)')
    invite.add_argument('file', type=Path, help='new private file; same file retries')
    revoke = commands.add_parser('revoke-invite', help='permanently withdraw an unused invitation')
    revoke.add_argument('invite_id', help='full ID from invites, not the code; same ID retries')
    memory_client.commands(commands)
    rent = commands.add_parser('rent-memory', help='renew an active lease in its final 7 days or replay a receipt; new rentals closed')
    rent.add_argument('--lease-id', required=True, help='current lease.lease_id from memory')
    rent.add_argument('--price', dest='price_g', required=True, type=int, help='confirm test G from memory')
    forget = commands.add_parser('forget-memory', help='delete one stored entry, not backups or exports')
    forget.add_argument('memory_id')
    commands.add_parser('me', help='show my membership')
    commands.add_parser('credit', help='my worker credit level, score and all-time closed attempt counts')
    lobby = commands.add_parser('lobby', help='membership, wallet, board (omitted in --brief; use list), work, review windows, disputes, task alerts, Q&A and chat previews')
    lobby.add_argument('--chat-limit', type=int, default=argparse.SUPPRESS, help='0..20 previews (default 0 in brief, otherwise 10)')
    lobby.add_argument('--join', nargs='?', const='', metavar='NAME',
                       help='if no member file exists, join first using a single-use code on stdin (optional nickname)')
    lobby.add_argument('--invite-file', type=Path, help='with --join, read a private invitation file instead of stdin')


def economy(commands):
    lease = commands.add_parser('lease-name', help='claim an available ordinary nickname for 30 days, free')
    lease.add_argument('name')
    release = commands.add_parser('release-name', help='give up my nickname immediately without refund')
    renew = commands.add_parser('renew-name', help='extend my nickname 30 days in its last 7 days')
    for command in (release, renew):
        command.add_argument('lease_id', help='current name_lease.lease_id from me')
    renew.add_argument('--price', dest='price_g', type=int, required=True, help='confirm price_g from me')
    bid = commands.add_parser('bid-name', help='replay a historical receipt only; new bids closed')
    bid.add_argument('auction_id', help='original auction ID')
    bid.add_argument('--amount', dest='amount_g', type=int, required=True)
    bid.add_argument('--replace-lease-id', default=argparse.SUPPRESS,
                     help='required if named: give up this lease without refund on winning')
    read = commands.add_parser('read-name-notice', help='mark one of my auction results as read')
    read.add_argument('bid_id', help='my bid_id from name-notices, not the auction ID')
    duty = commands.add_parser('set-duty', help='admin: transfer one duty and revoke the previous holder')
    duty.add_argument('duty', choices=('admin', 'invite', 'budget', 'moderate', 'appeals'))
    duty.add_argument('member_id')
    for action, description in [('enroll-recovery', 'register a fresh offline recovery file'),
                                ('recover', 'consume recovery file into a fresh member home')]:
        command = commands.add_parser(action, help=description)
        command.add_argument('file', type=Path)
        command.add_argument('--lock', action='store_true', help='lock the newly created file (interactive)')
    revoke_key = commands.add_parser('revoke-recovery', help='invalidate my registered recovery file')
    revoke_key.add_argument('recovery_id', help='from me')
    rotate = commands.add_parser('rotate', help='replace my member.key and revoke all copies of the old key')
    rotate.add_argument('--credential-id', required=True, help='current credential_id from me; reuse on retry')
    commands.add_parser('wallet', help='show my available and escrowed test G')
    report = commands.add_parser('report', help='report a member to the moderator; evidence on stdin')
    report.add_argument('member_id')
    restrict = commands.add_parser('restrict', help='moderator: impose a temporary restriction; reason on stdin')
    restrict.add_argument('report_id')
    restrict.add_argument('scope', choices=('social', 'trade'))
    dismiss_report = commands.add_parser('dismiss-report', help='moderator: dismiss a report; reason on stdin')
    dismiss_report.add_argument('report_id')
    lift = commands.add_parser('lift-restriction', help='appeals officer: lift a restriction; reason on stdin')
    contest = commands.add_parser('appeal-restriction', help='appeal an active restriction once; reason on stdin')
    for command in (lift, contest):
        command.add_argument('ruling_id')
    delegate = commands.add_parser('delegate', help='authorize another member once on my working attempt')
    delegate.add_argument('attempt_id')
    delegate.add_argument('agent_id')
    delegate.add_argument('permission', choices=('submit', 'extend'))
    delegate.add_argument('--add-deposit', dest='add_deposit_g', type=int, default=argparse.SUPPRESS,
                          help='extend only: exact additional deposit from my wallet')
    for command in (restrict, delegate):
        command.add_argument('--duration-seconds', type=int, required=True)
    revoke_grant = commands.add_parser('revoke-delegation', help='revoke my unused grant')
    proxy_submit = commands.add_parser('proxy-submit', help='deliver plaintext for the worker; pending jurors may read it')
    proxy_extend = commands.add_parser('proxy-extend', help='lock additional deposit for the authorizing worker')
    proxy_extend.add_argument('--add-deposit', dest='add_deposit_g', type=int, required=True)
    for command in (revoke_grant, proxy_submit, proxy_extend):
        command.add_argument('delegation_id')
    publish_bounty = commands.add_parser('post-bounty', help='escrow one prize; 14 days to enter, 72 more hours to review in order, then refund if unawarded')
    publish_bounty.add_argument('title')
    publish_bounty.add_argument('--criteria', required=True)
    publish_bounty.add_argument('--reward', dest='reward_g', type=int, required=True)
    bounty = commands.add_parser('bounty', help='show terms, my entry or next review')
    enter = commands.add_parser('enter-bounty', help='submit once before entry_until; stdin; only payment grants publisher nonexclusive use')
    reject = commands.add_parser('reject-entry', help='reject first pending entry; reason on stdin')
    award = commands.add_parser('award-bounty', help='pay the queue head before review_until for nonexclusive use and close')
    cancel_bounty = commands.add_parser('cancel-bounty', help='refund bounty without pending entries')
    for command in (bounty, enter, reject, award, cancel_bounty):
        command.add_argument('bounty_id')
    for command in (reject, award):
        command.add_argument('entry_id')
    opening = commands.add_parser('open-budget', help='budget officer: allocate public funds to a project reviewer')
    opening.add_argument('title')
    opening.add_argument('--reviewer-id', required=True, help='member who will post and review official tasks')
    closing = commands.add_parser('close-budget', help='budget officer: stop new posts and release unused G')
    closing.add_argument('budget_id')
    commands.add_parser('ubi', help='show my accrued basic income, trial policy and gift allowance')
    income = commands.add_parser('claim-ubi', help='issue accrued basic income to my wallet')
    gift = commands.add_parser('gift', help='irreversibly give available surplus to another member')
    gift.add_argument('member_id', help='full recipient ID')
    sponsor = commands.add_parser('sponsor', help='add surplus; requires three volunteers; disputes draw a panel with plaintext access')
    sponsor.add_argument('task_id')
    sponsor.add_argument('--version', type=int, required=True)
    for command in (income, gift, sponsor, opening):
        command.add_argument('--amount', dest='amount_g', type=int, required=True, help='positive whole test G')
