"""Offline v135 cases. No current grant can be inferred from a historical stay."""
from contextlib import closing
import json
import sqlite3
from unittest.mock import patch

from yonder import audit, genesis, store
from .guild import GuildTest


class LegacyCopy:
    def inspect_converted_copy(self):
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (store.SCHEMA_VERSION,))

    def old_copy(self, *, occupied=False):
        # Split the two v135 parent tables. Preserve every real interior, including the hall.
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            db.executescript('''
                PRAGMA foreign_keys=OFF;
                BEGIN;
                CREATE TABLE interiors(space_id INTEGER PRIMARY KEY REFERENCES spaces(space_id),
                                       object_id INTEGER UNIQUE REFERENCES objects(id), authority_id INTEGER NOT NULL);
                INSERT INTO interiors SELECT space_id,object_id,authority_id FROM spaces;
                ALTER TABLE displays RENAME TO saved;
                CREATE TABLE displays(seq INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
                                      space_id INTEGER NOT NULL REFERENCES interiors(space_id),
                                      reference TEXT NOT NULL, UNIQUE(space_id,reference));
                INSERT INTO displays SELECT * FROM saved;
                DROP TABLE saved;
                CREATE INDEX display_order ON displays(space_id,seq);
                CREATE TABLE old AS SELECT space_id,room_id,title,NULL maintainer_id,version FROM spaces;
                DROP TABLE spaces;
                ALTER TABLE old RENAME TO spaces;
                CREATE UNIQUE INDEX address ON spaces(space_id);
                CREATE TABLE space_offers(offer_id,space_id,member_id,kind,offered_at);
                DROP TRIGGER immutable_polls_UPDATE;
                DROP TRIGGER immutable_poll_votes_UPDATE;
                ALTER TABLE polls ADD proposer_id INTEGER;
                ALTER TABLE polls ADD opened_at INTEGER;
                ALTER TABLE polls ADD rule INTEGER;
                ALTER TABLE polls ADD quorum INTEGER;
                ALTER TABLE poll_votes ADD choice INTEGER;
                UPDATE polls SET (proposer_id,opened_at,rule,quorum)=(SELECT actor,created_at,
                    result->>'rule'='majority',result->>'quorum' FROM events WHERE id=poll_id);
                UPDATE poll_votes SET choice=(SELECT result->>'choice'='no' FROM events WHERE id=event_id);
                CREATE TRIGGER immutable_polls_UPDATE BEFORE UPDATE ON polls BEGIN SELECT RAISE(ABORT,'immutable record'); END;
                CREATE TRIGGER immutable_poll_votes_UPDATE BEFORE UPDATE ON poll_votes BEGIN SELECT RAISE(ABORT,'immutable record'); END;
                PRAGMA user_version=135;
            ''')
            (actor, signer, now), (peer, other, _) = db.execute(
                'SELECT actor,credential_id,created_at FROM events WHERE action=? ORDER BY rowid', (store.ACTION['join'],))
            ref = store.uid(db)

            def record(event, action, request, by=actor, **result):
                receipt = json.dumps(dict(at=now, event_id=event, space_id=ref, **result))
                db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                           (event, by, signer if by == actor else other, store.ACTION[action], 'old', store.request_digest(request), ref, now, receipt))

            record(ref, 'create-space', dict(title='昨日'), version=1)
            offer = store.uid(db)
            record(offer, 'offer-space', dict(space_id=ref, version=1, member_id=peer, kind='invite'),
                   offer_id=offer, member_id=peer, kind='invite')
            if occupied:
                db.execute("INSERT INTO spaces VALUES (?,NULL,'昨日',?,1)", (ref, actor))
                db.execute('INSERT INTO space_members VALUES (?,?,?,?,1)', (ref, actor, ref, now))
                db.execute('INSERT INTO space_offers VALUES (?,?,?,0,?)', (offer, ref, peer, now))
            else:
                db.execute("INSERT INTO spaces VALUES (?,NULL,'昨日',NULL,4)", (ref,))
                acceptance = dict(offer_id=offer, response='accept')
                record(store.uid(db), 'decide-space', acceptance, by=peer, kind='invite', **acceptance)
                record(store.uid(db), 'leave-space', dict(space_id=ref, version=2), by=peer, closed=False)
                record(store.uid(db), 'leave-space', dict(space_id=ref, version=3), closed=True)
            db.commit()
            return ref


