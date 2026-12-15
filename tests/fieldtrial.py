"""Read-only checkpoints for the isolated HTTPS field trial. See docs/quickstart/fieldtrial.md."""

import argparse
from http.client import HTTPException
import hashlib
import json
from pathlib import Path
import re
import sqlite3

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem

from yonder.__main__ import encrypted_request, parse_origin, request
from yonder.common import WRITES, encode, private_file, unique_fields
from yonder.identity import Member, b64, fingerprint, unpack
from yonder.store import connect


ROLES = {'offer': 'C', 'resume': 'B', 'submitted': 'B', 'review': 'A',
         'publisher': 'A', 'contractor': 'B', 'helper': 'C', 'privacy': 'B', 'reuse': 'D'}
MARKERS = ('蓝钟主稿暗记', '蓝钟子稿暗记', '蓝钟弃稿暗记')
DOMAIN = 'yonder:field-trial:v1'
WITNESS = ('independent_machines_ABC', 'self_operated_without_hints', 'web_publisher_offline',
           'public_contact_and_private_agreement', 'child_submitted_while_B_offline',
           'blank_session_diagnosis_before_authorization', 'service_restarted_before_review',
           'profile_checked_and_accept_replayed', 'newcomer_blind_search_and_read',
           'timeout_dispute_and_permission_controls')


class Mismatch(Exception):
    pass


def require(condition, reason):
    if not condition:
        raise Mismatch(reason)


def only(page, label):
    require(len(page['items']) == 1 and page['next_before'] is None, f'expected exactly one {label}')
    return page['items'][0]


def expect(row, **fields):
    for key, value in fields.items():
        require(row[key] == value, f'unexpected {key}; check role, phase and contract')


def reader(member, url):
    # As with explicit --key, only the verified member file supplies the connection and RPC pin.
    origin = parse_origin(url)
    config = member.connection
    require(origin.scheme == 'https' and config.get('origin', '').rstrip('/') == url.rstrip('/'),
            'use the HTTPS origin saved at registration')
    pin = None
    if 'node_public_key' in config:
        pin = mlkem.MLKEM768PublicKey.from_public_bytes(unpack(config['node_public_key'], 1184))

    def read(action, **params):
        require(action not in WRITES, 'read-only trial')
        if pin:
            status, result = encrypted_request(origin, pin, member, action, params, '')
        else:
            status, result = request(None, member, action, params, '', origin)
        require(status == 200, f'{action} failed ({status})')
        return result

    return read


def wallet(read, available, escrow):
    expect(read('wallet'), available_g=available, escrow_g=escrow)


def pending(read, phase, member_id):
    if phase == 'offer':
        alert = only(read('opportunities', before=0), 'targeted opportunity')
        expect(alert, reason='target', reward_g=200, deposit_g=50)
        task = read('show', task_id=alert['task_id'])
        expect(task, state='open', eligible_to_take=True)
        require(task['parent_attempt_id'], 'not a subcontract')
        # Only the participant checks the conversation. No message IDs or contents in reports.
        def senders(**filters):
            chat = read('messages', before=0, **filters)
            return {m['sender'] for m in chat['items'] if m['sent_at'] <= task['created_at']}

        peer = task['publisher']
        require(member_id in senders() and senders(member_id=peer) == {member_id, peer},
                'expected public introduction and two-way DM before subcontract')
        return dict(parent=task['parent_attempt_id'], child_task=task['task_id'])

    if phase == 'resume':
        work = only(read('work', before=0), 'working contract')
        expect(work, state='working', total_deposit_g=100, child_reviews=1)
        parent = work['attempt_id']
        child = only(read('reviews', before=0, parent_attempt_id=parent), 'child review')
        expect(child, state='submitted', reward_g=200, total_deposit_g=50, parent_attempt_id=parent)
        task = read('show', task_id=child['task_id'])
        expect(task, attempt_id=child['attempt_id'], state='submitted', parent_attempt_id=parent)
        expect(task['terms']['member_filter'], target_member_id=child['worker'])
        require(MARKERS[1] in task['submission']['body'], 'missing child marker')
        wallet(read, 700, 300)
        current = read('show', task_id=work['task_id'])
        expect(current, attempt_id=parent, deadline_at=work['deadline_at'], can_subcontract=True)
        expect(current['terms'], duration_seconds=1800, timer_stops='on_submit', template='commission')
        return dict(parent=parent, child=child['attempt_id'], deadline=work['deadline_at'])

    worker = phase == 'submitted'
    item = only(read('deliveries' if worker else 'reviews', before=0), 'unpaid main delivery')
    expect(item, state='submitted', reward_g=500, total_deposit_g=100, parent_attempt_id=None)
    parent = item['attempt_id']
    if worker:
        require(not read('work', before=0)['items'], 'main clock still running')
        child = only(read('outcomes', before=0, parent_attempt_id=parent), 'closed child')
        expect(child, state='accepted', publisher_spent_g=200)
        wallet(read, 700, 100)
    else:
        wallet(read, 500, 500)
    task = read('show', task_id=item['task_id'])
    expect(task, attempt_id=parent, state='submitted', pending_timeout=False)
    require(MARKERS[0] in task['submission']['body'], 'missing main marker')
    return dict(parent=parent, submitted_at=task['submission']['submitted_at'])


def payment(read, item, reward, deposit):
    expect(item, state='accepted', worker_reward_g=reward)
    event = item['closing_event_id']
    history = read('history', before=0, event_id=event)
    expect(history['event_task'], action='accept', attempt_id=item['attempt_id'], task_id=item['task_id'])
    if deposit:
        expect(item, deposit_returned_g=deposit, forfeit_g=0)
        movements = [('pay', reward), ('return', deposit)]
        available, escrow = reward + deposit, -deposit
    else:
        expect(item, publisher_spent_g=reward, publisher_refund_g=0)
        movements = [('pay', reward)]
        available, escrow = 0, -reward
    expect(history['event_totals'], available_delta_g=available, escrow_delta_g=escrow,
           net_delta_g=available + escrow)
    require(sorted((r['kind'], r['amount_g']) for r in history['items']) == movements,
            'unexpected closing transfers')
    return event


