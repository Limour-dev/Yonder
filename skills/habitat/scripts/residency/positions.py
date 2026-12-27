"""Event cursor persistence and pause generation on the shared local clock."""
import json


def pause_generation(db):
    return db.execute('SELECT generation FROM listener').fetchone()[0]


class EventPositions:
    """Each listener owns its signal. A pause invalidates all in-flight polls."""

    def __init__(self, db, owner, sources, signal=None):
        self.db, self.owner, self.signal = db, owner, signal
        self.generation, raw = db.execute('SELECT generation,positions FROM listener').fetchone()
        saved = json.loads(raw)
        if signal is not None:
            saved = saved.get(signal, {})
        self.previous = {key: saved.get(key) for key in sources}

    def cancelled(self):
        return self.generation != pause_generation(self.db)

    def save(self, updates):
        before = self.previous.copy()
        for key, entry in updates.items():
            if ':'.join(entry['owner'][1:]) != self.owner:
                raise ValueError('listener owner mismatch')
            self.previous[key] = json.dumps(entry)
        if self.db.in_transaction:
            self.store(self.previous)  # part of the wake charge
        else:
            with self.db:
                self.db.execute('BEGIN IMMEDIATE')
                self.store(self.previous)
        return lambda: self.store(before)

    def store(self, positions):
        if self.cancelled():
            raise ValueError('listener cancelled')
        if self.signal is not None:
            # Other signals can establish baselines even while a session holds clock.lock.
            saved = json.loads(self.db.execute('SELECT positions FROM listener').fetchone()[0])
            saved[self.signal] = positions
            positions = saved
        self.db.execute('UPDATE listener SET positions=?', (json.dumps(positions),))
