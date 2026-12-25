"""Opt-in Linux loopback drill. Use an isolated container (1 CPU, 512 MiB, no swap)."""

import argparse
import asyncio
from collections import Counter, defaultdict, deque
from contextlib import asynccontextmanager, contextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime
from itertools import count
import json
from math import ceil
from pathlib import Path
from statistics import median
import tempfile
import time
from types import SimpleNamespace
from unittest.mock import patch

import uvicorn
from yonder import attempts, dashboard, economy, names, service, store
from yonder.common import deadline_after, digest, encode
from yonder.secret_files import invite_code
from skills.yonder.scripts.client.identity import Member
from yonder.server import READ_SLOTS, GuildServer
from yonder.service import invoke
from yonder.projection import token
from yonder.dashboard import BOARD_PREVIEW
from yonder.genesis import initialize
from yonder.store import balance, check_database, connect, escrow_balance, utc_now, wallet
from yonder.transitions import expire_due
from yonder.parameters import EXPIRY_BATCH_SIZE, QUERY_PAGE_SIZE

SLOW, READERS, WRITERS = 32, 8, 8
PAUSE_MS = 500
TIMERS = 45  # more than two scan batches
GRANT = 100_000
POST = dict(title='test', criteria='text', reward_g=2, deposit_g=1)
LOBBY_MODES = ('lobby-idle', 'lobby', 'lobby-all')
ATTEMPT_FIELDS = ('state', 'version', 'reward_g', 'deposit_g',
                  'worker_reward_g', 'deposit_returned_g')


def measure(fn, *args, check):
    samples = []
    for _ in range(20):
        start = time.monotonic()
        result = fn(*args)
        samples.append(time.monotonic() - start)
        if not check(result):
            raise RuntimeError(f'unexpected {fn.__name__} after seeding')
    return summary(samples, digits=3)


def measure_wallet(db, member, available, escrow):
    member = int(member, 16)
    expected = {'available_g': available, 'escrow_g': escrow}
    return {'balance_ms': measure(balance, db, member, check=lambda r: r == available),
            'escrow_ms': measure(escrow_balance, db, member, check=lambda r: r == escrow),
            'wallet_ms': measure(wallet, db, member, check=lambda r: r == expected)}


def measure_lobby(directory, db, handle, member, pending):
    member = int(member, 16)
    counts = {'submitted': pending, 'disputed': 0}

    def identity_ok(result):
        return result['name'] == member and result['name_lease'] is None

    def first_page(result):
        # All seeded commissions have already been taken.
        return result['next_before'] is None and not result['items']

    # Time the two components in isolation, then full service calls with fresh connections.
    return {'reviews_ms': measure(attempts.review_counts, db, member, check=lambda r: r == counts),
            'identity_ms': measure(names.identity, db, member, utc_now(), check=identity_ok),
            'me_ms': measure(invoke, directory, handle, 'me', {'with_queues': True},
                             check=lambda r: r['name'] == f'{member:016x}' and r['name_lease'] is None and r['review_counts'] == counts),
            'list_ms': measure(invoke, directory, handle, 'list', {}, check=first_page)}


def timed(fn, samples):
    def call(*args, **kwargs):
        start = time.monotonic()
        result = fn(*args, **kwargs)
        samples.append(time.monotonic() - start)
        return result
    return call


def check_page(result, action, expected, totals, offset):
    items = result['items']
    if result['counts'] != totals or result['total'] != sum(totals.values()):
        raise RuntimeError(f'unexpected {action} counts at offset {offset}')
    if [(r['task_id'], r['attempt_id']) for r in items] != expected[offset:offset + QUERY_PAGE_SIZE]:
        raise RuntimeError(f'unexpected {action} order at offset {offset}')
    before = result['next_before']
    if before != (token(items[-1]['seq']) if offset + QUERY_PAGE_SIZE < len(expected) else None):
        raise RuntimeError(f'unexpected {action} cursor at offset {offset}')
    return before


def measured_pages(directory, handle, action, expected, totals, report):
    # Instrument the actual reads in each service transaction, not a second query on a warm cache.
    counts, pages, transactions = [], [], []
    count_fn = {'reviews': attempts.review_counts, 'outcomes': attempts.outcome_counts,
                'attempts': attempts.attempt_counts}[action]
    read = timed(invoke, transactions)
    before = 0
    for offset in range(0, max(len(expected), 1), QUERY_PAGE_SIZE):
        with (patch.object(attempts, count_fn.__name__, timed(count_fn, counts)),
              patch.object(service, 'page', timed(service.page, pages))):
            result = read(directory, handle, action, {'before': before} if before else {})
        before = check_page(result, action, expected, totals, offset)
        yield from result['items']
        if action == 'reviews':  # Each yielded submission has now been accepted.
            totals['submitted'] -= len(result['items'])
    if not len(counts) == len(pages) == len(transactions):
        raise RuntimeError(f'missing {action} timing samples')
    report[action] = {'counts_ms': summary(counts, 3), 'page_ms': summary(pages, 3),
                      'tx_ms': summary(transactions, 3)}


