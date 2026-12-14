"""Opt-in Linux loopback drill. See docs/quickstart/docker.md for resource limits."""

import asyncio
from datetime import datetime
from itertools import count
import json
from math import ceil
from pathlib import Path
import resource
import secrets
import tempfile
import time

from yonder.common import digest, encode, invite_code, secret_file
from yonder.httpd import Connections
from yonder.server import GuildServer
from yonder.service import execute
from yonder.store import check_database, connect, initialize, utc_now

SLOW, READERS, WRITERS = 32, 8, 8
TIMERS = 45  # more than two scan batches
GRANT = 100_000
POST = dict(title='test', criteria='text', reward_g=2, deposit_g=1)


def seed(directory, publisher, worker):
    initialize(directory, GRANT)
    root = secret_file(directory / 'root.invite', 'invite')
    execute(directory, publisher, 'join', {'invite': root}, 'root')
    code = invite_code()
    execute(directory, publisher, 'invite', {'invite_hash': digest(code)}, 'invite')
    execute(directory, worker, 'join', {'invite': code}, 'worker')
    terms = {'duration_seconds': 1}
    tasks = [execute(directory, publisher, 'post', POST | terms, f'seed-{i}')['task_id']
             for i in range(TIMERS)]
    # Synchronize only the seed attempts. The HTTP service and scanner use real UTC.
    taken = utc_now()
    for task in tasks:
        receipt = execute(directory, worker, 'take', terms | {'task_id': task, 'version': 1},
                          task, clock=lambda: taken)
    return tasks, datetime.fromisoformat(receipt['deadline_at']).timestamp()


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
    return {'count': len(samples), 'p95': round(samples[ceil(0.95 * len(samples)) - 1] * 1000, 2),
            'max': round(samples[-1] * 1000, 2)}


async def load(app, publisher, task):
    reads, writes, receipts = [], [], {}
    keys = count()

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
    if len({r['task_id'] for r in receipts.values()}) != len(receipts):
        raise RuntimeError('different keys produced the same task')
    return {'read_ms': summary(reads), 'write_ms': summary(writes), 'new_posts': len(receipts),
            'write_wait_ms': summary(app.writer.writes), 'scan_wait_ms': summary(app.writer.scans),
            'expiry_batches': app.batches}


def audit(directory, publisher, worker, tasks, new_posts):
    with connect(directory, readonly=True) as db:
        check_database(db)
        reopened = db.execute('''SELECT t.id FROM tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
                                 JOIN attempts a ON a.task_id=t.id AND a.version=1
                                 JOIN events e ON e.object_id=a.id AND e.action='timeout'
                                 JOIN transfers f ON f.event_id=e.id AND f.kind='forfeit'
                                 WHERE t.version=2 AND t.state='open' AND c.reward_g=3 AND f.amount_g=1
                                   AND f.source='deposit:' || a.id AND f.destination='reward:' || t.id''')
        if sorted(r[0] for r in reopened) != sorted(tasks):
            raise RuntimeError('expected one timeout and forfeit per timed attempt')
    funded = POST['reward_g'] * (TIMERS + new_posts)
    for token, available, escrow in [(publisher, GRANT - funded, funded + TIMERS), (worker, GRANT - TIMERS, 0)]:
        wallet = execute(directory, token, 'wallet', {})
        if (wallet['available_g'], wallet['escrow_g']) != (available, escrow):
            raise RuntimeError('wallet mismatch after timeouts and replays')


def main():
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / 'guild'
        publisher, worker = ('member_' + secrets.token_hex(32) for _ in range(2))
        tasks, deadline = seed(directory, publisher, worker)
        report = asyncio.run(load(DrillServer(directory, deadline), publisher, tasks[0]))
        audit(directory, publisher, worker, tasks, report['new_posts'])
        report['peak_rss_kib'] = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
        print(json.dumps(report, indent=2))


if __name__ == '__main__':
    main()
