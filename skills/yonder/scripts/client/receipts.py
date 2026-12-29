"""What survives a lost reply. No body, open stream or credential belongs to a receipt."""
from contextlib import contextmanager
from dataclasses import dataclass
import json
from pathlib import Path
import secrets

from .brief import private_database
from .common import encode, index, valid_id, valid_receipt


CACHE_ERROR = dict(error='write_state_unavailable', hint='check private writes.sqlite3; verify any receipt before retrying')


@contextmanager
def reservation(session):
    """Reserve all parts of one decision together. Never hold the lock while sending."""
    with private_database(session.paths.home / 'writes.sqlite3') as db:
        db.execute('BEGIN IMMEDIATE')
        yield db


def edition(db, request, condition, identify):
    """An index into pending, not another copy of the decision. Retire both together."""
    db.execute('CREATE TABLE IF NOT EXISTS editions (request BLOB PRIMARY KEY, intent BLOB NOT NULL)')
    db.execute('''CREATE TRIGGER IF NOT EXISTS forget_edition AFTER DELETE ON pending
                  BEGIN DELETE FROM editions WHERE intent=OLD.intent; END''')
    row = db.execute('''SELECT intent,version FROM editions LEFT JOIN pending USING(intent)
                        WHERE request=?''', (request,)).fetchone()
    if row:
        intent, version = row
        if identify(version) != intent:
            raise OSError('inconsistent edition')
        return intent, version
    version = condition.read(db)
    intent = identify(version)
    db.execute('INSERT INTO editions VALUES (?,?)', (request, intent))
    return intent, version


@dataclass(frozen=True)
class Manifest:
    """A list of content addresses, never a copy of someone else's definitions."""
    fingerprint: bytes
    questions: tuple[str, ...]

    @classmethod
    def lookup(cls, db, slot):
        db.execute('''CREATE TABLE IF NOT EXISTS manifests (
                      slot BLOB PRIMARY KEY, fingerprint BLOB NOT NULL, questions BLOB NOT NULL)''')
        row = db.execute('SELECT fingerprint,questions FROM manifests WHERE slot=?', (slot,)).fetchone()
        if row:
            return cls(row[0], tuple(json.loads(row[1])))

    def pin(self, db, slot, pending):
        # Inspection can require distant reads. Recheck under the reservation lock
        # so two writers cannot choose different contents or revive a settled key.
        if pending and not pending.active(db):
            raise OSError('decision already settled')
        prior = self.lookup(db, slot)
        if prior:
            return prior == self
        db.execute('INSERT INTO manifests VALUES (?,?,?)', (slot, self.fingerprint, encode(self.questions)))
        return True


def forget_manifest(db, token):
    if db.execute("SELECT 1 FROM sqlite_schema WHERE name='manifests'").fetchone():
        db.execute('DELETE FROM manifests WHERE slot=?', (token.encode(),))


@dataclass(frozen=True)
class Pending:
    path: Path
    intent: bytes
    token: str
    version: int | None
    resumed: bool
    envelope: tuple[bytes, bytes] | None = None

    @classmethod
    def reserve(cls, db, session, action, data, *, upload_size=None, envelope=None, condition=None):
        def fingerprint(fields):
            # A literal digest is not an upload.
            return index(session.scope, action, fields if upload_size is None else [fields, upload_size])

        db.execute('''CREATE TABLE IF NOT EXISTS pending (intent BLOB PRIMARY KEY, token TEXT NOT NULL,
                      version INTEGER, shared INTEGER DEFAULT 0)''')
        intent = fingerprint(data)
        version = None
        if condition and condition.field == 'revision_id':
            # The same edit can come back through a C, an explicit E, or the reader's
            # original words. All three must meet at the same fully qualified intent.
            request = condition.target + intent
            intent, version = edition(db, request, condition, lambda v: fingerprint(data | condition.fields(v)))
        row = db.execute('SELECT token,version FROM pending WHERE intent=?', (intent,)).fetchone()
        if row:
            token, saved = row
            if version is None:
                version = saved
            db.execute('UPDATE pending SET shared=1, version=? WHERE intent=?', (version, intent))
        else:
            token = 'auto:' + secrets.token_hex(16)
            if condition and version is None:
                version = condition.read(db)
            db.execute('INSERT INTO pending(intent,token,version) VALUES (?,?,?)', (intent, token, version))
        return cls(session.paths.home / 'writes.sqlite3', intent, token, version, bool(row), envelope)

    def active(self, db):
        return db.execute('SELECT 1 FROM pending WHERE intent=? AND token=?', (self.intent, self.token)).fetchone()

    def release(self, *, exclusive=False):
        """Late output cannot settle a later decision, even with identical wording."""
        with private_database(self.path) as db:
            removed = db.execute('DELETE FROM pending WHERE intent=? AND token=? AND (shared=0 OR ?)',
                                 (self.intent, self.token, not exclusive)).rowcount
            if removed:
                forget_manifest(db, self.token)
            if removed and self.envelope:
                if not db.execute('DELETE FROM sealed WHERE intent=? AND mac=?', self.envelope).rowcount:
                    raise OSError('self-addressed envelope changed')
            return bool(removed)

    def confirm(self, result, receipts):
        receipts.append(self.release)

    def refuse(self, stale):
        # A stale condition is checked after receipt lookup. An authentication refusal
        # can settle only an attempt nobody else has made.
        return self.release(exclusive=not stale)


