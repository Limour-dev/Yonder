"""One authenticated snapshot or one atomic event, independent of business actions."""

from dataclasses import dataclass
import json
import sqlite3

from . import originals
from .codes import ACTION
from .common import encode, epoch_ms
from .outages import project
from .parameters import page_size
from .store import INCOME_POLICY, Problem, request_digest, uid
from .transaction import Transaction


@dataclass(frozen=True)
class Call:
    db: sqlite3.Connection | Transaction
    actor: int
    credential: int
    registered: bool  # Created in this transaction, not a previously active credential.
    guild: dict
    now: int
    action: str
    data: dict
    key: str
    funds: dict | None = None
    receipt_id: int | None = None
    step: int = 0

    def prior(self):
        return self.db.execute('''SELECT action,request_hash,result FROM receipts WHERE actor=?1 AND request_key=?2
            UNION ALL SELECT ?3,request_hash,result FROM outbox WHERE actor=?1 AND request_key=?2''',
                               (self.actor, self.key, ACTION['send'])).fetchone()

    @property
    def origin(self):
        return dict(node_id=self.guild['node_id'], guild_id=self.guild['guild_id'], currency='G',
                    policy=f'income-test-v{INCOME_POLICY}')

    def reuse_notice(self):
        if source := self.data.get('original_id'):
            original = originals.root(self.db, source)
            born, = self.db.execute('SELECT born FROM original_lives WHERE root_id=?', (original,)).fetchone()
            return dict(original_expires_at=None if originals.is_eternal(self.db, original) else originals.expires(self.db, original, born))
        return {}

    def complete(self, event, digest, write):
        """Run the write and bind its receipt to the request before projecting live fields."""
        try:
            obj, receipt = write(self, event)
        except sqlite3.IntegrityError as exc:
            if exc.sqlite_errorcode == sqlite3.SQLITE_CONSTRAINT_TRIGGER and str(exc) == 'containment_cycle':
                raise Problem('containment_cycle', 'choose a different destination', 409) from None
            raise
        receipt.pop('roles', None)  # An expiring expression signature, not a permanent replay field.
        receipt.update(self.reuse_notice())
        result = self.origin | receipt | {'event_id': event, 'at': self.now}
        action = ACTION[self.action]
        if self.receipt_id is None:
            self.db.execute('INSERT INTO receipts VALUES (?,?,?,?,?,?,?)',
                            (event, self.actor, action, self.key, digest, self.now, encode(result).decode()))
        if self.action != 'together':
            self.db.execute('''INSERT INTO events(id,actor,credential_id,action,receipt_id,step,object_id,created_at,result)
                               VALUES (?,?,?,?,?,?,?,?,?)''',
                            (event, self.actor, self.credential, action, self.receipt_id or event, self.step,
                             obj, self.now, encode(receipt).decode()))
        originals.record(self, event, digest, receipt)
        if self.action in ('publish-article', 'article-access'):
            from . import mailbox
            mailbox.revised(self.db, receipt['article_id'])
        return result

    def page(self, db, sql, params, *, cursor='seq', limit=None):
        if limit is None:
            limit = page_size(self.data)
        rows = [dict(row) for row in db.execute(sql, (*params, limit + 1))]
        more = rows[limit - 1][cursor] if len(rows) > limit else None
        return {'items': rows[:limit], 'next_before': more}


def invoke(intent, connection, *, access, clock, on_commit, live):
    """Prepare before checkout. Connection owners roll back uncommitted work on exit."""
    op = intent.operation
    data = intent.prepare()
    fingerprint = access.fingerprint(intent.handle)
    with connection as db:
        connection_db = db
        originals.install(db)
        if op.writing:
            db = Transaction(db, on_commit)
        else:
            db.execute('BEGIN')
        now = epoch_ms(clock())
        originals.bind(connection_db, clock, now)
        actor, credential, registered = access.authenticate(db, fingerprint, intent.action, now, data)
        guild = dict(db.execute('SELECT * FROM setting').fetchone())
        call = Call(db, actor, credential, registered, guild, now, intent.action, data, intent.key)
        access.authorize(call)
        if op.writing:
            return _record(call, intent, access)
        if op.check:
            op.check(call)
        projection = intent.read(call, live)
        if isinstance(projection, originals.Source):
            return projection
        result = call.origin | projection
        if not op.transient:
            project(db, result, now)
        return result


def _present(call, op, receipt):
    # Live, access-dependent fields never become part of the stored receipt.
    if 'roles' in call.data and not originals.faded(call.db, receipt['event_id']):
        receipt['roles'] = call.data['roles']
    if op.receipt_view:
        op.receipt_view(call, receipt)
    return project(call.db, receipt, receipt['at'])


def _record(call, intent, access):
    op, upload = intent.operation, intent.upload
    db = call.db
    if upload is not None:
        request_hash = originals.verified_digest(call.data, op.upload, upload)
        call.data[op.upload] = upload.file
    else:
        request_hash = request_digest(call.data)
    prior = call.prior()
    if prior:
        if prior['action'] != ACTION[call.action] or prior['request_hash'] != request_hash:
            raise Problem('idempotency_conflict', 'restore original input or use a new key', 409)
        access.check_replay(call)
        return _present(call, op, json.loads(prior['result']))

    access.check_activity(call)
    if op.check:
        op.check(call)
    event = uid(db)
    if call.registered and not db.execute('SELECT 1 FROM entities WHERE id=?', (call.credential,)).fetchone():
        from .store import birth
        birth(db, call.credential, 'K', event)
    result = op.defer(call, event, request_hash) if op.defer else None
    if result is None:
        result = call.complete(event, request_hash, op.handler)
        result = _present(call, op, result)
    db.commit()
    return result
