"""Sealed statements are not new accusations, nor a grant of office."""
import sqlite3

from yonder import audit, codes, originals, store
from yonder.common import encode, epoch_ms, hex_id
from yonder.service import invoke
from yonder.transaction import Transaction
from .guild import GuildTest


class History(GuildTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        self.bob = int(self.read(self.b, 'me')['member_id'], 16)

    def test_no_first_arrival_or_seal_holder_has_a_judicial_route(self):
        self.call(self.a, 'give-object', dict(member_id=hex_id(self.bob), object_id=self.seed))
        for actor in self.a, self.b, self.c:
            self.assertNotIn('duties', self.read(actor, 'me'))
            for action in ('report', 'reports', 'restrictions', 'set-duty', 'restrict', 'dismiss-report',
                           'appeal-restriction', 'lift-restriction'):
                self.reject('unknown_action', actor, action, {})

    def old_event(self, actor, code, request, result, ref=None):
        at = epoch_ms(self.now)
        with store.connect(self.path) as db:
            tx = Transaction(db, None)
            member, credential = tx.execute('SELECT member_id,id FROM credentials WHERE key_hash=?',
                                            (bytes.fromhex(actor),)).fetchone()
            event = store.uid(tx)
            if 'body' in request:
                size = originals.save(tx, event, request['body'])
            if code == 68:
                tx.execute('INSERT INTO reports VALUES (NULL,?,?,?,?)', (event, member, self.bob, size))
                result.update(report_id=event, member_id=self.bob)
            if code == 33:
                expiry = at + 60_000
                tx.execute('INSERT INTO rulings VALUES (?,?,0,?,?)', (ref, event, size, expiry))
                result.update(report_id=ref, ruling_id=event, member_id=self.bob, scope='social', expires_at=expiry)
            receipt = encode(dict(result, event_id=event, at=at)).decode()
            tx.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)', (event, member, credential, code,
                       str(event), store.request_digest(request), ref or event, at, receipt))
            tx.commit()
            return event

    def test_no_reinterpretation_or_public_reuse_of_private_evidence(self):
        self.assertEqual([codes.ACTIONS[i] for i in (21, 24, 25, 33, 45, 68)],
                         ['set-duty', 'lift-restriction', 'appeal-restriction', 'restrict', 'dismiss-report', 'report'])
        before = self.read(self.c, 'history')
        report = self.old_event(self.c, 68, dict(member_id=self.bob, body='私' * 24000), {})
        self.assertEqual(before, self.read(self.c, 'history'))
        self.call(self.b, 'send', dict(public=True, body='free'))
        self.assert_ledger(1000)
        with store.connect(self.path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute('DELETE FROM originals WHERE event_id=?', (report,))
        self.old_event(self.a, 21, dict(duty='moderate'), {}, 4)
        address = dict(entry_id=hex_id(report))
        sealed = self.read(self.c, 'receipt', **address)
        self.assertEqual(sealed['view'], 'sealed')
        source = sealed['body']['source']
        for actor in self.a, self.b, self.c:
            if actor != self.c:
                self.reject('not_found', actor, 'receipt', address, '')
                with self.assertRaisesRegex(store.Problem, 'not_found'):
                    invoke(self.path, actor, 'receipt', address, source=source, clock=lambda: self.now)
            self.reject('not_found', actor, 'receipt', dict(event_id=hex_id(report)), '')
            self.reject('not_found', actor, 'uses', dict(event_id=hex_id(report)), '')
            self.reject('not_found', actor, 'send', dict(public=True, original_id=hex_id(report)), 'reuse')
        with self.assertRaisesRegex(audit.AuditError, 'unsupported appointment'):
            self.assert_ledger(1000)

    def test_an_old_term_neither_disappears_nor_becomes_a_new_accusation(self):
        report = self.old_event(self.c, 68, dict(member_id=self.bob, body='private'), {})
        ruling = self.old_event(self.a, 33, dict(report_id=report, body='reason', scope='social', duration_seconds=60),
                                {}, report)
        appeal = self.old_event(self.b, 25, dict(ruling_id=ruling, body='reply'), dict(ruling_id=ruling, body_bytes=5), ruling)
        subject = self.read(self.b, 'receipt', entry_id=hex_id(ruling))
        self.assertEqual((subject['body'], subject['reply']), ('reason', 'reply'))
        author = self.read(self.c, 'receipt', entry_id=hex_id(report))
        self.assertEqual(author['body'], 'private')
        self.assertNotIn('reply', author)
        self.reject('not_found', self.b, 'receipt', dict(entry_id=hex_id(report)), '')
        for ref in ruling, appeal:
            self.reject('not_found', self.c, 'receipt', dict(entry_id=hex_id(ref)), '')
        message = dict(member_id=self.read(self.a, 'me')['member_id'], body='private letter')
        self.reject('restricted', self.b, 'send', message)
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.call(self.b, 'send', message)
        with self.assertRaisesRegex(audit.AuditError, 'unproven ruling authority'):
            self.assert_ledger(1000)
