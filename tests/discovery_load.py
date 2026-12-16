"""Opt-in compact lobby drill in a new temporary guild, over signed loopback HTTP."""

import argparse
import asyncio
import json
from pathlib import Path
import tempfile
from time import monotonic

from tests.capacity import (GRANT, POST, TIMERS, DrillServer, Participant, TimedLock, TimedSlots,
                            audit_tasks, join, request, seed_timers, summary)
from yonder.common import invite_file
from yonder.httpd import Connections
from yonder.server import GuildServer, READ_SLOTS
from yonder.service import execute
from yonder.store import connect, initialize


POSTS = 11


def options(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--members', type=int, default=100, help='total registrations including three staff (4..1000)')
    parser.add_argument('--visitors', type=int, default=32, help='distinct lobby readers (0..96)')
    parser.add_argument('--unrelated', type=int, default=100, help='unrelated open tasks (0..10000)')
    parser.add_argument('--keywords', type=int, choices=(0, 16), default=0, help='subscriptions per visitor')
    parser.add_argument('--pattern', choices=('burst', 'staggered'), default='burst')
    args = parser.parse_args(argv)
    if not 4 <= args.members <= 1000 or not 0 <= args.visitors <= min(96, args.members - 3):
        parser.error('need 4..1000 members and 0..96 visitors, leaving three non-visitors')
    if not 0 <= args.unrelated <= 10000:
        parser.error('need 0..10000 unrelated tasks')
    return args


def seed(directory, args, founder, publisher, worker):
    initialize(directory, GRANT)
    execute(directory, founder, 'join', {'invite': invite_file(directory / 'root.invite')}, 'root')
    visitors, receipts = [], {}
    with connect(directory) as db:
        join(directory, founder, publisher, 'publisher')
        join(directory, founder, worker, 'worker')
        for i in range(args.members - 3):
            reader = Participant()
            member = join(directory, founder, reader, f'reader-{i}')
            if i == 0:
                target = member
            if i < args.visitors:
                visitors.append((reader, member))
                for j in range(args.keywords):
                    execute(directory, reader, 'subscribe', {'keyword': f'渡口{j:02}'}, str(j), connection=db)

        def post(key, **fields):
            receipts[key] = execute(directory, founder, 'post', POST | fields, key, connection=db)

        # Hold relevant work constant and bury it beneath all the unrelated posts.
        post('target', target_member_id=target)
        post('match', title='渡口15')
        for i in range(args.unrelated):
            post(f'board-{i}', title=f'绘制海图 {i}', tags=['地图', '航道'], language='zh-Hans')
        if db.execute('SELECT count(*) FROM members').fetchone()[0] != args.members:
            raise RuntimeError('unexpected registration count')
        if db.execute('SELECT count(*) FROM subscriptions').fetchone()[0] != args.visitors * args.keywords:
            raise RuntimeError('unexpected subscription count')
    return visitors, receipts


def check_lobby(reply, member, targeted, keywords):
    counts = dict(target=int(targeted), keyword=int(bool(keywords)), preference=0, priority=0)
    alerts = reply['opportunities']
    if (reply['member_id'] != member or 'tasks' in reply or alerts['reason_counts'] != counts or
            alerts['total'] != sum(counts.values())):
        raise RuntimeError('incorrect compact lobby')


class ReadSlots(TimedSlots):
    def __init__(self):
        super().__init__(READ_SLOTS)
        self.waits = []
        self.active = self.peak = 0

    async def acquire(self):
        await super().acquire()
        self.waits.append(self.wait.get())
        self.active += 1
        self.peak = max(self.peak, self.active)
        return True

    def release(self):
        self.active -= 1
        super().release()


class Traffic:
    """One sample includes the challenge, signature and action, not the scheduled sleep."""
    def __init__(self):
        self.active = self.peak = self.errors = 0
        self.starts, self.ends, self.latency, self.delay = [], [], [], []

    async def send(self, when, *args):
        await asyncio.sleep(max(0, when - monotonic()))
        start = monotonic()
        self.starts.append(start)
        self.delay.append(start - when)
        self.active += 1
        self.peak = max(self.peak, self.active)
        try:
            return await request(*args)
        except (OSError, RuntimeError, ValueError):
            self.errors += 1
            return None
        finally:
            self.active -= 1
            end = monotonic()
            self.ends.append(end)
            self.latency.append(end - start)

    def report(self, waits):
        n = len(self.latency)
        if not self.errors and len(waits) != n:
            raise RuntimeError('missing server queue samples')
        return dict(requests=n, peak_in_flight=self.peak, errors=self.errors,
                    error_rate=self.errors / n if n else None,
                    requests_per_second=round(n / (max(self.ends) - min(self.starts)), 2) if n else None,
                    http_ms=summary(self.latency) if n else None,
                    start_delay_ms=summary(self.delay) if n else None,
                    wait_ms=summary(waits, 3) if waits else None)


async def load(app, visitors, publisher, args, receipts):
    reads, writes = Traffic(), Traffic()
    clients = Connections(app.dispatch)
    listener = await asyncio.start_server(clients, '127.0.0.1', 0, start_serving=False)
    address = listener.sockets[0].getsockname()

    async def visit(i, reader, member):
        offset = -0.02 if args.pattern == 'burst' else 0.5 * ((i + 0.5) / len(visitors) - 0.5)
        reply = await reads.send(center + offset, address, reader, 'lobby', {'skip_tasks': True})
        if reply is not None:
            check_lobby(reply, member, i == 0, args.keywords)

    async def post(i):
        key = f'live-{i}'
        result = await writes.send(center - 0.25 + i * 0.05, address, publisher, 'post', POST, key)
        if result is not None:
            receipts[key] = result

    async with listener:
        if await GuildServer.scan(app) or monotonic() >= app.deadline:
            raise RuntimeError('timers already due before load')
        app.readers = ReadSlots()
        app.writer = TimedLock()
        await listener.start_serving()
        try:
            async with asyncio.timeout(60), asyncio.TaskGroup() as group:
                # Aim at the first periodic scan, not at fixture creation time.
                center = monotonic() + 1
                app.writer.scanner = group.create_task(app.scan_periodically(0))
                async with asyncio.TaskGroup() as traffic:
                    for i, (reader, member) in enumerate(visitors):
                        traffic.create_task(visit(i, reader, member))
                    for i in range(POSTS):
                        traffic.create_task(post(i))
                    await app.done.wait()
                app.writer.scanner.cancel()
        finally:
            clients.stop()

    batches = [dict(count=n, lag_ms=round((returned - app.deadline) * 1000, 3),
                    wait_ms=round((scan.acquired - scan.waiting) * 1000, 3))
               for (n, returned), scan in zip(app.batches, app.writer.scans) if n]
    if sum(b['count'] for b in batches) != TIMERS:
        raise RuntimeError('missing expiry samples')
    return dict(lobby=reads.report(app.readers.waits), post=writes.report(app.writer.writes),
                read_slots=READ_SLOTS, peak_read_slots=app.readers.peak,
                scheduled_scan_lag_ms=round((center - app.deadline) * 1000, 3), expiry_batches=batches)


def run(args):
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp) / 'guild'
        founder, publisher, worker = Participant(), Participant(), Participant()
        visitors, receipts = seed(directory, args, founder, publisher, worker)
        # A different publisher keeps write-side wallet history independent of board size.
        tasks, deadline = seed_timers(directory, publisher, worker)
        app = DrillServer(directory, deadline)
        try:
            report = vars(args) | asyncio.run(load(app, visitors, publisher, args, receipts))
        finally:
            app.worker.shutdown()
        report['audited'] = False
        if report['post']['errors']:
            return report  # A lost reply does not establish whether the post committed.
        audit_tasks(directory, tasks, receipts)
        board_cost = (args.unrelated + 2) * POST['reward_g']
        live_cost = (POSTS + TIMERS) * POST['reward_g']
        forfeits = TIMERS * POST['deposit_g']
        for handle, available, held in [(founder, GRANT - board_cost, board_cost),
                                        (publisher, GRANT - live_cost, live_cost + forfeits),
                                        (worker, GRANT - forfeits, 0)]:
            funds = execute(directory, handle, 'wallet', {})
            if (funds['available_g'], funds['escrow_g']) != (available, held):
                raise RuntimeError('unexpected wallet after load')
        report['audited'] = True
        return report


if __name__ == '__main__':
    result = run(options())
    print(json.dumps(result, indent=2))
    if result['lobby']['errors'] or result['post']['errors']:
        raise SystemExit(1)
