"""Force the online copy to either side of one expiry commit, without timing assumptions."""

from contextlib import contextmanager
from pathlib import Path
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import backup
from yonder import service, store


class OnlineBackup(unittest.TestCase):
    def check_snapshot(self, committed):
        ready, copied = Event(), Event()
        original_copy, expire = store.backup, service.expire_due
        scans = 0

        def copy(directory, target):
            self.assertTrue(ready.wait(10), 'second scan did not reach commit')
            try:
                original_copy(directory, target)
            finally:
                copied.set()

        @contextmanager
        def pause(connection):
            with connection as db:
                def commit():
                    self.assertTrue(db.in_transaction)
                    self.assertEqual(db.execute("SELECT count(*) FROM events WHERE action='timeout'").fetchone()[0], 40)
                    if committed:
                        db.commit()
                    ready.set()
                    self.assertTrue(copied.wait(10), 'backup did not complete')
                    if not committed:
                        db.commit()

                yield SimpleNamespace(execute=db.execute, commit=commit)

        def scan(directory, *, clock, connection=None):
            nonlocal scans
            scans += 1
            return expire(directory, clock=clock, connection=pause(connection) if scans == 2 else connection)

        with (tempfile.TemporaryDirectory() as tmp, patch.object(store, 'backup', copy),
              patch.object(service, 'expire_due', scan)):
            report = backup.drill(Path(tmp), posts=4, history=1)
        self.assertEqual(report['live_posts'], 6)
        self.assertEqual(report['write_connection']['requests'], 15)
        self.assertTrue(report['backup']['scan_acquired_during_backup'])
        self.assertGreaterEqual(report['backup']['write_wait_ms']['count'], 2)
        self.assertEqual(report['recovery'], dict(saved_posts=3, omitted_posts=3,
                                                  due_count=5 if committed else 25,
                                                  restored_batches=[5, 0, 0] if committed else [20, 5, 0]))

    def test_copy_with_uncommitted_expiries(self):
        self.check_snapshot(False)

    def test_copy_with_committed_expiries(self):
        self.check_snapshot(True)