def reconcile(directory, publisher, pending, closed):
    report, writes = {}, []
    accept = timed(invoke, writes)
    pending.reverse()  # newest submission first
    reviews = {'submitted': len(pending), 'disputed': 0}
    for item in measured_pages(directory, publisher, 'reviews', pending, reviews, report):
        task, attempt = item['task_id'], item['attempt_id']
        receipt = accept(directory, publisher, 'accept', {'attempt_id': attempt}, attempt)
        closed[task, attempt] = receipt['event_id']
    report['accept_tx_ms'] = summary(writes, 3) if writes else None
    outcomes = {'accepted': len(closed), 'settled': 0, 'arbitrated': 0, 'fallback': 0, 'cancelled': 0}
    for item in measured_pages(directory, publisher, 'outcomes', list(reversed(closed)), outcomes, report):
        event = closed[item['task_id'], item['attempt_id']]
        if (item['state'] != 'accepted' or item['closing_event_id'] != event or
                item['publisher_funding_g'] != POST['reward_g'] or item['publisher_refund_g'] != 0 or
                item['publisher_spent_g'] != POST['reward_g'] or item['worker_reward_g'] != POST['reward_g']):
            raise RuntimeError('outcome does not match funding and acceptance')
    return report


def reopen_orders(directory, publisher, worker, number, records, closed):
    # Only these synthetic contracts use an accelerated clock. No live timers exist yet.
    terms = dict(duration_seconds=2)
    now = utc_now()

    def clock():
        return now

    for i in range(number):
        key = f'reopen-{i}'
        task = invoke(directory, publisher, 'post', POST | terms, key, clock=clock)['task_id']
        for version in (1, 2, 3):
            take = {'task_id': task, 'version': version}
            attempt = invoke(directory, worker, 'take', take, f'{key}-{version}', clock=clock)['attempt_id']
            ref = {'attempt_id': attempt}
            after = attempt
            for segment in range(2 if version == 2 else 1):
                retry = f'{attempt}-{segment}'
                offer = invoke(directory, worker, 'extend', dict(ref, after_id=after, extension_seconds=2), retry, clock=clock)
                agree = dict(ref, offer_id=offer['event_id'], extension_seconds=2)
                after = invoke(directory, publisher, 'extend', agree, retry, clock=clock)['event_id']
            if version == 1:
                now = deadline_after(now, 4)
                if expire_due(directory, clock=clock).processed != 1:
                    raise RuntimeError('expected one timeout after extension')
                records[task, attempt] = ('timed_out', 1, 2, 1, 0, 1)
            elif version == 2:
                now = deadline_after(now, 5)  # halfway through the second extension
                invoke(directory, worker, 'abandon', ref | {'body': 'note'}, key, clock=clock)
                records[task, attempt] = ('abandoned', 2, 2, 1, 0, 1)
            else:
                now = deadline_after(now, 3)
                invoke(directory, worker, 'submit', ref | {'body': 'done'}, key, clock=clock)
                receipt = invoke(directory, publisher, 'accept', ref, key, clock=clock)
                closed[task, attempt] = receipt['event_id']
                records[task, attempt] = ('accepted', 3, 2, 1, 2, 1)


def attempt_totals(records):
    totals = dict.fromkeys(attempts.STATES, 0)
    totals.update(Counter(row[0] for row in records.values()))
    return totals


def check_attempts(directory, worker, records, report):
    totals = attempt_totals(records)
    for item in measured_pages(directory, worker, 'attempts', list(reversed(records)), totals, report):
        expected = records[item['task_id'], item['attempt_id']]
        for field, value in zip(ATTEMPT_FIELDS, expected, strict=True):
            if item[field] != value:
                raise RuntimeError(f'unexpected {field} on attempt {item["seq"]}: expected {value}, got {item[field]}')


class Participant(str):
    """Service fixture handle with a signer for the HTTP phase of the drill."""
    def __new__(cls):
        member = Member.generate()
        handle = super().__new__(cls, member.handle)
        handle.member = member
        return handle


def join(directory, publisher, handle, role):
    code = invite_code()
    invoke(directory, publisher, 'invite', {'invite_hash': digest(code)}, role)
    return invoke(directory, handle, 'join', {'invite': code}, role)['member_id']


def expected_funds(history, active, pending):
    paid = POST['reward_g'] * history
    funded = POST['reward_g'] * (active + pending)
    locked = POST['deposit_g'] * (active + pending)
    return paid, funded, locked


