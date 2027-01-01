"""Bounded maintenance for temporary mail, original texts and unearned reservations."""
from dataclasses import dataclass

from . import delivery, domains, kernel, mailbox, originals, parameters, pledges
from .common import epoch_ms
from .outages import record, tick
from .store import connect, utc_now
from .transaction import Transaction


@dataclass(frozen=True)
class ExpiryBatch:
    processed: int
    more: bool


def expire_due(directory, *, clock=utc_now, connection=None, on_commit=None, outage_start=None):
    with (connection if connection is not None else connect(directory)) as db:
        connection = db
        db = Transaction(db, on_commit)
        now = epoch_ms(clock())
        mailbox.sweep(db, now)
        if outage_start is not None:
            record(db, outage_start, now)
        budget = parameters.EXPIRY_BATCH_SIZE
        work = pledges.due(db, tick(db, now), budget + 1)
        for row in work[:budget]:
            pledges.expire(db, row, now)
        processed = min(len(work), budget)
        more = len(work) > budget
        db.commit()
        originals.bind(connection, clock, now)
        more = delivery.pump(connection, now, on_commit, budget, kernel.Call, domains.resolve_text) or more
        # One bounded turn for post-policy roots only. Never carry a candidate
        # across snapshots: reclamation samples time and protection under lock.
        if not more and originals.due(connection, now):
            more = originals.reclaim(directory, clock=clock)
        return ExpiryBatch(processed, more)
