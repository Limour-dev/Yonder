"""What survives a lost reply. No body, open stream or credential belongs to a receipt."""
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
import secrets

from . import marks
from .brief import private_database
from .common import index, valid_receipt


CACHE_ERROR = dict(error='write_state_unavailable', hint='check private writes.sqlite3; verify any receipt before retrying')


@contextmanager
def reservation(session):
    """Reserve all parts of one decision together. Never hold the lock while sending."""
    with private_database(session.paths.home / 'writes.sqlite3') as db:
        db.execute('BEGIN IMMEDIATE')
        yield db


@dataclass(frozen=True)
class Pending:
    path: Path
    intent: bytes
    token: str
    version: int | None
    resumed: bool
    envelope: tuple[bytes, bytes] | None = None

    @classmethod
    def reserve(cls, db, session, action, data, *, upload_size=None, envelope=None):
        # Fingerprint before supplying the observed roster version. A literal digest is not an upload.
        intent = index(session.scope, action, data if upload_size is None else [data, upload_size])
        guarded = 'version' in data and data['version'] is None
        db.execute('''CREATE TABLE IF NOT EXISTS pending (intent BLOB PRIMARY KEY, token TEXT NOT NULL,
                      version INTEGER, shared INTEGER DEFAULT 0)''')
        row = db.execute('SELECT token,version FROM pending WHERE intent=?', (intent,)).fetchone()
        if row:
            token, version = row
            db.execute('UPDATE pending SET shared=1 WHERE intent=?', (intent,))
        else:
            token = 'auto:' + secrets.token_hex(16)
            version = marks.space_version(db, session.scope, action, data) if guarded else None
            db.execute('INSERT INTO pending(intent,token,version) VALUES (?,?,?)', (intent, token, version))
        if guarded and type(version) is not int:
            raise OSError('missing guard')
        return cls(session.paths.home / 'writes.sqlite3', intent, token, version, bool(row), envelope)

    def release(self, *, exclusive=False):
        """Late output cannot settle a later decision, even with identical wording."""
        with private_database(self.path) as db:
            removed = db.execute('DELETE FROM pending WHERE intent=? AND token=? AND (shared=0 OR ?)',
                                 (self.intent, self.token, not exclusive)).rowcount
            if removed and self.envelope:
                if not db.execute('DELETE FROM sealed WHERE intent=? AND mac=?', self.envelope).rowcount:
                    raise OSError('self-addressed envelope changed')
            return bool(removed)

    def finish(self, status, result, receipts):
        """A receipt settles the decision only when it reaches the resident."""
        if status == 200 and not valid_receipt(result):
            status, result = 1, dict(error='invalid_receipt')
        result = result.copy()
        result.pop('retry', None)
        if status == 200:
            receipts.append(self.release)
            if self.resumed:
                result['resumed'] = True
            return status, result

        if result.get('error') == 'receipt_lost':
            return status, result | dict(hint='回执已不可核实，未重新投递。先与对方核对，不要换操作号补发。')
        if self.settle_refusal(status, result):
            return status, result
        return status, result | dict(outcome='unknown', hint='仍不能确认结果，请先核对原件或流水，不要另发。')

    def settle_refusal(self, status, result):
        """Did the guild refuse the decision, or just this attempt to reach it?"""
        outcome, recovery = result.get('outcome'), result.get('recovery')
        if not 400 <= status < 500 or status == 408 or outcome == 'unknown' or recovery == 'key_conflict':
            return False
        if recovery in ('retry', 'unavailable'):
            return not self.resumed and outcome == 'rejected'  # Keep the original key.
        # A stale roster is checked after receipt lookup. An authentication refusal
        # can settle only an attempt nobody else has made.
        stale = self.version is not None and recovery == 'refresh' and result.get('error') in ('state_changed', 'space_changed')
        return self.release(exclusive=not stale)
