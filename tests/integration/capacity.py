"""Optional disposable SQLite drill: concurrent notice readers, signatures and settlement."""
import argparse
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

from tests.api.guild import key_hash
from yonder.common import deadline_after, digest
from yonder.genesis import initialize
from yonder.inspection import inspect_guild
from yonder.secret_files import invite_code
from yonder.service import invoke
from yonder.store import connect, utc_now
from yonder.transitions import expire_due


@contextmanager
def guild(*, members=2):
    with TemporaryDirectory() as root:
        path = Path(root) / 'guild'
        # Admission costs three days of income per invitation, including the
        # unclaimed opening letter. Let the issuer actually earn the budget.
        initialize(path, history_days=max(100, 3 * members + 10), daily_g=10000, unclaimed_cap_g=100000)
        with connect(path, readonly=True) as db:
            a = db.execute('SELECT key_hash FROM credentials').fetchone()[0].hex()
        b = key_hash()
        join(path, a, b)
        yield path, a, b


def join(path, founder, member):
    code = invite_code()
    invoke(path, founder, 'invite', dict(invite_hash=digest(code)), digest(code))
    invoke(path, member, 'join', dict(invite=code), 'join')


def read(path, actor, action, **data):
    return invoke(path, actor, action, data, connection=connect(path, readonly=True))


def seed(path, a, b, history, active=0, pending=0):
    alice, bob = (read(path, key, 'me')['member_id'] for key in (a, b))
    for i in range(history + active + pending):
        key = str(i)
        work = invoke(path, b, 'make-promise', dict(statement=f'Experiment {i}'), key)['promise_id']
        terms = dict(statement='Reproduce', work_id=work, amount_g=1, recipient_id=bob,
                     reviewer_ids=[alice], duration_seconds=86400)
        pledge = invoke(path, a, 'back-promise', terms, key)['promise_id']
        if i >= history + pending:
            continue
        delivery = invoke(path, b, 'fulfil-promise', dict(promise_id=work, body=f'Result {i}'), 'deliver-' + key)
        if i < history:
            approval = dict(delivery_id=delivery['event_id'], promise_ids=[pledge])
            receipt = invoke(path, a, 'confirm-delivery', approval, 'confirm-' + key)
            if receipt['paid_ids'] != [pledge] or invoke(path, a, 'confirm-delivery', approval, 'confirm-' + key) != receipt:
                raise AssertionError('payment replay')


def mixed(path, publisher, readers, posts, *, stagger=False):
    def visit(actor):
        start = perf_counter()
        page = read(path, actor, 'search')
        ids = [i['article_id'] for i in page['items']]
        if ids != sorted(set(ids), reverse=True):
            raise AssertionError('shelf order')
        read(path, actor, 'promises', personal='review')
        return perf_counter() - start

    start = perf_counter()
    with ThreadPoolExecutor(max_workers=16) as pool:
        samples = []
        for i in range(posts):
            if i == 0 or stagger:
                samples.extend(pool.submit(visit, actor) for actor in readers)
            data = dict(title=f'Index {i}', body='Compare two methods', share_with_guild=True)
            receipt = invoke(path, publisher, 'publish-article', data, f'post-{i}')
            if invoke(path, publisher, 'publish-article', data, f'post-{i}') != receipt:
                raise AssertionError('post replay')
        times = sorted(f.result() for f in samples)
    print('posts', posts, 'reads', len(times), 'seconds', round(perf_counter() - start, 3),
          'read_p95_ms', round(1000 * times[int(len(times) * .95)], 2) if times else None)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for flag in ('history', 'active', 'pending'):
        parser.add_argument('--' + flag, type=int, default=0)
    args = parser.parse_args()
    if not all(0 <= n <= 10000 for n in vars(args).values()):
        parser.error('use 0..10000 promises per group')
    with guild() as (path, a, b):
        opening = {actor: read(path, actor, 'wallet')['available_g'] for actor in (a, b)}
        seed(path, a, b, **vars(args))
        mixed(path, a, [a, b] * 16, 32)
        clock = lambda: deadline_after(utc_now(), 86401)
        due = inspect_guild(path, clock=clock)['timers']['due_count']
        if due != args.active + args.pending:
            raise AssertionError('reservation count')
        while expire_due(path, clock=clock).processed:
            pass
        if inspect_guild(path, clock=clock)['timers']['active_count']:
            raise AssertionError('timer backlog')
        for key, delta in ((a, -args.history), (b, args.history)):
            funds = read(path, key, 'wallet')
            if funds['escrow_g'] or funds['available_g'] != opening[key] + delta:
                raise AssertionError('settlement')


if __name__ == '__main__':
    main()