def settled(read, role):
    wallet(read, {'A': 500, 'B': 1300, 'C': 1200}[role], 0)
    if role == 'A':
        main = only(read('outcomes', before=0), 'publisher outcome')
        return dict(main_event=payment(read, main, 500, 0))
    work = only(read('attempts', before=0, closed=True), 'closed attempt')
    credit = read('credit')
    expect(credit['counts'], accepted=1)
    expect(credit['credit'], samples=1, score=100, level='unrated')
    if role == 'C':
        return dict(child_event=payment(read, work, 200, 50))
    children = read('outcomes', before=0, parent_attempt_id=work['attempt_id'])
    expect(children, total_spent_g='200')
    child = only(children, 'paid subcontract')
    return dict(main_event=payment(read, work, 500, 100), child_event=payment(read, child, 200, 0))


def knowledge(read, phase, answer):
    hit = only(read('search', before=0, keyword='蓝钟'), 'blue clock article')
    if phase == 'reuse':
        # Recheck a previously recorded answer. Never select a source for the newcomer.
        citation, cutoff, first, second = answer
        expect(hit, article_id=citation)
    article = read('article', article_id=hit['article_id'])
    rules = re.findall(r'每天 ((?:[01][0-9]|2[0-3]):[0-5][0-9]) UTC 换班，此前归前一天，含该时刻起归当天。',
                       article['body'])
    require(len(rules) == 1, 'expected one published boundary')
    # A separate abandonment after reconciliation provides a real, private negative control.
    page = read('archive', before=0)
    require(len(page['items']) == 2 and page['next_before'] is None, 'expected two settled trial tasks')
    tasks = sorted(page['items'], key=lambda row: row['seq'])
    failure = only(read('list', before=0), 'reopened negative control')['task_id']
    notes = read('failures', before=0, task_id=failure)
    for row, marker in zip(tasks[:2], MARKERS[:2]):
        task = read('show', task_id=row['task_id'])
        expect(task, state='completed')
        if phase == 'privacy':
            require(marker in task['submission']['body'], 'missing private delivery marker')
            require(rules[0] + ' UTC' in task['submission']['body'], 'published boundary absent from delivery')
        else:
            require('submission' not in task and 'closing' not in task, 'third party saw private details')
    if phase == 'privacy':
        note = only(notes, 'private failure note')
        require(MARKERS[2] in note['body'], 'missing failure marker')
        return dict(failure=failure, abandoned=note['attempt_id'], article=hit['article_id'])

    require(not notes['items'], 'third party saw a failure note')
    for marker in MARKERS:
        for action in ('search', 'questions'):
            require(not read(action, before=0, keyword=marker)['items'], 'private marker found in public search')
    require(rules == [cutoff], 'unsupported boundary')
    require(first == ('周一' if '03:29' < cutoff else '周二') and
            second == ('周二' if '03:30' < cutoff else '周三'), 'incorrect application to new records')
    return dict(failure=failure, article=citation)


def capture(args):
    phase = args.phase
    require(bool(args.answer) == (phase == 'reuse'), 'only reuse requires --answer')
    member = Member.load(args.key.expanduser())
    read = reader(member, args.url)
    me = read('me')
    if phase in ('privacy', 'reuse'):
        facts = knowledge(read, phase, args.answer)
    elif phase in ('publisher', 'contractor', 'helper'):
        facts = settled(read, ROLES[phase])
    else:
        facts = pending(read, phase, me['member_id'])
    record = dict(phase=phase, guild=me['guild_id'], member=me['member_id'], facts=facts)
    signature = member.signing.sign(encode([DOMAIN, record]))
    with private_file(args.output) as stream:
        json.dump(dict(record=record, public=b64(member.public), signature=b64(signature)), stream)
    return dict(captured=phase)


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
    collect = commands.add_parser('capture', help='run signed reads locally with your own HTTPS member file')
    collect.add_argument('phase', choices=ROLES)
    collect.add_argument('output', type=Path, help='new private report file')
    collect.add_argument('--url', required=True)
    collect.add_argument('--key', type=Path, required=True)
    collect.add_argument('--answer', nargs=4, metavar=('CITATION', 'UTC_CUTOFF', 'FIRST_DAY', 'SECOND_DAY'))
    audit = commands.add_parser('verify', help='check all signed reports against a local test snapshot')
    audit.add_argument('snapshot', type=Path)
    audit.add_argument('reports', nargs=len(ROLES), type=Path, metavar='REPORT')
    form = audit.add_mutually_exclusive_group()
    form.add_argument('--prepare', type=Path, help='write a blank witness form for these exact reports')
    form.add_argument('--witness', type=Path, help='require all independent observations on the matching form')
    args = parser.parse_args()
    try:
        if args.command == 'capture':
            result = capture(args)
        else:
            with connect(args.snapshot, readonly=True) as db:
                db.execute('BEGIN')
                bundle = verify(db, args.reports)
            result = witness(args, bundle)
    except Mismatch as exc:
        parser.error(str(exc))
    except (InvalidSignature, OSError, EOFError, ValueError, LookupError, TypeError, AttributeError, RecursionError,
            HTTPException, sqlite3.Error) as exc:
        parser.error(f'{type(exc).__name__}: check connection, private files, trial state and signatures')
    print(json.dumps(result))


if __name__ == '__main__':
    main()
