"""Event cursor persistence and pause generation on the shared local clock."""
import json


def pause_generation(db):
    # Older clocks have no listener table until first pause or subscription.
    if not db.execute("SELECT 1 FROM sqlite_master WHERE name='listener'").fetchone():
        return 0
    return db.execute('SELECT generation FROM listener').fetchone()[0]


def event_table(db):
    # Additive, private host state. Existing v2 clocks, appointments and counters stay intact.
    db.execute('''CREATE TABLE IF NOT EXISTS listener (
                  id INTEGER PRIMARY KEY CHECK(id=1), generation INTEGER NOT NULL, positions TEXT NOT NULL) STRICT''')
    db.execute("INSERT OR IGNORE INTO listener VALUES (1,0,'{}')")


class EventPositions:
    """wait_client.resume adapter. Only the listener holds listen.lock; pause invalidates in-flight polls."""

    def __init__(self, db, owner, sources):
        self.db, self.owner = db, owner
        with db:
            event_table(db)
            self.generation, raw = db.execute('SELECT generation,positions FROM listener').fetchone()
        saved = json.loads(raw)
        self.previous = {key: saved.get(key) for key in sources}

    def cancelled(self):
        return self.generation != self.db.execute('SELECT generation FROM listener').fetchone()[0]

    def save(self, updates):
        for key, entry in updates.items():
            if ':'.join(entry['owner'][1:]) != self.owner:
                raise ValueError('listener owner mismatch')
            self.previous[key] = json.dumps(entry)
        # Baseline saves happen before parking; event saves participate in the caller's charge.
        standalone = not self.db.in_transaction
        changed = self.db.execute('UPDATE listener SET positions=? WHERE generation=?',
                                  (json.dumps(self.previous), self.generation))
        if not changed.rowcount:
            raise ValueError('listener cancelled')
        if standalone:
            self.db.commit()