def seed(directory, publisher, worker, history, active, pending, *, reconcile_orders, reopen, records):
    initialize(directory, GRANT)
    root = (directory / 'root.invite').read_text(encoding='ascii').strip()
    member = invoke(directory, publisher, 'join', {'invite': root}, 'root')['member_id']
    taker = join(directory, publisher, worker, 'worker')
    observer = Participant()
    viewer = join(directory, publisher, observer, 'observer')
    submitted, closed = [], {}
    total = history + pending + active
    # Keep the WAL open during setup, but use real service transactions and receipts.
    with connect(directory):
        for i in range(total):
            key = f'standard-{i}'
            task = invoke(directory, publisher, 'post', POST, key)['task_id']
            taken = invoke(directory, worker, 'take', {'task_id': task, 'version': 1}, key)
            if records is not None:
                if i >= history + pending:
                    record = ('working', 1, 2, 1, 0, 0)
                elif i < history or reconcile_orders:
                    record = ('accepted', 1, 2, 1, 2, 1)
                else:
                    record = ('submitted', 1, 2, 1, 0, 0)
                records[task, taken['attempt_id']] = record
            if i >= history + pending:
                continue
            ref = {'attempt_id': taken['attempt_id']}
            invoke(directory, worker, 'submit', ref | {'body': 'done'}, key)
            if i < history:
                receipt = invoke(directory, publisher, 'accept', ref, key)
                if reconcile_orders or records is not None:
                    closed[task, taken['attempt_id']] = receipt['event_id']
            elif reconcile_orders:
                submitted.append((task, taken['attempt_id']))
    # Compare escrows before seeding the short-deadline load.
    paid, funded, locked = expected_funds(history, active, pending)
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        wallets = {'publisher': measure_wallet(db, member, GRANT - paid - funded, funded),
                   'worker': measure_wallet(db, taker, GRANT + paid - locked, locked)}
        lobby = {'publisher': measure_lobby(directory, db, publisher, member, pending),
                 'worker': measure_lobby(directory, db, worker, taker, 0),
                 'observer': measure_lobby(directory, db, observer, viewer, 0)}
    metrics = {'wallets': wallets, 'lobby': lobby}
    if reconcile_orders:
        with connect(directory):  # keep the WAL open across individual accept transactions
            metrics['reconciliation'] = reconcile(directory, publisher, submitted, closed)
    if reopen is not None:
        with connect(directory):
            reopen_orders(directory, publisher, worker, reopen, records, closed)
            check_attempts(directory, worker, records, metrics)
        metrics['reopen'] = reopen
    with connect(directory, readonly=True) as db:
        sql = 'SELECT page_count * page_size FROM pragma_page_count, pragma_page_size'
        metrics['seed_db_bytes'] = db.execute(sql).fetchone()[0]
    # Reconciliation accepts newest submissions first, not in take order.
    return metrics, closed


def seed_peers(directory, founder):
    # Keep timer and peer commissions separate from the historical pair's wallets.
    def fresh(role):
        handle = Participant()
        join(directory, founder, handle, role)
        return handle

    with connect(directory):
        publisher, worker = fresh('timer-publisher'), fresh('timer-worker')
        peers = {fresh(f'peer-{i}'): {} for i in range(READERS)}
        for n in range(QUERY_PAGE_SIZE + 1):  # interleave locks from different wallets
            for i, (handle, records) in enumerate(peers.items()):
                key = f'peer-{i}-{n}'
                task = invoke(directory, publisher, 'post', POST, key)['task_id']
                taken = invoke(directory, handle, 'take', {'task_id': task, 'version': 1}, key)
                records[task, taken['attempt_id']] = ('working', 1, 2, 1, 0, 0, 0)
    return publisher, worker, peers


@dataclass(frozen=True)
class Visitor:
    role: str
    available: int
    escrow: int
    submitted: int = 0


def peer_readers(mode, peers, publisher, worker, records, closed, *, history, active, pending):
    if mode in LOBBY_MODES:
        *visitors, reviewer, taker = peers
        readers = []
        for handle in visitors:
            locked = len(peers[handle]) * POST['deposit_g']
            readers.append((handle, 'lobby', Visitor('peers', GRANT - locked, locked)))
        if mode == 'lobby-all':
            paid, funded, locked = expected_funds(history, active, pending)
            return readers + [(publisher, 'lobby', Visitor('publisher', GRANT - paid - funded, funded, pending)),
                              (worker, 'lobby', Visitor('worker', GRANT + paid - locked, locked))]
        if mode == 'lobby':
            return readers + [(publisher, 'outcomes', closed), (worker, 'attempts', records)]
        return readers + [(reviewer, 'outcomes', {}), (taker, 'attempts', peers[taker])]
    readers = [(handle, 'attempts', rows) for handle, rows in peers.items()]
    if mode == 'reading':
        readers[-1] = (worker, 'attempts', records)
    return readers


def seed_timers(directory, publisher, worker):
    terms = {'duration_seconds': 1}
    tasks = [invoke(directory, publisher, 'post', POST | terms, f'seed-{i}')['task_id']
             for i in range(TIMERS)]
    # Synchronize only the seed attempts. The HTTP service and scanner use real UTC.
    taken = utc_now()
    for task in tasks:
        receipt = invoke(directory, worker, 'take', {'task_id': task, 'version': 1},
                          task, clock=lambda: taken)
    return tasks, datetime.fromisoformat(receipt['deadline_at']).timestamp()


# Per worker call, even when consecutive posts use the same thread.
current_post = ContextVar('current_post', default=None)
WRITE_PHASES = {'post': ('connect', 'process', 'commit', 'close'),
                'replay': ('connect', 'process', 'close')}


@contextmanager
def writer_session(app):
    """Measure the actual server writer, including reconnects after storage errors."""
    wal = app.directory / (store.DB_NAME + '-wal')
    worker = app.worker
    reuse = worker.checkout
    discard = worker.discard

    def wal_bytes():
        try:
            return wal.stat().st_size
        except FileNotFoundError:
            return 0

    start = wal_bytes()
    stats = dict(opens=0, requests=0, wal_start_bytes=start, wal_peak_bytes=start)

    @contextmanager
    def measured():
        opening = worker.db is None
        with reuse() as db:
            if opening:
                stats['opens'] += 1
                stats['autocheckpoint_pages'] = db.execute('PRAGMA wal_autocheckpoint').fetchone()[0]
            stats['requests'] += 1
            try:
                yield db
            finally:
                stats['wal_peak_bytes'] = max(stats['wal_peak_bytes'], wal_bytes())

    @contextmanager
    def checkout():
        samples = current_post.get()  # set by timed_execute inside the worker
        with (measured() if samples is None else timed_connection(measured(), samples)) as db:
            yield db

    def shutdown():
        try:
            stats['wal_end_bytes'] = wal_bytes()
        finally:
            start = time.monotonic()
            discard()
            stats['shutdown_close_ms'] = round((time.monotonic() - start) * 1000, 3)
        stats['wal_closed_bytes'] = wal_bytes()

    with patch.object(worker, 'checkout', checkout):
        try:
            yield stats
        finally:
            # asyncio.run has drained the default pool. Sample after any cancelled
            # but still executing work on the dedicated thread as well.
            with patch.object(worker, 'discard', shutdown):
                worker.shutdown()


