"""Fixed-count SQLite writer drill. Use the same resource limits as tests.integration.capacity."""

import argparse
import asyncio
from collections import defaultdict
import json
from math import ceil
from pathlib import Path
import tempfile

from .capacity import (POST, attempt_totals, audit, check_page, current_post, seed,
                       summary, writer_session)
from tests.api.guild import key_hash
from yonder.contract import adapter
from yonder.domains import OPERATIONS
from yonder.server import GuildServer
from yonder.store import DB_NAME, connect
from yonder.parameters import QUERY_PAGE_SIZE


def wal_sample(path):
    # SQLite WAL header, offset 12: checkpoint sequence, incremented when a writer
    # starts over at frame 1. File length alone can't distinguish reuse from growth.
    # Sample between writes; even a PASSIVE checkpoint would perturb this drill.
    with path.open('rb') as stream:
        header = stream.read(32)
        if len(header) != 32:
            raise RuntimeError('missing WAL header after commit')
        return int.from_bytes(header[12:16], 'big'), stream.seek(0, 2)


async def exercise(app, publisher, worker, records, posts, pin_reader):
    directory = app.directory
    if (await app.scan()).processed:  # open the shared writer before taking the snapshot
        raise RuntimeError('unexpected expiry during WAL drill')
    expected, totals = list(reversed(records)), attempt_totals(records)
    before = offset = 0
    receipts = {}
    wal = directory / (DB_NAME + '-wal')
    sequence = None

    async def call(handle, action, data, key=''):
        result = await app.outcome(handle, action, data, key)
        return adapter(OPERATIONS[action].result).validate_python(result)

    async def phase():
        nonlocal before, offset, sequence
        commits, restarts = [], []
        for index in range(1, posts + 1):
            key = f'wal-{len(receipts)}'
            samples = defaultdict(list)
            token = current_post.set(samples)
            try:
                receipt, page = await asyncio.gather(call(publisher, 'post', POST, key),
                                                     call(worker, 'attempts', {'before': before} if before else {}))
                commit, = samples['commit']
                replay = await call(publisher, 'post', POST, key)
            finally:
                current_post.reset(token)
            if receipt != replay or len(samples['commit']) != 1:
                raise RuntimeError('expected one commit and an identical replay')
            receipts[key] = receipt
            commits.append(commit)
            before = check_page(page, 'attempts', expected, totals, offset) or 0
            offset = offset + QUERY_PAGE_SIZE if before else 0
            current, size = wal_sample(wal)
            if sequence is not None and current != sequence:
                restarts.append(index)
            sequence = current
        latency = summary(commits, 3)
        latency.update(p99=round(sorted(commits)[ceil(0.99 * posts) - 1] * 1000, 3),
                       first=round(commits[0] * 1000, 3))
        return dict(commit_ms=latency, restart_posts=restarts, wal_end_bytes=size)

    with connect(directory, readonly=True) as reader:
        def head():
            return reader.execute('SELECT max(seq) FROM tasks').fetchone()[0]

        reader.execute('BEGIN')
        initial = head()  # BEGIN alone does not establish a read snapshot.
        if not pin_reader:
            reader.rollback()
        first = await phase()
        if head() != initial + (0 if pin_reader else posts):
            raise RuntimeError('unexpected task visibility during first phase')
        if pin_reader and first['restart_posts']:
            raise RuntimeError('WAL restarted while a snapshot was pinned')
        reader.rollback()
        if head() != initial + posts:
            raise RuntimeError('missing posts after releasing snapshot')
    second = await phase()
    return dict(first=first, second=second), receipts


def drill(directory, posts, pin_reader, history):
    publisher, worker = key_hash(), key_hash()
    records = {}
    sizes = dict(history=history, active=QUERY_PAGE_SIZE + 1, pending=0)
    seed(directory, publisher, worker, **sizes, reconcile_orders=False, reopen=None, records=records)
    app = GuildServer(directory)
    with writer_session(app) as stats:
        phases, receipts = asyncio.run(exercise(app, publisher, worker, records, posts, pin_reader))
    if stats['opens'] != 1 or stats['requests'] != 4 * posts + 1 or len(receipts) != 2 * posts:
        raise RuntimeError('unexpected WAL drill request counts')
    audit(directory, publisher, worker, [], receipts, **sizes, peers={},
          load_pair=(publisher, worker), writer_handle=publisher)
    return dict(history=history, posts_per_phase=posts, pin_reader=pin_reader, write_connection=stats, **phases)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--posts', type=int, default=256, help='new posts per phase (2..1000)')
    parser.add_argument('--history', type=int, default=0, help='completed commissions before the drill (0..10000)')
    parser.add_argument('--pin-reader', action='store_true', help='hold a read snapshot throughout the first phase')
    args = parser.parse_args()
    if not 2 <= args.posts <= 1000 or not 0 <= args.history <= 10000:
        parser.error('expected --posts 2..1000 and --history 0..10000')
    with tempfile.TemporaryDirectory() as tmp:
        print(json.dumps(drill(Path(tmp) / 'guild', **vars(args)), indent=2))


if __name__ == '__main__':
    main()
