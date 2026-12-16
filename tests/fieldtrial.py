"""Read-only checkpoints for the isolated HTTPS field trial. See docs/quickstart/fieldtrial.md."""

import argparse
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile, ZipInfo

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import mldsa

from tests.field_capture import DOMAIN, ROLES, Mismatch, add_commands, expect, require, run_collector
from yonder.common import encode, private_file, unique_fields
from yonder.identity import fingerprint, unpack
from yonder.store import connect


WITNESS = ('independent_machines_ABC', 'self_operated_without_hints', 'web_publisher_offline',
           'public_contact_and_private_agreement', 'child_submitted_while_B_offline',
           'blank_session_diagnosis_before_authorization', 'service_restarted_before_review',
           'profile_checked_and_accept_replayed', 'newcomer_blind_search_and_read',
           'timeout_dispute_and_permission_controls')


def pack(output):
    # Fixed paths and timestamps: no local state, test fixtures, CLI or snapshot access.
    root = Path(__file__).resolve().parents[1]
    data = BytesIO()
    with ZipFile(data, 'w') as archive:
        archive.writestr(ZipInfo('__main__.py'), (root / 'tests/field_capture.py').read_bytes())
        for name in ('__init__', 'client_paths', 'common', 'identity', 'rpc', 'sealed', 'transport'):
            path = f'yonder/{name}.py'
            archive.writestr(ZipInfo(path), (root / path).read_bytes())
    payload = data.getvalue()
    with output.open('xb') as stream:
        stream.write(payload)
    return dict(sha256=hashlib.sha256(payload).hexdigest())


def load(path):
    with path.open('rb') as stream:
        raw = stream.read(16385)
    require(len(raw) <= 16384, 'oversized report')
    return json.loads(raw.decode(), object_pairs_hook=unique_fields)


def verify(db, files):
    guild = db.execute('SELECT guild_id FROM genesis').fetchone()[0]
    reports, actors, signatures = {}, {}, {}
    for path in files:
        doc = load(path)
        record = doc['record']
        public = mldsa.MLDSA65PublicKey.from_public_bytes(unpack(doc['public'], 1952))
        public.verify(unpack(doc['signature'], 3309), encode([DOMAIN, record]))
        phase, member = record['phase'], record['member']
        require(phase in ROLES and phase not in reports, 'unknown or duplicate phase')
        require(record['guild'] == guild and db.execute('''SELECT 1 FROM credentials
            WHERE member_id=? AND key_hash=? AND revoked_at IS NULL''', (member, fingerprint(public))).fetchone(),
            'wrong guild or inactive signing key')
        require(actors.setdefault(ROLES[phase], member) == member, 'role changed identity')
        reports[phase] = record['facts']
        signatures[phase] = doc['signature']
    require(reports.keys() == ROLES.keys(), 'missing checkpoint')
    require(len(set(actors.values())) == 4, 'roles require four different members')
    a, b, c, d = (actors[role] for role in 'ABCD')
    # Match committed metadata only. No credential secrets, private text or server-side impersonation.
    paid = db.execute('''SELECT t.id task,t.publisher,w.worker,w.id attempt,w.deadline_at,
            s.submitted_at,e.id event,e.created_at paid_at,k.parent_attempt_id,k.reward_g,k.deposit_g
        FROM tasks t JOIN attempts w ON w.id=t.current_attempt
        JOIN contracts k ON k.task_id=t.id AND k.version=t.version
        JOIN submissions s ON s.attempt_id=w.id
        JOIN events e ON e.action='accept' AND e.object_id=w.id AND e.actor=t.publisher
        WHERE t.version=1 AND t.state='completed' ORDER BY t.seq''').fetchall()
    require(len(paid) == 2, 'expected two manual acceptances')
    main, child = paid
    expect(main, publisher=a, worker=b, reward_g=500, deposit_g=100, parent_attempt_id=None)
    expect(child, publisher=b, worker=c, reward_g=200, deposit_g=50, parent_attempt_id=main['attempt'])
    require(child['submitted_at'] < child['deadline_at'], 'child delivery was late')
    require(child['paid_at'] <= main['submitted_at'] < main['deadline_at'], 'payment or submission out of order')
    failed = db.execute('''SELECT t.id,w.id FROM tasks t JOIN attempts w ON w.task_id=t.id
        JOIN failure_notes n ON n.attempt_id=w.id WHERE t.publisher=? AND w.worker=? AND t.created_at>=?''',
                        (a, b, main['paid_at'])).fetchall()
    require(len(failed) == 1, 'missing or ambiguous private control')
    failure, abandoned = failed[0]
    source = db.execute('''SELECT article_id FROM articles, members WHERE author=? AND members.id=?
        AND published_at>=? AND published_at<joined_at''', (a, d, main['paid_at'])).fetchall()
    require(len(source) == 1, 'expected one post-acceptance source published before D joined')
    parent = main['attempt']
    delivery = dict(parent=parent, submitted_at=main['submitted_at'])
    expected = dict(offer=dict(parent=parent, child_task=child['task']),
                    resume=dict(parent=parent, child=child['attempt'], deadline=main['deadline_at']),
                    submitted=delivery, review=delivery, publisher=dict(main_event=main['event']),
                    contractor=dict(main_event=main['event'], child_event=child['event']),
                    helper=dict(child_event=child['event']),
                    privacy=dict(failure=failure, abandoned=abandoned, article=source[0][0]),
                    reuse=dict(failure=failure, article=source[0][0]))
    for phase in ROLES:
        require(reports[phase] == expected[phase], f'{phase} does not match the snapshot')
    return hashlib.sha256(encode(signatures)).hexdigest()


def witness(args, bundle):
    # A signature binds a member's statement, not a physical machine or a human decision.
    result = dict(signed_checkpoints=len(ROLES), cross_machine='requires_independent_witness')
    if args.prepare:
        with private_file(args.prepare) as stream:
            json.dump(dict(bundle=bundle, observations=dict.fromkeys(WITNESS)), stream, indent=2)
    if args.witness:
        form = load(args.witness)
        require(form['bundle'] == bundle, 'witness form is for a different set of reports')
        for name in WITNESS:
            require(form['observations'].get(name) is True, f'not witnessed: {name}')
        result['cross_machine'] = 'manually_witnessed'
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='command', required=True)
    add_commands(commands)
    build = commands.add_parser('pack', help='build a standalone check/query/capture zipapp for credential holders')
    build.add_argument('output', type=Path, help='new .pyz file')
    audit = commands.add_parser('verify', help='check all signed reports against a local test snapshot')
    audit.add_argument('snapshot', type=Path)
    audit.add_argument('reports', nargs=len(ROLES), type=Path, metavar='REPORT')
    form = audit.add_mutually_exclusive_group()
    form.add_argument('--prepare', type=Path, help='write a blank witness form for these exact reports')
    form.add_argument('--witness', type=Path, help='require all independent observations on the matching form')
    args = parser.parse_args()
    try:
        if args.command == 'pack':
            result = pack(args.output)
        elif args.command == 'verify':
            with connect(args.snapshot, readonly=True) as db:
                db.execute('BEGIN')
                bundle = verify(db, args.reports)
            result = witness(args, bundle)
        else:
            result = run_collector(parser, args)
    except Mismatch as exc:
        parser.error(str(exc))
    except (InvalidSignature, OSError, ValueError, LookupError, TypeError, AttributeError, RecursionError,
            sqlite3.Error) as exc:
        parser.error(f'{type(exc).__name__}: check files, trial state and signatures')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
