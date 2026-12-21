"""Local, read-only HTTPS checks for the isolated field trial."""

import argparse
from http.client import HTTPException
import json
from pathlib import Path
import re
import sys

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem

from yonder.common import WRITES, encode, unique_fields
from yonder.secret_files import private_file
from yonder.identity import Member, b64, unpack
from yonder.transport import encrypted_request, parse_origin, request


ROLES = {'offer': 'C', 'resume': 'B', 'submitted': 'B', 'review': 'A',
         'publisher': 'A', 'contractor': 'B', 'helper': 'C', 'privacy': 'B', 'reuse': 'D'}
MARKERS = ('蓝钟主稿暗记', '蓝钟子稿暗记', '蓝钟弃稿暗记')
DOMAIN = 'yonder:field-trial:v1'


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


def load(path):
    with path.open('rb') as stream:
        raw = stream.read(16385)
    require(len(raw) <= 16384, 'oversized report')
    return json.loads(raw.decode(), object_pairs_hook=unique_fields)


def signed_report(path):
    doc = load(path)
    public = mldsa.MLDSA65PublicKey.from_public_bytes(unpack(doc['public'], 1952))
    public.verify(unpack(doc['signature'], 3309), encode([DOMAIN, doc['record']]))
    return doc['record'], public, doc['signature']


def reader(member, url):
    # As with explicit --key, only the verified member file supplies the connection and RPC pin.
    origin = parse_origin(url)
    config = member.connection
    require(origin.scheme == 'https' and config.get('origin', '').rstrip('/') == url.rstrip('/'),
            'use the HTTPS origin saved at registration')
    pin = None
    if 'node_public_key' in config:
        pin = mlkem.MLKEM768PublicKey.from_public_bytes(unpack(config['node_public_key'], 1184))

    def fetch(action, **params):
        require(action not in WRITES, 'read-only trial')
        if pin:
            status, result = encrypted_request(origin, pin, member, action, params, '')
        else:
            status, result = request(None, member, action, params, '', origin)
        require(status == 200, f'{action} failed ({status})')
        return result

    me = fetch('me')

    def read(action, **params):
        result = fetch(action, **params)
        expect(result, guild_id=me['guild_id'])
        return result

    return me, read


def wallet(read, available, escrow):
    expect(read('wallet'), available_g=available, escrow_g=escrow)


def resume_summary(read, checkpoint=None):
    work = only(read('work', before=0), 'working contract')
    expect(work, state='working', total_deposit_g=100, child_reviews=1)
    parent = work['attempt_id']
    child = only(read('reviews', before=0, parent_attempt_id=parent), 'child review')
    expect(child, state='submitted', reward_g=200, total_deposit_g=50, parent_attempt_id=parent)
    facts = dict(parent=parent, child=child['attempt_id'], deadline=work['deadline_at'])
    if checkpoint is not None:
        require(checkpoint['facts'] == facts, 'resume no longer matches current work')
    return facts, work, child


def resume_state(read, member_id, checkpoint=None):
    facts, work, child = resume_summary(read, checkpoint)
    parent = facts['parent']
    task = read('show', task_id=child['task_id'])
    expect(task, attempt_id=child['attempt_id'], state='submitted', parent_attempt_id=parent,
           worker=child['worker'], publisher=member_id)
    expect(task['terms']['member_filter'], target_member_id=child['worker'])
    require(MARKERS[1] in task['submission']['body'], 'missing child marker')
    wallet(read, 700, 300)
    current = read('show', task_id=work['task_id'])
    expect(current, attempt_id=parent, deadline_at=work['deadline_at'], can_subcontract=True, worker=member_id)
    expect(current['terms'], duration_seconds=1800, timer_stops='on_submit')
    return facts, current, task


def pending(read, phase, member_id):
    if phase == 'offer':
        alert = only(read('opportunities', before=0), 'targeted opportunity')
        expect(alert, reason='target', reward_g=200, deposit_g=50)
        task = read('show', task_id=alert['task_id'])
        expect(task, state='open', eligible_to_take=True)
        require(task['parent_attempt_id'], 'not a subcontract')
        # Only the participant checks the conversation. No message IDs or contents in reports.
        def senders(**filters):
            chat = read('messages', before=0, headers_only=True, **filters)
            return {m['sender'] for m in chat['items'] if m['sent_at'] <= task['created_at']}

        peer = task['publisher']
        require(member_id in senders() and senders(member_id=peer) == {member_id, peer},
                'expected public introduction and two-way DM before subcontract')
        return dict(parent=task['parent_attempt_id'], child_task=task['task_id'])

    if phase == 'resume':
        facts, _, _ = resume_state(read, member_id)
        return facts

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