@contextmanager
def timed_connection(manager, samples):
    start = time.monotonic()
    with manager as db:
        samples['connect'].append(time.monotonic() - start)
        yield SimpleNamespace(execute=db.execute, executemany=db.executemany, commit=timed(db.commit, samples['commit']))
        closing = time.monotonic()
    samples['close'].append(time.monotonic() - closing)


def write_durations(kind, elapsed, measurements):
    expected = int(kind == 'post')
    if len(measurements['balance']) != expected or len(measurements['commit']) != expected:
        raise RuntimeError('expected one balance check and commit per new post and neither on replay')
    if len(measurements['connect']) != 1 or len(measurements['close']) != 1:
        raise RuntimeError('expected one connection per write request')
    # Everything else inside execute(), including validation before opening the DB.
    process = elapsed - sum(measurements['connect'] + measurements['commit'] + measurements['close'])
    if process < sum(measurements['balance']):
        raise RuntimeError('write timings exceed transaction duration')
    parts = {'connect': measurements['connect'][0], 'process': process, 'close': measurements['close'][0]}
    if expected:
        parts['commit'] = measurements['commit'][0]
    return parts


@dataclass(frozen=True)
class ScanWait:
    waiting: float
    acquired: float
    first: int  # completed write count when the scanner requested the lock
    stop: int   # completed write count when it acquired the lock
    busy: bool

    def queue_report(self, holds):
        # Only the tail of the current holder overlaps the wait. All other
        # predecessors acquire and release entirely inside this interval.
        ahead = holds[self.first:self.stop]
        if len(ahead) != self.stop - self.first or (self.busy and not ahead):
            raise RuntimeError('missing write holds during scan wait')
        cursor = self.waiting
        holder = None
        if self.busy:
            holder, start, cursor, _ = ahead[0]
            if not start <= self.waiting <= cursor:
                raise RuntimeError('missing active writer at scan request')
            ahead = ahead[1:]
        times = {f'{kind}_{name}_ms': 0 for kind, phases in WRITE_PHASES.items()
                 for name in ('hold', 'tx', *phases)}
        times.update(in_flight_ms=cursor - self.waiting, handoff_ms=0)
        order = []
        for kind, start, end, durations in ahead:
            if start < cursor:
                raise RuntimeError('overlapping write holds')
            times['handoff_ms'] += start - cursor
            for name, seconds in durations.items():
                times[f'{kind}_{name}_ms'] += seconds
            order.append(kind)
            cursor = end
        if cursor > self.acquired:
            raise RuntimeError('writer held lock past scan acquisition')
        times['handoff_ms'] += self.acquired - cursor
        return {'in_flight': holder, 'order': order, 'posts': order.count('post'), 'replays': order.count('replay'),
                **{k: round(v * 1000, 3) for k, v in times.items()}}


class TimedLock(asyncio.Lock):
    def __init__(self):
        super().__init__()
        self.writes = []
        self.holds = []
        self.scans = []
        self.scanner = None

    async def acquire(self):
        scanner = asyncio.current_task() is self.scanner
        if scanner:
            # No await between sampling the queue boundaries and requesting the lock.
            first, busy = len(self.holds), self.locked()
        start = time.monotonic()
        await super().acquire()
        acquired = time.monotonic()
        if scanner:
            self.scans.append(ScanWait(start, acquired, first, len(self.holds), busy))
        else:
            self.writes.append(acquired - start)
            self.acquired = acquired
        return True

    def release(self):
        if asyncio.current_task() is not self.scanner:
            self.holds.append((self.acquired, time.monotonic()))
        super().release()


class TimedSlots(asyncio.Semaphore):
    # asyncio.to_thread copies the request's context into the worker thread.
    wait = ContextVar('read_wait')

    async def acquire(self):
        start = time.monotonic()
        await super().acquire()
        self.wait.set(time.monotonic() - start)
        return True


