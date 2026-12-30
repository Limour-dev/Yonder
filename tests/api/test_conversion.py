"""Exercise the offline converter only against a stopped, synthetic ledger."""
from contextlib import closing
import sqlite3
from unittest.mock import patch

from tools import convert_originals
from yonder import audit, store
from .guild import GuildTest


def old_profiles(db):
    db.execute('DROP VIEW profiles')
    db.execute('''CREATE TABLE profiles (
        seq INTEGER PRIMARY KEY AUTOINCREMENT, member_id INTEGER NOT NULL UNIQUE REFERENCES identities(id),
        bio_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
        body_bytes INTEGER NOT NULL CHECK (body_bytes>=0), skills TEXT NOT NULL,
        share_record INTEGER NOT NULL CHECK (share_record IN (0,1)), response TEXT) STRICT''')
    db.execute('INSERT INTO profiles SELECT seq,member_id,bio_id,body_bytes,skills,share_record,response FROM descriptions')
    db.execute('DROP TABLE descriptions')


class Conversion(GuildTest):
    def test_last_profile_withdrawn_before_upgrade(self):
        with store.connect(self.path) as db:
            old_profiles(db)
            db.execute('PRAGMA user_version=133')
            db.execute("UPDATE sqlite_sequence SET seq=14 WHERE name='profiles'")
        convert_originals.convert(self.path)
        self.call(self.a, 'send', dict(describe='self', body='渡口'))
        entry, = self.read(self.b, 'people')['items']
        self.assertEqual(entry['seq'], 15)

    def test_preserve_private_original_escrow_and_separated_key(self):
        alice = self.read(self.a, 'me')['member_id']
        self.call(self.a, 'send', dict(describe='self', body='渡船', skills=['船工']))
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
        profile = self.read(self.b, 'profile', member_id=alice)
        with store.connect(self.path) as db:
            events = list(db.execute('SELECT rowid,* FROM events ORDER BY rowid'))
            old_profiles(db)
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
        self.assertEqual(self.read(self.b, 'profile', member_id=alice), profile)
        self.assertEqual(self.read(self.a, 'promise', promise_id=work)['statement'], '按期归还')
        self.assertFalse(self.read(self.a, 'key-offers')['items'])
        self.reject('forbidden', self.a, 'unfix-object', obj)
        self.call(self.b, 'offer-key', dict(key_id=key, peer_id=alice, recipient_id=alice, **obj))
        self.assert_ledger(1000)
