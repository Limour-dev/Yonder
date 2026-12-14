"""Opt-in Linux loopback drill. See docs/quickstart/docker.md for resource limits."""

import argparse
import asyncio
from datetime import datetime
from itertools import count
import json
from math import ceil
from pathlib import Path
import resource
import secrets
from statistics import median
import tempfile
import time
from unittest.mock import patch

from yonder.common import digest, encode, invite_code, secret_file
from yonder.httpd import Connections
from yonder.server import GuildServer
from yonder.service import execute, expire_due
from yonder.store import balance, check_database, connect, escrow_balance, initialize, utc_now, wallet

SLOW, READERS, WRITERS = 32, 8, 8
TIMERS = 45  # more than two scan batches
GRANT = 100_000
POST = dict(title='test', criteria='text', reward_g=2, deposit_g=1)


def measure_wallet(db, member, available, escrow):
    def measure(query, arg, expected):
        samples = []
        for _ in range(20):
            start = time.monotonic()
            result = query(db, arg)
            samples.append(time.monotonic() - start)
            if result != expected:
                raise RuntimeError(f'unexpected {query.__name__} after seeding')
        return summary(samples)

    return {'balance_ms': measure(balance, 'wallet:' + member, available),
            'escrow_ms': measure(escrow_balance, member, escrow),
            'wallet_ms': measure(wallet, member, {'available_g': available, 'escrow_g': escrow})}


def seed(directory, publisher, worker, history, active):
    initialize(directory, GRANT)
    root = secret_file(directory / 'root.invite', 'invite')
    member = execute(directory, publisher, 'join', {'invite': root}, 'root')['member_id']
    code = invite_code()
    execute(directory, publisher, 'invite', {'invite_hash': digest(code)}, 'invite')
    taker = execute(directory, worker, 'join', {'invite': code}, 'worker')['member_id']
    # Keep the WAL open during setup, but use real service transactions and receipts.
    with connect(directory):
        for i in range(history + active):
            key = f'untimed-{i}'
            task = execute(directory, publisher, 'post', POST, key)['task_id']
            taken = execute(directory, worker, 'take', {'task_id': task, 'version': 1}, key)
            if i >= history:
                continue
            ref = {'attempt_id': taken['attempt_id']}
            execute(directory, worker, 'submit', ref | {'body': 'done'}, key)
            execute(directory, publisher, 'accept', ref, key)
    # Compare settled and outstanding escrows before any timers start.
    paid = POST['reward_g'] * history
    funded = POST['reward_g'] * active
    locked = POST['deposit_g'] * active
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        wallets = {'publisher': measure_wallet(db, member, GRANT - paid - funded, funded),
                   'worker': measure_wallet(db, taker, GRANT + paid - locked, locked)}
    terms = {'duration_seconds': 1}
    tasks = [execute(directory, publisher, 'post', POST | terms, f'seed-{i}')['task_id']
             for i in range(TIMERS)]
    # Synchronize only the seed attempts. The HTTP service and scanner use real UTC.
    taken = utc_now()
    for task in tasks:
        receipt = execute(directory, worker, 'take', terms | {'task_id': task, 'version': 1},
                          task, clock=lambda: taken)
    return tasks, datetime.fromisoformat(receipt['deadline_at']).timestamp(), wallets


class TimedLock(asyncio.Lock):
    def __init__(self):
        super().__init__()
        self.writes = []
        self.scans = []
        self.scanner = None

    async def acquire(self):
        samples = self.scans if asyncio.current_task() is self.scanner else self.writes
        start = time.monotonic()
        await super().acquire()
        samples.append(time.monotonic() - start)
        return True


class DrillServer(GuildServer):
    def __init__(self, directory, deadline):
        super().__init__(directory)
        self.deadline = deadline
        self.batches = []
        self.done = asyncio.Event()

    async def scan(self):
        settled = await super().scan()
        if settled:
            self.batches.append({'count': settled, 'lag_ms': round((time.time() - self.deadline) * 1000, 2)})
            if sum(batch['count'] for batch in self.batches) >= TIMERS:
                self.done.set()
        return settled


async def request(address, token, action, data, key='', pause=None):
    body = encode(data)
    head = (f'POST /v1/{action} HTTP/1.1\r\nHost: localhost\r\nAuthorization: Bearer {token}\r\n'
            f'Idempotency-Key: {key}\r\nContent-Type: application/json\r\n'
            f'Content-Length: {len(body)}\r\n\r\n').encode()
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


def summary(seconds):
    samples = sorted(seconds)
    return {'count': len(samples), 'median': round(median(samples) * 1000, 2),
            'p95': round(samples[ceil(0.95 * len(samples)) - 1] * 1000, 2), 'max': round(samples[-1] * 1000, 2)}


