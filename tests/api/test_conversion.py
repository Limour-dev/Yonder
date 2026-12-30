"""Exercise the offline converter only against a stopped, synthetic ledger."""
from contextlib import closing
import sqlite3
from unittest.mock import patch

from tools import convert_originals
from yonder import audit, store
from .guild import GuildTest


class Conversion(GuildTest):
    def test_preserve_private_original_escrow_and_separated_key(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        letter = self.call(self.b, 'send', dict(member_id=alice, body='按期归还'))['message_id']
        work = self.call(self.b, 'make-promise', dict(original_id=letter))['promise_id']
        seal = dict(seal_id=self.seed)
        self.call(self.a, 'back-promise', dict(work_id=work, recipient_id=bob, reviewer_ids=[alice],
                  duration_seconds=60, amount_g=9, statement='review', **seal))
        obj = dict(object_id=self.seed)
        key = self.call(self.a, 'fix-object', dict(place=True, **obj, **seal))['key_id']
        self.call(self.a, 'give-object', dict(object_id=key, member_id=bob))
        before = self.read(self.a, 'fund', **seal)
        self.assertEqual(before['items'][0]['escrow_g'], 9)
        with store.connect(self.path) as db:
            events = list(db.execute('SELECT rowid,* FROM events ORDER BY rowid'))
            db.execute('DROP TRIGGER end_key_offers')
            db.execute('DROP TABLE key_offers')
            db.execute('DROP INDEX key_outcome')
            db.execute('PRAGMA user_version=131')
            dump = list(db.iterdump())
        with patch.object(audit, 'verify', side_effect=audit.AuditError('interrupted')):
            with self.assertRaises(audit.AuditError):
                convert_originals.convert(self.path)
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 131)
            self.assertEqual(list(db.iterdump()), dump)
        convert_originals.convert(self.path)
        with store.connect(self.path, readonly=True) as db:
            self.assertEqual(events, list(db.execute('SELECT rowid,* FROM events ORDER BY rowid')))
        self.assertEqual(self.read(self.a, 'fund', **seal), before)
        self.assertEqual(self.read(self.a, 'promise', promise_id=work)['statement'], '按期归还')
        self.assertFalse(self.read(self.a, 'key-offers')['items'])
        self.reject('forbidden', self.a, 'unfix-object', obj)
        self.call(self.b, 'offer-key', dict(key_id=key, peer_id=alice, recipient_id=alice, **obj))
        self.assert_ledger(1000)
