"""Read-only checkpoints for the isolated HTTPS field trial."""

import argparse
import ast
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sqlite3
from zipfile import ZipFile, ZipInfo

from cryptography.exceptions import InvalidSignature

from .field_capture import ROLES, Mismatch, add_commands, load, require, run_collector, signed_report
from yonder.common import encode, hex_id, valid_id
from yonder.secret_files import private_file
from yonder.identity import fingerprint
from yonder.inspection import check_snapshot
from yonder.store import connect


WITNESS = ('independent_machines_ABC', 'self_operated_without_hints', 'publisher_offline_at_delivery',
           'blank_session_diagnosis_before_authorization', 'service_restarted_before_review',
           'delivery_read_before_confirmation')


def pack(output):
    # Fixed paths and timestamps: no local state, test fixtures, CLI or database access.
    root = Path(__file__).resolve().parents[2]
    data = BytesIO()
    with ZipFile(data, 'w') as archive:
        source = Path(__file__).with_name('field_capture.py').read_bytes()
        archive.writestr(ZipInfo('__main__.py'), source)
        for package in ('skills', 'skills/yonder', 'skills/yonder/scripts'):
            archive.writestr(ZipInfo(f'{package}/__init__.py'), b'')
        # Include only the transitive dependencies of the collector's client imports.
        from tests.dependencies import graph
        edges = graph(root, skill=True)
        collector = ast.parse(source)
        pending = ['client.__init__'] + [node.module.removeprefix('skills.yonder.scripts.')
                                         for node in ast.walk(collector) if isinstance(node, ast.ImportFrom)
                                         and (node.module or '').startswith('skills.yonder.scripts.client.')]
        modules = set()
        while pending:
            name = pending.pop()
            if name not in modules:
                modules.add(name)
                pending.extend(edges[name])
        for name in sorted(modules):
            path = 'skills/yonder/scripts/' + name.replace('.', '/') + '.py'
            archive.writestr(ZipInfo(path), (root / path).read_bytes())
    payload = data.getvalue()
    with output.open('xb') as stream:
        stream.write(payload)
    return dict(sha256=hashlib.sha256(payload).hexdigest())


def verify(db, files):
    guild = db.execute('SELECT guild_id FROM genesis').fetchone()[0]
    reports, actors, signatures = {}, {}, {}
    for path in files:
        record, public, signature = signed_report(path)
        phase, member = record['phase'], record['member']
        require(phase in ROLES and phase not in reports, 'unknown or duplicate phase')
        require(record['guild'] == hex_id(guild) and valid_id(member) and db.execute('''SELECT 1 FROM credentials
            WHERE member_id=? AND key_hash=? AND revoked_at IS NULL''', (int(member, 16), bytes.fromhex(fingerprint(public)))).fetchone(),
            'wrong guild or inactive signing key')
        require(actors.setdefault(ROLES[phase], member) == member, 'role changed identity')
        reports[phase] = record['facts']
        signatures[phase] = signature
    require(reports.keys() == ROLES.keys(), 'missing checkpoint')
    require(len(set(actors.values())) == 3, 'roles require three different members')
    check_snapshot(db)
    ref = reports['reserved']['pledge']
    require(valid_id(ref), 'invalid pledge reference')
    row = db.execute('''SELECT p.issuer,w.issuer,r.member_id,w.promise_id,w.completion_id,p.completion_id,t.amount_g
                        FROM promises p JOIN promises w ON w.promise_id=p.subject_promise_id
                        JOIN reviewers r ON r.promise_id=p.promise_id AND r.confirmation_id=p.completion_id
                        JOIN transfers t ON t.event_id=p.completion_id AND t.reference=p.promise_id AND t.kind=18
                        WHERE p.promise_id=?''', (int(ref, 16),)).fetchall()
    require(len(row) == 1, 'expected one reviewer and a settled payment')
    a, b, c, work, delivery, payment, amount = row[0]
    require(actors == dict(A=hex_id(a), B=hex_id(b), C=hex_id(c)), 'participant mismatch')
    reserved = dict(pledge=ref, work=hex_id(work), amount=amount)
    delivered = reserved | dict(delivery=hex_id(delivery))
    settled = delivered | dict(payment=hex_id(payment))
    require(reports == dict(reserved=reserved, delivered=delivered, review=delivered, payer=settled, recipient=settled),
            'checkpoints do not match the audited ledger')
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
    build = commands.add_parser('pack', help='build a standalone read-only zipapp for credential holders')
    build.add_argument('output', type=Path, help='new .pyz file')
    audit = commands.add_parser('verify', help='check all signed reports against a local test guild')
    audit.add_argument('guild', type=Path)
    audit.add_argument('reports', nargs=len(ROLES), type=Path, metavar='REPORT')
    form = audit.add_mutually_exclusive_group()
    form.add_argument('--prepare', type=Path, help='write a blank witness form for these exact reports')
    form.add_argument('--witness', type=Path, help='require all independent observations on the matching form')
    args = parser.parse_args()
    try:
        if args.command == 'pack':
            result = pack(args.output)
        elif args.command == 'verify':
            with connect(args.guild, readonly=True) as db:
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