@dataclass(frozen=True)
class Batch:
    """One key per position. Confirm each write now; retire the batch only after output."""
    path: Path
    intent: bytes
    token: str
    confirmed: dict

    @classmethod
    def reserve(cls, session, items):
        intent = index(session.scope, 'batch', items)
        with reservation(session) as db:
            db.execute('CREATE TABLE IF NOT EXISTS batches (intent BLOB PRIMARY KEY, token TEXT, done BLOB)')
            row = db.execute('SELECT token,done FROM batches WHERE intent=?', (intent,)).fetchone()
            if row:
                token, saved = row
                slots = json.loads(saved)
            else:
                token = secrets.token_hex(16)
                slots = {str(i): 'ready' for i, item in enumerate(items) if item['action'] != 'read'}
                db.execute('INSERT INTO batches VALUES (?,?,?)', (intent, token, encode(slots)))
        # Receipts are final. Reading them again requires neither a lock nor a trip to the guild.
        confirmed = {i: value for i, value in slots.items() if isinstance(value, dict)}
        if not all(valid_receipt(value) for value in confirmed.values()):
            raise OSError('invalid saved receipt')
        return cls(session.paths.home / 'writes.sqlite3', intent, token, confirmed)

    @contextmanager
    def journal(self):
        with private_database(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT done FROM batches WHERE intent=? AND token=?', (self.intent, self.token)).fetchone()
            if not row:
                raise OSError('batch already delivered')
            slots = json.loads(row[0])
            yield db, slots
            db.execute('UPDATE batches SET done=? WHERE intent=?', (encode(slots), self.intent))

    def take(self, position):
        # An absent position on an unfinished sheet has no proof it was never sent.
        with self.journal() as (_, slots):
            prior = slots.get(position)
            if isinstance(prior, dict):
                return prior | {'skipped': True}
            resumed = prior != 'ready'
            slots[position] = 'shared' if resumed else 'pending'
        return Slot(self, position, resumed)

    def clear(self):
        with private_database(self.path) as db:
            db.execute('DELETE FROM batches WHERE intent=? AND token=?', (self.intent, self.token))


@dataclass(frozen=True)
class Slot:
    batch: Batch
    position: str
    resumed: bool
    version = None

    @property
    def token(self):
        return f'batch:{self.batch.token}:{self.position}'

    def active(self, db):
        row = db.execute('SELECT done FROM batches WHERE intent=? AND token=?',
                         (self.batch.intent, self.batch.token)).fetchone()
        return row and json.loads(row[0]).get(self.position) in ('pending', 'shared')

    def confirm(self, result, receipts):
        with self.batch.journal() as (db, slots):
            forget_manifest(db, self.token)
            slots[self.position] = {k: v for k, v in result.items() if k.endswith('_id') and valid_id(v)}

    def refuse(self, stale):
        with self.batch.journal() as (_, slots):
            if slots[self.position] != 'pending':
                return False
            slots[self.position] = 'ready'
            return True


def finish(pending, status, result, receipts):
    """Only a receipt, or a refusal covering every attempt, can settle a decision."""
    if status == 200 and not valid_receipt(result):
        status, result = 1, dict(error='invalid_receipt')
    result = result.copy()
    result.pop('retry', None)
    if status == 200:
        pending.confirm(result, receipts)
        if pending.resumed:
            result['resumed'] = True
        return status, result
    if result.get('error') == 'receipt_lost':
        return status, result | dict(hint='回执已不可核实，未重新投递。先与对方核对，不要换操作号补发。')
    if settle_refusal(pending, status, result):
        return status, result
    return status, result | dict(outcome='unknown', hint='仍不能确认结果，请先核对原件或流水，不要另发。')


def settle_refusal(pending, status, result):
    outcome, recovery = result.get('outcome'), result.get('recovery')
    if not 400 <= status < 500 or status == 408 or outcome == 'unknown' or recovery == 'key_conflict':
        return False
    if recovery in ('retry', 'unavailable'):
        return not pending.resumed and outcome == 'rejected'  # Keep the original key.
    stale = pending.version is not None and recovery == 'refresh' and result.get('error') in ('state_changed', 'space_changed')
    return pending.refuse(stale)
