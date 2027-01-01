"""A disk code means the same thing at the write boundary and during replay."""
import sqlite3

from yonder import codes, domains, store
from .guild import GuildTest


class Codes(GuildTest):
    def test_writer_and_schema_agree_on_actions_and_authority(self):
        system = {'create-subject', 'open-stream', 'open-entry', 'expire-promise'}
        resident = {name for name, op in domains.OPERATIONS.items() if op.access.name == 'WRITE'}
        self.assertEqual(set(codes.ACTION), resident | system | {'found-interior'})
        with store.connect(self.path) as db:
            db.execute('BEGIN')
            (a, signer), (_, other) = db.execute('SELECT member_id,id FROM credentials LIMIT 2')
            for code in range(-1, max(codes.ACTIONS) + 2):
                for actor, key in ((None, None), (a, signer), (a, other)):
                    db.execute('SAVEPOINT probe')
                    try:
                        db.execute('''INSERT INTO events VALUES (NULL,10000,?,?,?,?,?,10000,1,'{}')''',
                                   (actor, key, code, 10000 if key else None, 0 if key else None))
                    except sqlite3.IntegrityError:
                        accepted = False
                    else:
                        accepted = True
                    db.execute('ROLLBACK TO probe')
                    db.execute('RELEASE probe')
                    allowed = codes.ACTIONS.get(code) in ((resident - {'together'}) | {'found-interior'} if actor else system) and key != other
                    self.assertEqual(accepted, allowed, (code, actor, key))

    def test_no_boundary_or_custody_bypass(self):
        with store.connect(self.path) as db:
            db.execute('BEGIN')
            actor, obj = int(self.alice, 16), int(self.seed, 16)
            for source, src, destination, dst, reason in [
                    ('TIME', None, 'O', obj, 7), ('O', obj, 'U', actor, 26),
                    ('O', obj, 'USED', None, 20), ('U', actor, 'TIME', None, 20),
                    ('USED', None, 'U', actor, 7), ('V', obj, 'U', actor, 18)]:
                with self.assertRaises(sqlite3.IntegrityError):
                    db.execute('INSERT INTO transfers VALUES (NULL,10000,?,?,10000,?,?,?,?,1)',
                               (actor, reason, source, src, destination, dst))
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('INSERT INTO custody(id,holder,changed_event) VALUES (10000,?1,?1)', (actor,))