async def load(app, publisher, task):
    reads, writes, receipts = [], [], {}
    keys = count()
    posts, replays, scans = {}, [], []

    # Measure inside the worker thread, excluding dispatch and lock acquisition.
    def timed_execute(directory, token, action, data, key):
        start = time.monotonic()
        result = execute(directory, token, action, data, key)
        if action == 'post':  # serialized by GuildServer.writer, not HTTP arrival order
            elapsed = time.monotonic() - start
            if key in posts:
                replays.append(elapsed)
            else:
                posts[key] = elapsed
        return result

    def timed_scan(directory):
        start = time.monotonic()
        settled = expire_due(directory)
        scans.append(time.monotonic() - start)
        return settled

    async def client(writing):
        while not app.done.is_set():
            start = time.monotonic()
            if writing:
                key = f'load-{next(keys) // 2}'  # send each key twice under contention
                result = await request(address, publisher, 'post', POST, key)
                writes.append(time.monotonic() - start)
                if receipts.setdefault(key, result) != result:
                    raise RuntimeError('receipt changed on replay')
            else:
                await request(address, publisher, 'show', {'task_id': task})
                reads.append(time.monotonic() - start)

    listener = await asyncio.start_server(Connections(app.dispatch), '127.0.0.1', 0, start_serving=False)
    async with listener:
        settled = await app.scan()
        if time.time() >= app.deadline:
            raise RuntimeError('fixture too slow; timers already due before mixed load')
        await listener.start_serving()
        address = listener.sockets[0].getsockname()
        app.writer = TimedLock()
        with patch('yonder.server.execute', timed_execute), patch('yonder.server.expire_due', timed_scan):
            async with asyncio.timeout(8), asyncio.TaskGroup() as group:
                app.writer.scanner = group.create_task(app.scan_periodically(settled))
                for _ in range(SLOW):
                    group.create_task(request(address, publisher, 'me', {}, pause=app.done))
                for i in range(READERS + WRITERS):
                    group.create_task(client(i < WRITERS))
                await app.done.wait()
                app.writer.scanner.cancel()

    if not reads or len(writes) < 2 or len(writes) != len(app.writer.writes):
        raise RuntimeError('missing requests or lock samples')
    if (posts.keys() != receipts.keys() or not replays or len(posts) + len(replays) != len(writes)
            or len(scans) != len(app.writer.scans)):
        raise RuntimeError('missing transactions or replay samples')
    if len({r['task_id'] for r in receipts.values()}) != len(receipts):
        raise RuntimeError('different keys produced the same task')
    return {'read_ms': summary(reads), 'write_ms': summary(writes), 'new_posts': len(receipts),
            'write_wait_ms': summary(app.writer.writes), 'scan_wait_ms': summary(app.writer.scans),
            'post_tx_ms': summary(posts.values()), 'replay_tx_ms': summary(replays), 'scan_tx_ms': summary(scans),
            'expiry_batches': app.batches}


def audit(directory, publisher, worker, tasks, new_posts, history, active):
    with connect(directory, readonly=True) as db:
        check_database(db)
        if db.execute("SELECT count(*) FROM tasks WHERE state='completed'").fetchone()[0] != history:
            raise RuntimeError('missing completed history')
        if db.execute("SELECT count(*) FROM tasks WHERE state='working'").fetchone()[0] != active:
            raise RuntimeError('unexpected number of active commissions')
        reopened = db.execute('''SELECT t.id FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
                                 JOIN attempts a ON a.task_id=t.id AND a.version=1
                                 JOIN events e ON e.object_id=a.id AND e.action='timeout'
                                 JOIN transfers f ON f.event_id=e.id AND f.kind='forfeit'
                                 WHERE t.version=2 AND t.state='open' AND c.reward_g=3 AND f.amount_g=1
                                   AND f.source='deposit:' || a.id AND f.destination='reward:' || t.id''')
        if sorted(r[0] for r in reopened) != sorted(tasks):
            raise RuntimeError('expected one timeout and forfeit per timed attempt')
    funded = POST['reward_g'] * (active + TIMERS + new_posts)
    paid = POST['reward_g'] * history
    locked = POST['deposit_g'] * active
    for token, available, escrow in [(publisher, GRANT - paid - funded, funded + TIMERS),
                                     (worker, GRANT + paid - TIMERS - locked, locked)]:
        wallet = execute(directory, token, 'wallet', {})
        if (wallet['available_g'], wallet['escrow_g']) != (available, escrow):
            raise RuntimeError('wallet mismatch after timeouts and replays')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--history', type=int, default=0, help='completed commissions before mixed load (0..10000)')
    parser.add_argument('--active', type=int, default=0, help='working commissions before mixed load (0..10000)')
    args = parser.parse_args()
    for name, value in vars(args).items():
        if not 0 <= value <= 10_000:
            parser.error(f'--{name} must be between 0 and 10000')
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / 'guild'
        publisher, worker = ('member_' + secrets.token_hex(32) for _ in range(2))
        tasks, deadline, wallets = seed(directory, publisher, worker, args.history, args.active)
        report = asyncio.run(load(DrillServer(directory, deadline), publisher, tasks[0]))
        audit(directory, publisher, worker, tasks, report['new_posts'], args.history, args.active)
        report.update(history=args.history, active=args.active, wallets=wallets)
        report['peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
