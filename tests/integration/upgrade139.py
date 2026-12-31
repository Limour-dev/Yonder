"""Offline drill: python3 -m tests.integration.upgrade139 (needs local v139 Git object)."""
from contextlib import closing
import io
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tarfile
import tempfile
import unittest

from tools import upgrade139
from yonder import codes, inspection, ownership, store
from tests.api.guild import GuildTest

BASE = '7171f4c44e7187cf57d9c8594ffc0026f9adaf7f'
SEED = '''
import json, sys
from pathlib import Path
from tests.api.guild import GuildTest
from yonder import codes

g = GuildTest()
g.funded = True
g.setUp()
a, b = g.a, g.b
alice = g.read(a, 'me')['member_id']
bob = g.read(b, 'me')['member_id']
private = g.call(a, 'create-space')['space_id']
draft = g.call(a, 'write-draft', dict(space_id=private, share_with_future=True, body='一份原文'))['draft_id']
issue = g.call(a, 'post-issue', dict(title='约定', original_id=draft))['issue_id']
letter = g.call(a, 'send', dict(member_id=bob, body='亲启'))['message_id']
g.call(b, 'make-eternal', dict(use_id=letter, cost_g=1))
work = g.call(b, 'make-promise', dict(statement='draft'))['promise_id']
terms = dict(work_id=work, duration_seconds=60, statement='review', amount_g=5,
             reviewer_ids=[alice], recipient_id=bob)
receipt = g.call(a, 'back-promise', terms)
g.assert_ledger(3000)
g.path.rename(Path(sys.argv[1]))
print(json.dumps([a,b,draft,issue,letter,terms,receipt,codes.ACTIONS,codes.ACCOUNT,codes.TRANSFER]))
'''


def snapshot(path):
    with closing(sqlite3.connect(path / store.DB_NAME)) as db:
        facts = {}
        for kind, name, ddl in upgrade139.catalog(db):
            if kind != 'table' or name in upgrade139.RETIRED:
                continue
            fields = [r[1] for r in db.execute(f'PRAGMA table_info({name})')]
            obsolete = {'issues': 'revision_id', 'spaces': 'room_id', 'original_references': 'note_number'}
            if obsolete.get(name) in fields:
                fields.remove(obsolete[name])
            if 'WITHOUT ROWID' not in ddl:
                fields.insert(0, 'rowid')
            facts[name] = list(db.execute(f'SELECT {",".join(fields)} FROM {name} ORDER BY 1,2'))
        facts['sequence'] = list(db.execute('SELECT * FROM sqlite_sequence ORDER BY name'))
        return facts


class Conversion(unittest.TestCase):
    def test_rehearsal(self):
        with tempfile.TemporaryDirectory() as root:
            old = subprocess.check_output(['git', 'archive', BASE, 'yonder', 'tests/api', 'tests/__init__.py'])
            with tarfile.open(fileobj=io.BytesIO(old)) as archive:
                archive.extractall(root, filter='data')
            g = GuildTest()
            g.path = Path(root) / 'guild'
            seed = subprocess.check_output([sys.executable, '-c', SEED, str(g.path)], cwd=root)
            a, b, draft, issue, letter, terms, receipt, actions, accounts, transfers = json.loads(seed)
            self.assertEqual(codes.ACTIONS, {n: actions[n] for n in codes.ACTIONS})
            self.assertEqual(codes.ACCOUNT, {n: accounts[n] for n in codes.ACCOUNT})
            self.assertEqual(codes.TRANSFER, {int(n): v for n, v in transfers.items()})
            before = snapshot(g.path)
            state = ownership.read_state(g.path)
            with closing(sqlite3.connect(g.path / store.DB_NAME, isolation_level=None)) as db:
                for fault in ("UPDATE spaces SET authority_id=NULL WHERE space_id<>5",
                              "INSERT INTO accounts VALUES (2000,7,NULL)",
                              "UPDATE issues SET revision_id=(SELECT min(id) FROM events)",
                              "INSERT INTO events(id,action,object_id,created_at,result) VALUES (2000,1,2,1,'{}')",
                              'DROP TRIGGER retain_birth; DELETE FROM original_lives',
                              'DROP TRIGGER immutable_transfers_UPDATE; UPDATE transfers SET amount_g=1'):
                    db.executescript('BEGIN;' + fault)
                    db.row_factory = sqlite3.Row
                    with self.assertRaises(ValueError):
                        upgrade139.preflight(db)
                    db.rollback()
            # Lose the process after all table swaps, before the commit marker.
            pid = os.fork()
            if not pid:
                rebuild = upgrade139.rebuild

                def interrupt(*args):
                    rebuild(*args)
                    os._exit(42)

                upgrade139.rebuild = interrupt
                try:
                    upgrade139.upgrade(g.path)
                finally:
                    os._exit(1)
            self.assertEqual(os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1]), 42)
            self.assertEqual(snapshot(g.path), before)
            upgrade139.upgrade(g.path)
            self.assertEqual(snapshot(g.path), before)
            self.assertEqual(ownership.read_state(g.path), state)
            with self.assertRaisesRegex(ValueError, 'v139'):
                upgrade139.upgrade(g.path)
            report = inspection.inspect_guild(g.path)
            ownership.require_active(g.path, report)
            self.assertEqual((report['schema_version'], report['issued_g']), (140, 3000))
            self.assertEqual(g.call(a, 'back-promise', terms), receipt)
            self.assertEqual(g.read(b, 'message', message_id=letter)['body'], '亲启')
            self.assertEqual(g.read(b, 'issue', issue_id=issue)['body'], '一份原文')
            with self.assertRaises(store.Problem):
                g.read(b, 'draft', draft_id=draft)
            delivery = g.call(b, 'fulfil-promise', dict(promise_id=terms['work_id'], body='map'))
            g.call(a, 'confirm-delivery', dict(delivery_id=delivery['event_id'], promise_ids=[receipt['promise_id']]))
            g.assert_ledger(3000)


if __name__ == '__main__':
    unittest.main()