def query_input(scope, stream):
    # Only stdin comes from the participant. Never parse it as CLI options or forward extra fields.
    raw = stream.read(2049)
    require(len(raw) <= 2048, 'oversized query')
    try:
        data = json.loads(raw.decode(), object_pairs_hook=unique_fields)
    except (ValueError, RecursionError):
        raise Mismatch('expected one UTF-8 JSON query') from None
    require(isinstance(data, dict), 'expected a query object')
    action = data.pop('action', None)
    allowed = {'resume': ('situation', 'work', 'reviews'), 'reuse': ('search', 'article')}
    require(action in allowed[scope], 'query not allowed in this scope')
    params = {}
    if action in ('work', 'reviews', 'search'):
        before = data.pop('before', 0)
        require(type(before) is int and 0 <= before <= 10**15, 'invalid cursor')
        params['before'] = before
    if action == 'search':
        keyword = data.pop('keyword', None)
        require(isinstance(keyword, str) and keyword.strip() and len(keyword) <= 64 and keyword.isprintable(),
                'expected a nonblank search keyword (up to 64 printable characters)')
        params['keyword'] = keyword
    if action == 'article' or (action == 'reviews' and 'parent_attempt_id' in data):
        field = 'article_id' if action == 'article' else 'parent_attempt_id'
        ref = data.pop(field, None)
        require(isinstance(ref, str) and re.fullmatch('[0-7][0-9a-f]{15}', ref), f'expected full {field}')
        params[field] = ref
    require(not data, 'unexpected query field')
    return action, params


def incoming_mail(read, checkpoint, *, before=0, message_id=None):
    # Neither directory nor single-message access authorizes reading the delivery.
    facts, _, child = resume_summary(read, checkpoint)
    attempt = facts['child']
    if message_id is None:
        result = read('messages', before=before, since_attempt_id=attempt, headers_only=True)
        expect(result, headers_only=True)
    else:
        result = read('message', message_id=message_id, since_attempt_id=attempt)
        expect(result, message_id=message_id)
    expect(result, since_attempt_id=attempt)
    taken = result['taken_at']

    def header(item):
        expect(item, sender=child['worker'])
        require(item['sent_at'] >= taken, 'unexpected earlier message')
        label = item.get('attempt_id')
        return dict(message_id=item['message_id'], sent_at=item['sent_at'],
                    label='current' if label == attempt else 'other' if label else 'unlabeled')

    scope = dict(since_attempt_id=attempt, taken_at=taken)
    if message_id is not None:
        return scope | header(result) | {'body': result['body']}
    return scope | dict(items=[header(m) for m in result['items']], next_before=result['next_before'])


def inspect_child(read, checkpoint, message_ids):
    actor = checkpoint['member']
    _, parent, child = resume_state(read, actor, checkpoint)
    peer = child['worker']
    # Room sequences start at 1. Resolve the pair without fetching any history bodies.
    page = read('messages', member_id=peer, before=1)
    require(page['room'] and not page['items'], 'expected a private conversation')
    room = page['room']
    expect(room, kind='dm')
    require({m['member_id'] for m in room['members']} == {actor, peer}, 'unexpected conversation members')
    selected = []
    for ref in message_ids:
        item = read('message', room_id=room['room_id'], message_id=ref)
        expect(item, room_id=room['room_id'], message_id=ref)
        require(parent['taken_at'] <= item['sent_at'] < child['created_at'] and 'attempt_id' not in item,
                'expected unlabelled negotiation before the subcontract')
        require('reply_to_id' not in item or item['reply_to_id'] in message_ids, 'reply outside selection')
        selected.append(item)
    require({m['sender'] for m in selected} == {actor, peer}, 'expected both sides of the negotiation')
    selected.sort(key=lambda m: m['seq'])
    # Never follow reply links or pass through profiles, room metadata or unrelated fields.
    fields = ('task_id', 'attempt_id', 'publisher', 'worker', 'title', 'criteria', 'reward_g', 'total_deposit_g')
    message_fields = ('message_id', 'sender', 'sent_at', 'body', 'reply_to_id')
    delivery = {k: child[k] for k in (*fields, 'parent_attempt_id')}
    delivery['submission'] = {k: child['submission'][k] for k in ('body', 'submitted_at')}
    return dict(parent={k: parent[k] for k in (*fields, 'deadline_at')}, child=delivery,
                selected_messages=[{k: m[k] for k in message_fields if k in m} for m in selected])