class DrillServer(GuildServer):
    def __init__(self, directory):
        super().__init__(directory)
        self.batches = []
        self.scheduled = []
        self.transactions = []
        self.done = asyncio.Event()

    def seed_timers(self, publisher, worker):
        # Build the ASGI app before starting the one-second fixture clock.
        tasks, deadline = seed_timers(self.directory, publisher, worker)
        self.deadline = time.monotonic() + (deadline - time.time())
        return tasks

    async def timed_sleep(self, delay):
        target = time.monotonic() + delay
        await asyncio.sleep(delay)
        self.scheduled.append(target)  # exclude the final cancelled sleep

    def timed_scan(self, directory, *, connection, on_commit):
        start = time.monotonic()
        settled = expire_due(directory, connection=connection, on_commit=on_commit)
        self.transactions.append((start, time.monotonic()))
        return settled

    async def scan(self):
        batch = await super().scan()
        self.batches.append((batch.processed, time.monotonic()))
        if sum(n for n, _ in self.batches) >= TIMERS:
            self.done.set()
        return batch

    def scan_report(self, holds):
        # One periodic scanner: exactly one sleep, lock, transaction and return per batch.
        samples = zip(self.scheduled, self.writer.scans, self.transactions, self.batches, strict=True)
        batches = []
        for target, scan, (started, finished), (n, returned) in samples:
            stages = {'scheduled_lag_ms': target - self.deadline, 'wake_ms': scan.waiting - target,
                      'wait_ms': scan.acquired - scan.waiting, 'dispatch_ms': started - scan.acquired,
                      'tx_ms': finished - started, 'resume_ms': returned - finished,
                      'lag_ms': returned - self.deadline}
            batches.append({'count': n, 'queue': scan.queue_report(holds),
                            **{k: round(v * 1000, 3) for k, v in stages.items()}})
        expected = [min(EXPIRY_BATCH_SIZE, TIMERS - i) for i in range(0, TIMERS, EXPIRY_BATCH_SIZE)]
        if [batch['count'] for batch in batches] != expected:
            raise RuntimeError('unexpected expiry batch sizes')
        return {'scan_wait_ms': summary(s.acquired - s.waiting for s in self.writer.scans),
                'scan_tx_ms': summary(end - start for start, end in self.transactions),
                'expiry_batches': batches}