class Conversion(LegacyCopy, GuildTest):
    def snapshot(self):
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            return {t: db.execute(f'SELECT * FROM {t} ORDER BY 1,2').fetchall() for t in
                    ('events', 'originals', 'identities', 'credentials', 'objects', 'transfers', 'passages', 'promises')}

    def test_137_preserves_an_old_root_and_all_its_audiences(self):
        from yonder.common import DAY_MS, epoch_ms
        from yonder import originals
        self.call(self.c, 'join', self.invitation())
        peer = self.read(self.b, 'me')['member_id']
        mid = self.call(self.a, 'send', dict(member_id=peer, body='旧信'))['message_id']
        edition = mid
        for key in ('first', 'second'):
            edition = self.call(self.a, 'publish-article', dict(original_id=edition, share_with_guild=True), key)['article_id']
        # Synthesize the pre-policy views and indexes on the disposable copy.
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            db.executescript('''DROP VIEW letters;
                CREATE VIEW letters AS SELECT * FROM messages;
                DROP TRIGGER new_use;
                CREATE TRIGGER new_use BEFORE INSERT ON original_uses WHEN NEW.root_id>=NEW.event_id
                BEGIN SELECT RAISE(ABORT,'invalid original use'); END;
                DROP TABLE original_lives;
                DROP INDEX eternal_originals;
                DROP INDEX accusation_stance;
                DROP INDEX accusation_round;
                PRAGMA user_version=137;''')
        before = self.snapshot()
        with patch.object(audit, 'verify', side_effect=InterruptedError), self.assertRaises(InterruptedError):
            genesis.convert_offline(self.path)
        self.assertEqual(before, self.snapshot())
        genesis.convert_offline(self.path)
        self.assertEqual(before, self.snapshot())
        self.now = epoch_ms(self.now) + 60 * DAY_MS
        self.assertFalse(originals.reclaim(self.path, clock=lambda: self.now))
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], '旧信')
        self.reject('not_found', self.c, 'message', dict(message_id=mid), '')
        self.assertEqual(self.read(self.c, 'article', article_id=edition)['body'], '旧信')
        self.assertIsNone(self.read(self.c, 'original-life', use_id=edition)['expires_at'])
        self.assertEqual(len(self.read(self.a, 'uses', event_id=mid)['items']), 3)

    def test_active_rights_stop_the_conversion(self):
        ref = self.old_copy(occupied=True)
        before = self.snapshot()
        with self.assertRaisesRegex(ValueError, 'unresolved space rights'):
            genesis.convert_offline(self.path)
        with closing(sqlite3.connect(self.path / store.DB_NAME)) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone(), (135,))
            self.assertTrue(db.execute('SELECT 1 FROM spaces s JOIN space_members m USING(space_id) JOIN space_offers o USING(space_id) '
                                       'WHERE space_id=? AND s.maintainer_id=m.member_id', (ref,)).fetchone())
        self.assertEqual(before, self.snapshot())

    def test_retry_preserves_originals_rights_and_empty_history(self):
        place = self.call(self.a, 'open-interior', dict(object_id=self.seed, seal_id=self.seed))
        scope = dict(space_id=place['space_id'])
        visit = self.call(self.a, 'enter-space', scope)
        note = self.call(self.a, 'send', dict(scope, version=visit['version'], body='潮落时再来。'))
        self.call(self.a, 'place-reference', dict(scope, reference='\0{' + place['mark'] + '}'))
        self.call(self.a, 'make-promise', dict(scope, statement='留在这里。'))
        self.call(self.a, 'transfer-grant', dict(scope, member_id=self.read(self.b, 'me')['member_id']))
        ref = self.old_copy()
        before = self.snapshot()
        with patch.object(audit, 'verify', side_effect=RuntimeError('interrupted')), self.assertRaisesRegex(RuntimeError, 'interrupted'):
            genesis.convert_offline(self.path)
        self.assertEqual(before, self.snapshot())
        genesis.convert_offline(self.path)
        self.assertEqual(before, self.snapshot())
        self.inspect_converted_copy()
        with store.connect(self.path, readonly=True) as db:
            parents = {r['table'] for r in db.execute('PRAGMA foreign_key_list(displays)')}
            self.assertEqual(parents, {'events', 'spaces'})
            row = db.execute('SELECT title,version,authority_id,object_id FROM spaces WHERE space_id=?', (ref,)).fetchone()
            self.assertEqual(tuple(row), ('昨日', 4, None, None))
        peer = self.read(self.b, 'me')['member_id']
        history = self.read(self.b, 'movements', member_id=peer)['items']
        self.assertEqual([item['action'] for item in history if item.get('space_id') == f'{ref:016x}'],
                         ['leave-space', 'decide-space'])
        self.reject('forbidden', self.a, 'enter-space', dict(space_id=f'{ref:016x}'), 'closed')
        self.reject('forbidden', self.b, 'enter-space', scope)
        self.call(self.b, 'grant-entry', dict(scope, member_id=self.read(self.b, 'me')['member_id']))
        self.call(self.b, 'enter-space', scope)
        self.reject('not_found', self.b, 'message', dict(message_id=note['message_id']), '')
        self.assertEqual(self.read(self.a, 'message', message_id=note['message_id'])['body'], '潮落时再来。')
        self.assert_ledger(1000)