def collect(args):
    if args.command == 'capture':
        require(bool(args.answer) == (args.phase == 'reuse'), 'only reuse requires --answer')
    if args.command == 'query':
        action, params = query_input(args.scope, sys.stdin.buffer)
    member = Member.load(args.key.expanduser())
    if args.command == 'inspect':
        ids = args.messages
        require(2 <= len(ids) <= 20 and len(set(ids)) == len(ids)
                and all(re.fullmatch('[0-7][0-9a-f]{15}', ref) for ref in ids),
                'provide 2 to 20 distinct full message IDs')
    if args.command == 'incoming':
        require(0 <= args.before <= 10**15, 'invalid cursor')
    if args.command == 'read-incoming':
        require(re.fullmatch('[0-7][0-9a-f]{15}', args.message_id), 'expected full message ID')
    after_resume = args.command in ('incoming', 'read-incoming', 'inspect')
    if after_resume:
        checkpoint, public, _ = signed_report(args.resume)
        expect(checkpoint, phase='resume')
        require(public.public_bytes_raw() == member.public, 'resume signing key mismatch')
    me, read = reader(member, args.url)
    if args.command == 'query' or after_resume:
        require(args.owner == f"{me['guild_id']}:{me['member_id']}", 'owner mismatch')

    if after_resume:
        expect(checkpoint, guild=me['guild_id'], member=me['member_id'])
        if args.command == 'incoming':
            return incoming_mail(read, checkpoint, before=args.before)
        if args.command == 'read-incoming':
            return incoming_mail(read, checkpoint, message_id=args.message_id)
        return inspect_child(read, checkpoint, ids)
    if args.command == 'query':
        result = read(action, **params)
        # The participant needs the page, not the node and guild configuration.
        return {k: v for k, v in result.items() if k not in ('guild_id', 'node_id', 'currency', 'policy')}
    if args.command == 'check':
        return dict(guild_id=me['guild_id'], member_id=me['member_id'])
    phase = args.phase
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


def add_commands(commands):
    check = commands.add_parser('check', help='check HTTPS and confirm guild and member IDs without a report')
    capture = commands.add_parser('capture', help='run signed reads locally with your own HTTPS member file')
    query = commands.add_parser('query', help='run one scoped JSON query from stdin without a report')
    query.add_argument('scope', choices=('resume', 'reuse'), help='work summaries or published articles')
    inspect = commands.add_parser('inspect', help='after resume, read the pending child and selected negotiation DMs')
    inspect.add_argument('--messages', nargs='+', required=True, metavar='ID', help='approved negotiation message IDs')
    incoming = commands.add_parser('incoming', help='after resume, list incoming headers since the child was taken')
    incoming.add_argument('--before', type=int, default=0, help='next_before from the previous page')
    single = commands.add_parser('read-incoming', help='after resume, read one approved incoming DM since child take')
    single.add_argument('message_id', help='approved full message ID from incoming')
    after_resume = (incoming, single, inspect)
    for command in after_resume:
        command.add_argument('--resume', type=Path, required=True, help='your signed resume report')
    for command in (query, *after_resume):
        command.add_argument('--owner', required=True, help='verified guild_id:member_id from check')
    for command in (check, capture, query, *after_resume):
        command.add_argument('--url', required=True)
        command.add_argument('--key', type=Path, required=True)
    capture.add_argument('phase', choices=ROLES)
    capture.add_argument('output', type=Path, help='new private report file')
    capture.add_argument('--answer', nargs=4, metavar=('CITATION', 'UTC_CUTOFF', 'FIRST_DAY', 'SECOND_DAY'))


def run_collector(parser, args):
    try:
        return collect(args)
    except Mismatch as exc:
        parser.error(str(exc))
    except (InvalidSignature, OSError, EOFError, ValueError, LookupError, TypeError, AttributeError,
            RecursionError, HTTPException) as exc:
        parser.error(f'{type(exc).__name__}: check connection, private files and trial state')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    add_commands(parser.add_subparsers(dest='command', required=True))
    print(json.dumps(run_collector(parser, parser.parse_args())))