@asynccontextmanager
async def loopback(app):
    config = uvicorn.Config(app, host='127.0.0.1', port=0, access_log=False, lifespan='off', proxy_headers=False)
    server = uvicorn.Server(config)
    with config.bind_socket() as sock:
        async with asyncio.TaskGroup() as group:
            task = group.create_task(server.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(10):
                    while not server.started:
                        if task.done():
                            raise RuntimeError('loopback server exited during startup')
                        await asyncio.sleep(.001)
                yield sock.getsockname()
            finally:
                server.should_exit = True


async def request(address, handle, action, data, key='', pause=None):
    body = encode(data)
    if action == 'challenge':
        proof = ''
    else:
        challenge = await request(address, None, 'challenge', {})
        proof = handle.member.authorize(challenge['challenge'], action, data, key)
    auth = f'Authorization: {proof}\r\n' if proof else ''
    token = f'Idempotency-Key: {key}\r\n' if key else ''
    head = (f'POST /v1/{action} HTTP/1.1\r\nHost: localhost\r\n{auth}{token}Content-Type: application/json\r\n'
            f'Connection: close\r\nContent-Length: {len(body)}\r\n\r\n').encode()
    reader, writer = await asyncio.open_connection(*address)
    try:
        writer.write(head + body[:-1])
        if pause:
            await pause.wait()
        writer.write(body[-1:])
        head, reply = (await reader.read()).split(b'\r\n\r\n', 1)
        if not head.startswith(b'HTTP/1.1 200 '):
            raise RuntimeError(f'{action} failed: HTTP {head.split()[1].decode()}')
        return json.loads(reply)
    finally:
        writer.close()
        await writer.wait_closed()


def summary(seconds, digits=2):
    samples = sorted(seconds)
    return {'count': len(samples), 'median': round(median(samples) * 1000, digits),
            'p95': round(samples[ceil(0.95 * len(samples)) - 1] * 1000, digits),
            'max': round(samples[-1] * 1000, digits)}


async def visit_lobby(read, handle, mode):
    start = time.monotonic()
    if mode == 'snapshot':
        result = await read(handle, 'lobby', {})
        elapsed = time.monotonic() - start
        return result, result['tasks'], result['wallet'], elapsed, elapsed
    me = await read(handle, 'me', {'with_queues': True})

    async def first_page():
        page = await read(handle, 'list', {})
        return page, time.monotonic() - start

    if mode == 'parallel':
        async with asyncio.TaskGroup() as group:
            listing = group.create_task(first_page())
            funds = group.create_task(read(handle, 'wallet', {}))
        page, first = listing.result()
        wallet = funds.result()
    else:
        page, first = await first_page()
        wallet = await read(handle, 'wallet', {})
    return me, page, wallet, first, time.monotonic() - start


def write_report(lock, stages, receipts, writes):
    # Transactions run serially under the lock; HTTP responses can arrive out of order.
    seen = set()
    samples = defaultdict(list)
    holds = []
    for (key, started, finished, measurements), (acquired, released) in zip(stages, lock.holds, strict=True):
        if not acquired <= started <= finished <= released:
            raise RuntimeError('write transaction outside lock interval')
        kind = 'replay' if key in seen else 'post'
        seen.add(key)
        durations = write_durations(kind, finished - started, measurements)
        durations.update(tx=finished - started, hold=released - acquired)
        holds.append((kind, acquired, released, durations))
        for name, seconds in durations.items():
            samples[f'{kind}_{name}_ms'].append(seconds)
        samples['post_balance_ms'].extend(measurements['balance'])
    if seen != receipts.keys() or not samples['replay_tx_ms'] or len(stages) != len(writes):
        raise RuntimeError('missing transactions or replay samples')
    if len({r['task_id'] for r in receipts.values()}) != len(receipts):
        raise RuntimeError('different keys produced the same task')
    return {metric: summary(values, 3) | {'total': round(sum(values) * 1000, 3)}
            for metric, values in samples.items()}, holds


async def load(app, publisher, task, readers, lobby_load, *, writer_handle, initial_head):
    reads, writes, receipts = defaultdict(list), [], {}
    read_stages = deque()
    peer_reads, control_reads = [], []
    visitors = {handle: visitor for handle, action, visitor in readers if action == 'lobby'}
    visits = {v.role: defaultdict(list) for v in visitors.values()}
    current_visit = ContextVar('current_visit', default=None)
    keys = count()
    write_stages = []

    def component(fn, metric, scope=current_visit):
        def call(*args):
            samples = scope.get()
            if samples is None:  # e.g. slow clients also call me
                return fn(*args)
            start = time.monotonic()
            result = fn(*args)
            samples[metric].append(time.monotonic() - start)
            return result
        return call

    # Measure inside the worker thread, excluding dispatch and lock acquisition.
    def timed_execute(directory, handle, action, data, key, **options):
        # Each call runs in its own context, even when threads are reused.
        visitor = visitors.get(handle) if action != 'post' else None
        if action == 'post':
            measurements = defaultdict(list)
            current_post.set(measurements)
        elif visitor:
            samples = visits[visitor.role]
            current_visit.set(samples)
            samples[action + '_wait_ms'].append(TimedSlots.wait.get())
        start = time.monotonic()
        result = service.execute(directory, handle, action, data, key, **options)
        finished = time.monotonic()
        elapsed = finished - start
        if visitor:
            samples[action + '_tx_ms'].append(elapsed)
        if action == 'post':
            write_stages.append((key, start, finished, measurements))
        elif (handle, action) != (publisher, 'me'):  # exclude slow clients released after settlement
            read_stages.append((action, TimedSlots.wait.get(), elapsed))
        return result

    async def rounds():
        # All clients share one loopback address, and all writers share a key.
        # Pace between visits (outside the latency sample), never bypass admission.
        while not app.done.is_set():
            yield
            try:
                await asyncio.wait_for(app.done.wait(), PAUSE_MS / 1000)
            except TimeoutError:
                pass

    async def writer():
        async for _ in rounds():
            start = time.monotonic()
            key = f'load-{next(keys) // 2}'  # send each key twice under contention
            result = await request(address, writer_handle, 'post', POST, key)
            writes.append(time.monotonic() - start)
            if receipts.setdefault(key, result) != result:
                raise RuntimeError('receipt changed on replay')

    async def read(handle, action, data, group_samples=None):
        start = time.monotonic()
        result = await request(address, handle, action, data)
        elapsed = time.monotonic() - start
        reads[action].append(elapsed)
        if group_samples is not None:
            group_samples.append(elapsed)
        return result

    async def viewer():
        async for _ in rounds():
            await read(publisher, 'show', {'task_id': task})

    async def lobby(handle, visitor):
        # Finish each visit even if settlement completes during the identity check.
        samples = visits[visitor.role]
        counts = {'submitted': visitor.submitted, 'disputed': 0}
        async for _ in rounds():
            me, page, wallet, first, elapsed = await visit_lobby(read, handle, lobby_load)
            samples['first_page_ms'].append(first)
            samples['entrance_ms'].append(elapsed)
            # The writer never sees its own new posts on the board.
            items = page['items']
            own_posts = handle == writer_handle
            funded = visitor.available - wallet['available_g'] if own_posts else 0
            if funded < 0 or funded % POST['reward_g']:
                raise RuntimeError('unexpected lobby funding')
            if (me['name'] != me['member_id'] or me['name_lease'] is not None or me['review_counts'] != counts or
                    (wallet['available_g'], wallet['escrow_g']) != (visitor.available - funded, visitor.escrow + funded)):
                raise RuntimeError('unexpected lobby identity or funds')
            seqs = [r['seq'] for r in items]
            limit = BOARD_PREVIEW if lobby_load == 'snapshot' else QUERY_PAGE_SIZE
            if (len(items) > limit or seqs != sorted(set(seqs), reverse=True) or
                    (page['next_before'] is not None and
                     (len(items) != limit or page['next_before'] != token(seqs[-1]))) or
                    any(r['state'] != 'open' or not r['eligible_to_take'] or r['can_cancel'] or
                        r['publisher'] == me['member_id'] or (own_posts and r['seq'] > initial_head) for r in items)):
                raise RuntimeError('unexpected lobby first page')

    async def pager(handle, action, records, samples):
        expected = list(reversed(records))
        if action == 'outcomes':
            totals = {'accepted': len(expected), 'settled': 0, 'arbitrated': 0, 'fallback': 0, 'cancelled': 0}
        else:
            totals = attempt_totals(records)
        before = offset = 0
        pages = 0
        async for _ in rounds():
            page = await read(handle, action, {'before': before} if before else {}, samples)
            before = check_page(page, action, expected, totals, offset) or 0
            if action == 'outcomes' and any(row['closing_event_id'] != records[row['task_id'], row['attempt_id']]
                                            for row in page['items']):
                raise RuntimeError('unexpected closing receipt')
            offset = offset + QUERY_PAGE_SIZE if before else 0
            pages += 1
        if pages < (2 if len(expected) > QUERY_PAGE_SIZE else 1):
            raise RuntimeError('insufficient pagination samples')

    async with loopback(app.app) as address:
        batch = await GuildServer.scan(app)  # startup scan, not part of the periodic samples
        if batch.processed or time.monotonic() >= app.deadline:
            raise RuntimeError('fixture too slow; timers already due before mixed load')
        app.writer = TimedLock()
        with (patch('yonder.server.execute', timed_execute), patch('yonder.server.expire_due', app.timed_scan),
              patch.object(store, 'balance', component(balance, 'balance', current_post)),
              patch.object(dashboard, 'wallet', component(wallet, 'wallet_ms')),
              patch.object(economy, 'wallet', component(wallet, 'wallet_ms')),
              patch.object(attempts, 'review_counts', component(attempts.review_counts, 'reviews_ms')),
              patch('yonder.server.sleep', app.timed_sleep)):
            async with asyncio.timeout(8), asyncio.TaskGroup() as group:
                app.writer.scanner = group.create_task(app.scan_periodically(batch.more))
                release = asyncio.Event()
                for _ in range(SLOW):
                    group.create_task(request(address, publisher, 'me', {}, pause=release))
                for _ in range(WRITERS):
                    group.create_task(writer())
                async with asyncio.TaskGroup() as clients:
                    if not readers:
                        for _ in range(READERS):
                            clients.create_task(viewer())
                    for i, (handle, action, records) in enumerate(readers):
                        if action == 'lobby':
                            clients.create_task(lobby(handle, records))
                        else:
                            samples = control_reads if i == READERS - 1 else peer_reads
                            clients.create_task(pager(handle, action, records, samples))
                    await app.done.wait()
                    app.writer.scanner.cancel()
                release.set()  # don't queue the last visits behind a burst of 32 slow clients

    if not reads or len(writes) < 2 or len(writes) != len(app.writer.writes):
        raise RuntimeError('missing requests or lock samples')
    if Counter(action for action, _, _ in read_stages) != {k: len(v) for k, v in reads.items()}:
        raise RuntimeError('missing read timing samples')
    by_action = {action: {'http_ms': summary(samples),
                          'wait_ms': summary(wait for a, wait, _ in read_stages if a == action),
                          'tx_ms': summary(tx for a, _, tx in read_stages if a == action)}
                 for action, samples in reads.items()}
    report = {'read_ms': summary(t for samples in reads.values() for t in samples), 'read_stages': by_action,
              'write_ms': summary(writes), 'pause_ms': PAUSE_MS, 'new_posts': len(receipts),
              'write_wait_ms': summary(app.writer.writes)}
    write_metrics, holds = write_report(app.writer, write_stages, receipts, writes)
    report.update(write_metrics)
    report.update(app.scan_report(holds))
    if visits:
        actions = ('lobby',) if lobby_load == 'snapshot' else ('me', 'list', 'wallet')
        metrics = {'first_page_ms', 'entrance_ms', 'wallet_ms', 'reviews_ms'}
        metrics.update(a + suffix for a in actions for suffix in ('_wait_ms', '_tx_ms'))
        for role, samples in visits.items():
            if samples.keys() != metrics or len({len(v) for v in samples.values()}) != 1:
                raise RuntimeError(f'incomplete lobby visits for {role}')
        total = sum(len(samples['entrance_ms']) for samples in visits.values())
        if any(len(reads[action]) != total for action in actions):
            raise RuntimeError('incomplete lobby visits')
        report['lobby_load'] = lobby_load
        report['visitors'] = {role: {k: summary(v, 3) for k, v in samples.items()} for role, samples in visits.items()}
        for metric in ('first_page_ms', 'entrance_ms'):
            report[metric] = summary(t for samples in visits.values() for t in samples[metric])
    elif readers:
        report.update(peer_read_ms=summary(peer_reads), control_read_ms=summary(control_reads))
    return report, receipts


def audit_tasks(directory, tasks, receipts, history=0, active=0, pending=0):
    with connect(directory, readonly=True) as db:
        check_database(db)
        if db.execute("SELECT count(*) FROM tasks WHERE state=3").fetchone()[0] != history:
            raise RuntimeError('missing completed history')
        if db.execute("SELECT count(*) FROM tasks WHERE state=1").fetchone()[0] != active:
            raise RuntimeError('unexpected number of active commissions')
        if db.execute("SELECT count(*) FROM tasks WHERE state=2").fetchone()[0] != pending:
            raise RuntimeError('unexpected number of pending reviews')
        reopened = db.execute('''SELECT t.id FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
                                 JOIN attempts a ON a.task_id=t.id AND a.version=1
                                 JOIN events e ON e.object_id=a.id AND e.action=1
                                 JOIN transfers f ON f.event_id=e.id AND f.kind=1
                                 WHERE t.version=2 AND t.state=0 AND c.reward_g=2 AND f.amount_g=1
                                   AND f.source=a.id AND f.destination=a.worker''')
        if sorted(r[0] for r in reopened) != sorted(int(t, 16) for t in tasks):
            raise RuntimeError('expected one timeout and refund per timed attempt')
        # All other tasks have been taken. Match each untaken task to its receipt and funding.
        posts = db.execute('''SELECT e.request_key,t.id,e.id FROM tasks t
                              JOIN events e ON e.object_id=t.id AND e.action=7 AND e.actor=t.publisher
                              JOIN transfers f ON f.event_id=e.id AND f.kind=0 AND f.reference=t.id
                              WHERE t.state=0 AND t.version=1 AND f.amount_g=?
                                AND f.source=t.publisher AND f.destination=t.id''',
                           (POST['reward_g'],))
        if sorted(map(tuple, posts)) != sorted((k, int(r['task_id'], 16), int(r['event_id'], 16)) for k, r in receipts.items()):
            raise RuntimeError('expected one funded commission per post receipt')


def audit(directory, publisher, worker, tasks, receipts, history, active, pending, *, peers, load_pair, writer_handle):
    peer_tasks = sum(map(len, peers.values()))
    audit_tasks(directory, tasks, receipts, history, active + peer_tasks, pending)

    def check(handle, available, escrow):
        extra = len(receipts) * POST['reward_g'] if handle == writer_handle else 0
        result = invoke(directory, handle, 'wallet', {})
        if (result['available_g'], result['escrow_g']) != (available - extra, escrow + extra):
            raise RuntimeError('wallet mismatch after timeouts and replays')

    paid, funded, locked = expected_funds(history, active, pending)
    if peers:
        check(publisher, GRANT - paid - funded, funded)
        check(worker, GRANT + paid - locked, locked)
        for handle, records in peers.items():
            deposit = POST['deposit_g'] * len(records)
            check(handle, GRANT - deposit, deposit)
        paid = locked = 0
        funded = POST['reward_g'] * peer_tasks
    funded += POST['reward_g'] * len(tasks)
    check(load_pair[0], GRANT - paid - funded, funded)
    check(load_pair[1], GRANT + paid - locked, locked)


def main():
    import resource  # Linux drill only; queue accounting tests are portable.

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', type=int, default=0, help='completed commissions before mixed load (0..10000)')
    parser.add_argument('--active', type=int, default=0, help='working commissions before mixed load (0..10000)')
    parser.add_argument('--pending', type=int, default=0, help='submissions awaiting review (0..10000)')
    parser.add_argument('--reconcile', action='store_true', help='accept pending reviews and check all outcomes before load')
    parser.add_argument('--reopen', type=int, help='add twice-reopened commissions and check worker history (0..10000)')
    parser.add_argument('--peers', choices=('idle', 'reading', *LOBBY_MODES),
                        help='measure worker paging or lobby visits alongside short or historical reads')
    parser.add_argument('--writer', choices=('timer', 'publisher', 'worker'),
                        help='post and replay as the timer publisher (default) or a historical member; requires --peers')
    parser.add_argument('--lobby-load', choices=('serial', 'parallel', 'snapshot'),
                        help='compare serial or parallel reads with one snapshot (default); lobby modes only')
    parser.add_argument('--read-slots', type=int, choices=range(1, READERS + 1), default=READ_SLOTS,
                        help='compare concurrent read limits during mixed load (default: server setting)')
    args = parser.parse_args()
    if args.lobby_load and args.peers not in LOBBY_MODES:
        parser.error('--lobby-load requires --peers ' + ', '.join(LOBBY_MODES))
    if args.writer and not args.peers:
        parser.error('--writer requires --peers')
    if (args.peers == 'lobby-all' and args.writer in ('publisher', 'worker') and
            args.lobby_load in ('serial', 'parallel')):
        parser.error('a writer visiting the lobby requires --lobby-load snapshot')
    sizes = dict(history=args.history, active=args.active, pending=args.pending)
    for name, value in sizes.items():
        if not 0 <= value <= 10_000:
            parser.error(f'--{name} must be between 0 and 10000')
    if args.reopen is not None and not 0 <= args.reopen <= 10_000:
        parser.error('--reopen must be between 0 and 10000')
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / 'guild'
        publisher, worker = (Participant() for _ in range(2))
        records = {} if args.reopen is not None or args.peers in ('reading', 'lobby') else None
        report, closed = seed(directory, publisher, worker, **sizes, reconcile_orders=args.reconcile,
                              reopen=args.reopen, records=records)
        report.update(sizes)
        if args.reconcile:
            sizes.update(history=args.history + args.pending, pending=0)
        sizes['history'] += args.reopen or 0
        peers, readers = {}, []
        load_pair = publisher, worker
        if args.peers:
            timer_publisher, timer_worker, peers = seed_peers(directory, publisher)
            load_pair = timer_publisher, timer_worker
            readers = peer_readers(args.peers, peers, publisher, worker, records, closed, **sizes)
            report['peers'] = args.peers
            report['idle_scan_ms'] = measure(expire_due, directory, check=lambda batch: batch.processed == 0)
        report['writer'] = args.writer or ('timer' if peers else 'publisher')
        writer_handle = {'timer': load_pair[0], 'publisher': publisher, 'worker': worker}[report['writer']]
        initial_head = sum(sizes.values()) + sum(map(len, peers.values())) + TIMERS
        app = DrillServer(directory)
        tasks = app.seed_timers(*load_pair)
        report['read_slots'] = args.read_slots
        app.readers = TimedSlots(args.read_slots)
        with writer_session(app) as stats:
            metrics, receipts = asyncio.run(load(app, load_pair[0], tasks[0], readers, args.lobby_load or 'snapshot',
                                                 writer_handle=writer_handle, initial_head=initial_head))
        requests = len(app.writer.holds) + len(app.batches) + 1  # include startup scan
        if stats['requests'] != requests or stats['opens'] != 1:
            raise RuntimeError('unexpected writer connection counts')
        report['write_connection'] = stats
        report.update(metrics)
        audit(directory, publisher, worker, tasks, receipts, **sizes, peers=peers,
              load_pair=load_pair, writer_handle=writer_handle)
        report['peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
