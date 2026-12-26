"""One body, explicit objects, across reads, storage and signed editions."""
import sqlite3
from unittest.mock import patch

from .guild import GuildTest
from yonder import add_references, originals, references, store


FOREIGN = '\0{D:0000000000000001:0000000000000002:0000000000000003}'


class References(GuildTest):
    def test_text_and_objects_are_distinct(self):
        body = '见' + FOREIGN + '\ufffc' + FOREIGN[1:] + FOREIGN
        sent = self.call(self.a, 'send', dict(public=True, body=body))
        mid = sent['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], body)
        self.reject('idempotency_conflict', self.a, 'send', dict(public=True, body=body.replace(FOREIGN, '\ufffc')))
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT offset,kind,node_id,guild_id,object_id FROM mentions ORDER BY offset'))),
                             [(3, 'D', 1, 2, 3), (63, 'D', 1, 2, 3)])
            self.assertEqual(db.execute('SELECT count(*) FROM object_addresses').fetchone()[0], 1)
            raw = db.execute('SELECT content FROM originals WHERE event_id=?', (int(mid, 16),)).fetchone()[0]
            self.assertEqual(raw.decode(), body.replace(FOREIGN, '\ufffc'))
        self.call(self.a, 'withdraw-message', dict(message_id=mid))
        with store.connect(self.path) as db:
            self.assertFalse(db.execute('SELECT 1 FROM object_addresses').fetchone())
        for invalid in (FOREIGN[:-1], FOREIGN.replace('D:', 'M:'), FOREIGN.replace('3}', '0}'), '\0'):
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=invalid), 'bad')

    def test_search_compares_world_addresses_in_windows(self):
        other = FOREIGN.replace('2:', '4:')
        body = '前' + other * 400 + '\ufffc' + FOREIGN + other
        mid = self.call(self.a, 'send', dict(public=True, body=body))['message_id']
        with store.connect(self.path, readonly=True) as db:
            queries = []
            db.set_trace_callback(queries.append)
            self.assertEqual(originals.find(db, int(mid, 16), FOREIGN), 402)
            self.assertLessEqual(sum('FROM mentions' in sql for sql in queries), 1)
            self.assertEqual(originals.find(db, int(mid, 16), '\ufffc'), 401)
            self.assertEqual(originals.find(db, int(mid, 16), other + '\ufffc' + FOREIGN), 400)
            self.assertEqual(originals.find(db, int(mid, 16), other + FOREIGN), -1)
            self.assertEqual(originals.find(db, int(mid, 16), FOREIGN[1:]), -1)

    def test_edition_and_signed_statement(self):
        c = self.call(self.a, 'create-clause', dict(title='Read', template=FOREIGN + '{work}'))
        edition = dict(clause_id=c['clause_id'], revision_id=c['event_id'])
        fields = [dict(name='work', value='见' + FOREIGN)]
        statement = self.read(self.a, 'fill-clause', **edition, fields=fields)['statement']
        self.assertEqual(statement, FOREIGN + '见' + FOREIGN)
        data = dict(clause=edition, fields=fields, statement=statement)
        self.reject('invalid_fields', self.a, 'make-promise', data | dict(statement=statement.replace(FOREIGN, '\ufffc')))
        receipt = self.call(self.a, 'make-promise', data)
        self.assertEqual(self.read(self.b, 'promise', promise_id=receipt['promise_id'])['statement'], statement)
        with store.connect(self.path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute('DELETE FROM original_references WHERE event_id=?', (int(receipt['promise_id'], 16),))

    def test_upgrade_is_atomic_and_never_infers_mentions(self):
        text = '⟬D1⟭ \ufffc ' + FOREIGN[1:]
        mid = self.call(self.a, 'send', dict(public=True, body=text))['message_id']
        before = self.read(self.a, 'wallet')
        with store.connect(self.path) as db:
            db.executescript('DROP VIEW mentions; DROP TRIGGER remove_mentions; DROP TABLE original_references; '
                             'DROP TABLE object_addresses; PRAGMA user_version=118;')
        with patch.object(references, 'schema', return_value=references.schema('main') + '\nBAD SQL;'):
            with self.assertRaises(sqlite3.Error):
                add_references.upgrade(self.path)
        add_references.upgrade(self.path)
        self.assertEqual(self.read(self.a, 'wallet'), before)
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], text)
        with self.assertRaises(ValueError):
            add_references.upgrade(self.path)
