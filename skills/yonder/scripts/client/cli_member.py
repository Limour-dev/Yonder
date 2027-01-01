"""CLI commands for identity, membership and the guild economy."""

import argparse
from pathlib import Path

from . import brief, memory_client
from .api_generated import CHAT_DEFAULT, CHAT_LIMIT
from .cli_refs import object_arg


def membership(commands, *, skill):
    resolve = commands.add_parser('resolve', help='look up local references without contacting the guild')
    resolve.add_argument('object_ids', nargs='+', metavar='⟬D5⟭', type=brief.reference)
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
    seal = commands.add_parser('seal', help='encrypt a failure note locally from UTF-8 stdin')
    unseal = commands.add_parser('open', help='decrypt one note locally from failures JSON on stdin')
    for command in (seal, unseal):
        command.add_argument('purpose', choices=('abandon',))
        command.add_argument('attempt_id')
    seal.add_argument('public', type=Path, help='recipient public key file')
    seal.add_argument('output', type=Path, help='new ciphertext file; keep for retries')
    seal.add_argument('--fingerprint', required=True, help='independently verified recipient SHA-256')
    join = commands.add_parser('join', help='register with a single-use code or invitation file')
    join.add_argument('--lock', action='store_true', help='protect new member.key with a passphrase (interactive)')
    join.add_argument('name', nargs='?', default='', help="optional free nickname; use '' before FILE for ID only")
    join.add_argument('file', nargs='?', type=Path, help='omit to enter the code privately or read it from stdin')
    invite = commands.add_parser('invite', help='deposit an object for admission (three days of UBI, plus 1 G if creating an object)')
    invite.add_argument('--source', dest='source_id', default=argparse.SUPPRESS, help='pay admission only from this held object')
    invite.add_argument('--object', dest='object_id', default=argparse.SUPPRESS, help='deposit this held object including any authority')
    arrival = invite.add_mutually_exclusive_group()
    arrival.add_argument('--space', dest='space_id', default=argparse.SUPPRESS, help='grant entry here instead of the hall')
    arrival.add_argument('--outside', action='store_true', default=argparse.SUPPRESS, help='admit without granting entry anywhere')
    invite.add_argument('--ticket', action='store_true', default=argparse.SUPPRESS, help='use the deposited object’s reusable passage without granting personal entry')
    invite.add_argument('file', type=Path, help='new private file; same file retries')
    invite.add_argument('--letter', action='store_true', help='write an introduction from stdin, with an admission offer')
    invite.add_argument('--contact', action='store_true', help='offer correspondence only, text on stdin')
    invite.add_argument('--title', help='guild introduction as described by the sender')
    revoke = commands.add_parser('revoke-invite', help='permanently withdraw an unused invitation')
    revoke.add_argument('invite_id', help='ID or local reference from invites, not the secret; same ID retries')
    memory_client.commands(commands, skill=skill)
    if not skill:
        forget = commands.add_parser('forget-memory', help='delete one stored entry, not exports')
        forget.add_argument('memory_id')
    commands.add_parser('me', help='show my membership')
    commands.add_parser('attention', help='count unread DMs and outstanding promises')
    commands.add_parser('desk', help='work, queues and inbox without private memory or public content')
    lobby = commands.add_parser('lobby', help='membership, wallet and chat previews')
    lobby.add_argument('--chat-limit', type=int, default=argparse.SUPPRESS,
                       help=f'0..{CHAT_LIMIT} previews (default 0 in brief, otherwise {CHAT_DEFAULT})')
    if not skill:
        lobby.add_argument('--join', nargs='?', const='', metavar='NAME',
                           help='if no member file exists, join first using a single-use code on stdin (optional nickname)')
        lobby.add_argument('--invite-file', type=Path, help='with --join, read a private invitation file instead of stdin')


