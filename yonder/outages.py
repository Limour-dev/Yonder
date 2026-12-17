"""D25: a paused timeline for deadlines only. Never pause UTC event time or grants."""

from datetime import datetime, timedelta
from time import monotonic

from .store import Problem, utc_now


def instant(stamp):
    value = datetime.fromisoformat(stamp)
    if not stamp.endswith('+00:00') or value.isoformat(timespec='microseconds') != stamp:
        raise ValueError('expected UTC YYYY-MM-DDTHH:MM:SS.ffffff+00:00')
    return value


def shift(stamp, micros):
    return (instant(stamp) + timedelta(microseconds=micros)).isoformat(timespec='microseconds')


def tick(db, utc):
    """Map an event time to service time, including during historical replay."""
    row = db.execute('''SELECT cumulative_us FROM outages WHERE resumed_at<=?
                        ORDER BY resumed_at DESC LIMIT 1''', (utc,)).fetchone()
    return shift(utc, -row[0]) if row else utc


def validate(db):
    prior, = db.execute('SELECT created_at FROM genesis').fetchone()
    total = 0
    for start, end, cumulative in db.execute('SELECT * FROM outages ORDER BY started_at'):
        total += (instant(end) - instant(start)) // timedelta.resolution
        if start < prior or end <= start or cumulative != total or db.execute(
                'SELECT 1 FROM events WHERE created_at>? AND created_at<? LIMIT 1', (start, end)).fetchone():
            raise ValueError('inconsistent outage history')
        prior = end


def record(db, start, end):
    """Inside the first sweep transaction. Reject stale or overlapping confirmations."""
    duration = (instant(end) - instant(start)) // timedelta.resolution
    last = db.execute('SELECT resumed_at,cumulative_us FROM outages ORDER BY resumed_at DESC LIMIT 1').fetchone()
    if duration <= 0 or (last and start < last[0]) or db.execute(
            'SELECT 1 FROM genesis WHERE created_at>? UNION ALL SELECT 1 FROM events WHERE created_at>? LIMIT 1',
            (start, start)).fetchone():
        raise ValueError('unverified outage: check clock, last event and last resumption')
    db.execute('INSERT INTO outages VALUES (?,?,?)', (start, end, duration + (last[1] if last else 0)))


# Internal receipts retain service deadlines, like the rows checked by replay.
# Render a retry against its original event time, not the current outage list.
DEADLINES = {'open_until', 'execution_until', 'priority_until', 'review_until', 'entry_until',
             'initial_until', 'appeal_until', 'release_at', 'initial_deadline_at', 'deadline_at',
             'earliest_priority_until', 'earliest_deadline_at', 'earliest_open_until',
             'earliest_entry_until', 'earliest_review_until', 'earliest_close_at'}


def project(db, result, as_of):
    intervals = db.execute('''SELECT started_at,cumulative_us FROM outages WHERE resumed_at<=?
                              ORDER BY resumed_at''', (as_of,)).fetchall()
    if not intervals:
        return result

    def deadline(value, cutoff):
        offset = 0
        for start, cumulative in intervals:
            # A deadline exactly at the beginning was already due. A later
            # interval may affect it only if the earlier one moved it past that start.
            if start >= cutoff or shift(value, offset) <= start:
                break
            offset = cumulative
        return shift(value, offset)

    def visit(item, cutoff):
        if isinstance(item, list):
            for child in item:
                visit(child, cutoff)
        elif isinstance(item, dict):
            cutoff = item.get('closed_at') or item.get('completed_at') or item.get('cancelled_at') or cutoff
            if 'penalty_claim' in item:
                claim = item['penalty_claim']
                # These are evidence, not running deadlines. Later interruptions
                # cannot change the segment boundaries shown to a juror.
                taken, ended = db.execute('''SELECT a.taken_at,e.created_at FROM attempts a
                    JOIN disputes d ON d.attempt_id=a.id JOIN events e ON e.id=d.event_id
                    WHERE a.id=?''', (item['attempt_id'],)).fetchone()
                claim['ended_at'] = ended if claim['reason'] == 'abandon' else deadline(claim['ended_at'], ended)
                for segment in claim['segments']:
                    segment['start'] = taken
                    taken = segment['deadline'] = deadline(segment['deadline'], ended)
            stopped = item.get('submitted_at')
            if item.get('deadline_at') and item.get('attempt_id') and not stopped:
                # Even views without private submission details must stop the
                # same execution clock. Never use a later stop on receipt replay.
                stopped, = db.execute('''SELECT coalesce(
                    (SELECT submitted_at FROM submissions WHERE attempt_id=?1),
                    (SELECT created_at FROM events WHERE object_id=?1 AND action='abandon'))''',
                    (item['attempt_id'],)).fetchone()
            if stopped and stopped > cutoff:
                stopped = None
            for key, value in item.items():
                if key in DEADLINES or (key == 'closes_at' and 'auction_id' in item):
                    if value:
                        stop = stopped if key.endswith('deadline_at') else None
                        item[key] = deadline(value, stop or cutoff)
                elif key == 'terms' and stopped:
                    visit(value, stopped)
                else:
                    visit(value, cutoff)

    visit(result, as_of)
    return result


class Guard:
    """One serialized writer. A suspect sample latches the service closed until restart."""

    def __init__(self, floor):
        self.last = instant(floor)
        self.previous = monotonic()
        self.frozen = False

    def __call__(self):
        stamp = utc_now()
        wall, elapsed = instant(stamp), monotonic()
        drift = (wall - self.last).total_seconds() - (elapsed - self.previous)
        if wall < self.last or abs(drift) > 0.5 or elapsed - self.previous > 10:
            self.frozen = True
        if self.frozen:
            raise Problem('clock_error', 'settlement frozen; verify clock and outage before restart', 503)
        self.last, self.previous = wall, elapsed
        return stamp
