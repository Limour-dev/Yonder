"""Bounded maintenance for leases, temporary mail and unearned reservations."""
from dataclasses import dataclass
from itertools import islice

from . import delivery, kernel, mailbox, names, originals, parameters, pledges
from .common import epoch_ms
from .outages import record, tick
from .store import connect, utc_now
from .transaction import Transaction


@dataclass(frozen=True)
class ExpiryBatch:
    processed: int
    more: bool


def due_work(db, now, limit):
    queues = ((names.expire, names.due(db, now, limit)), (pledges.expire, pledges.due(db, tick(db, now), limit)))
    for i in range(max(len(rows) for _, rows in queues)):
        for apply, rows in queues:
            if i < len(rows):
                yield apply, rows[i]


def expire_due(directory, *, clock=utc_now, connection=None, on_commit=None, outage_start=None):
    with (connection if connection is not None else connect(directory)) as db:
        connection = db
        db = Transaction(db, on_commit)
        now = epoch_ms(clock())
        mailbox.sweep(db, now)
        if outage_start is not None:
            record(db, outage_start, now)
        budget = parameters.EXPIRY_BATCH_SIZE
        work = due_work(db, now, budget + 1)
        processed = 0
        for apply, row in islice(work, budget):
            apply(db, row, now)
            processed += 1
        more = next(work, None) is not None
        db.commit()
        more = delivery.pump(connection, now, on_commit, budget, kernel.Call) or more
        # One bounded turn for post-policy roots only. Never carry a candidate
        # across snapshots: reclamation samples time and protection under lock.
        if not more and originals.due(connection, now):
            more = originals.reclaim(directory, clock=clock)
        return ExpiryBatch(processed, more)