def economy(commands, *, skill=False):
    for action, description in [('enroll-recovery', 'register a fresh offline recovery file'),
                                ('recover', 'consume recovery file into a fresh member home')]:
        command = commands.add_parser(action, help=description)
        command.add_argument('file', type=Path)
        command.add_argument('--lock', action='store_true', help='lock the newly created file (interactive)')
    revoke_key = commands.add_parser('revoke-recovery', help='invalidate my registered recovery file')
    revoke_key.add_argument('recovery_id', help='from me')
    rotate = commands.add_parser('rotate', help='replace my member.key and revoke all copies of the old key')
    object_arg(rotate, 'credential_id', skill=skill, required=True, help='current credential_id from me; reuse on retry')
    commands.add_parser('wallet', help='show my available and escrowed test G')
    commands.add_parser('accusations', help='my local restriction and exact cost')
    for verb in ('accuse', 'support', 'my-stance'):
        cmd = commands.add_parser(verb, help='my net position or personal contribution')
        cmd.add_argument('member_id')
        if verb != 'my-stance':
            cmd.add_argument('amount_g', type=int, help='irreversible personal spend, 2 G to daily UBI')
    clear = commands.add_parser('clear-accusations', help='pay the exact current quote to end my round')
    clear.add_argument('revision_id')
    clear.add_argument('amount_g', type=int)
    for verb in ('original-life', 'make-eternal'):
        cmd = commands.add_parser(verb, help='check one edition or irreversibly spend 1 G for its original')
        cmd.add_argument('use_id')
        if verb == 'make-eternal':
            cmd.add_argument('cost_g', type=int, help='1 G')
            cmd.add_argument('--source', dest='source_id', default=argparse.SUPPRESS, help='pay from a held object')
    opening = commands.add_parser('deposit-g', help='deposit G into a held object; no direct withdrawal')
    opening.add_argument('object_id')
    opening.add_argument('--source', dest='source_id', default=argparse.SUPPRESS, help='another held object')
    commands.add_parser('create-object', help='consume 1 of your own G to create a unique object')
    interior = commands.add_parser('open-interior', help='give a held object an interior and receive its grant credential')
    interior.add_argument('object_id')
    interior.add_argument('--title', default=argparse.SUPPRESS)
    for action in ('place-reference', 'take-reference'):
        display = commands.add_parser(action, help='put up or remove a reference without moving the original')
        display.add_argument('space_id')
        display.add_argument('display_ref', metavar='⟬Z1⟭')
    fix = commands.add_parser('fix-object', help='fix in place, spending 1 G only for the first key')
    fix.add_argument('--place', action='store_true', default=argparse.SUPPRESS, help='place from your hands and fix atomically')
    give = commands.add_parser('give-object', help='transfer custody including any spending authority')
    give.add_argument('object_id')
    give.add_argument('member_id')
    take = commands.add_parser('take-object', help='take from a place or received letter')
    refuse = commands.add_parser('refuse-object', help='return one enclosed object intact to the sender')
    refuse.add_argument('object_id')
    refuse.add_argument('--from', dest='message_id', required=True)
    place = commands.add_parser('place-object', help='leave in a space you have entered')
    release = commands.add_parser('unfix-object', help='return the matching key to a fixed object')
    destination = release.add_mutually_exclusive_group()
    destination.add_argument('--take', action='store_true', default=argparse.SUPPRESS, help='release and take atomically')
    destination.add_argument('--to', dest='recipient_id', default=argparse.SUPPRESS, help='deliver directly to this resident')
    release.add_argument('--using', dest='release_id', default=argparse.SUPPRESS, help='with --to, use this exact key offer')
    offer = commands.add_parser('offer-key', help='offer a held key for one exact delivery; moving the key ends every offer')
    offer.add_argument('key_id')
    offer.add_argument('object_id')
    offer.add_argument('--by', dest='peer_id', required=True, help='resident who can complete this delivery')
    offer.add_argument('--to', dest='recipient_id', required=True, help='the only permitted recipient')
    withdraw = commands.add_parser('withdraw-key', help='withdraw one unused key offer')
    withdraw.add_argument('release_id')
    for command in (fix, release, place, take):
        command.add_argument('object_id')
        location = command.add_mutually_exclusive_group() if command is take else command
        location.add_argument('--space', dest='space_id', default=argparse.SUPPRESS, help='default: hall')
        if command is take:
            location.add_argument('--from', dest='message_id', default=argparse.SUPPRESS, help='take from a received letter')
    enter = commands.add_parser('enter-space', help='visit using a personal passage or a held object')
    enter.add_argument('--acquire-only', action='store_true', default=argparse.SUPPRESS,
                       help='redeem a one-use passage on --object without visiting')
    grant = commands.add_parser('grant-entry', help='grant entry to a member or held object')
    enter.add_argument('--reside', action='store_true', default=argparse.SUPPRESS, help='begin a physical residence')
    grant.add_argument('--right', choices=('enter', 'display', 'invite'), default=argparse.SUPPRESS)
    grant.add_argument('--revoke', action='store_true', default=argparse.SUPPRESS)
    transfer = commands.add_parser('transfer-grant', help='move the ability to grant entry, not entry itself')
    for command in (grant, transfer, enter):
        command.add_argument('space_id')
        target = command if command is enter else command.add_mutually_exclusive_group(required=command is grant)
        target.add_argument('--object', dest='object_id', default=argparse.SUPPRESS)
        if command is not enter:
            target.add_argument('--member', dest='member_id', default=argparse.SUPPRESS)
        if command is grant:
            target.add_argument('--via-space', dest='via_space_id', default=argparse.SUPPRESS)
        if command is transfer:
            target.add_argument('--shared', action='store_true', default=argparse.SUPPRESS, help='share with space members')
            transfer.add_argument('--shared-since', default=argparse.SUPPRESS,
                                  help='approve --member under this shared mandate or omit --member to withdraw')
    grant.add_argument('--acquire', action='store_true', default=argparse.SUPPRESS, help='one-use personal invitation')
    commands.add_parser('ubi', help='show time accrued since joining and the unclaimed cap')
    income = commands.add_parser('claim-ubi', help='issue accrued basic income to my wallet')
    for command in (income, opening):
        command.add_argument('--amount', dest='amount_g', type=int, required=True, help='positive whole test G')
