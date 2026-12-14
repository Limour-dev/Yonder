"""Online backup at expiry commit boundaries and on failed snapshot publication."""

from contextlib import contextmanager, redirect_stderr
from functools import partial
from io import StringIO
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from tests import backup
from tests.contracts import ContractCase
from tests.guild import POST
from yonder import server, service, store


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


class BackupPublication(ContractCase):
    def setUp(self):
        super().setUp()
        self.previous = self.path.parent / 'previous'
        self.target = self.path.parent / 'snapshot'
        self.first = self.call(self.a, 'post', POST, 'first')
        store.backup(self.path, self.previous)
        self.second = self.call(self.a, 'post', POST, 'second')

    def check_retry(self, *leftovers):
        self.assertCountEqual(self.path.parent.iterdir(), [self.path, self.previous, *leftovers])
        self.assert_funded_posts(self.first, self.second)
        self.assert_ledger(2000)
        with self.assertRaises(FileExistsError):
            store.backup(self.path, self.previous)
        store.backup(self.path, self.target)
        with (store.connect(self.path, readonly=True) as live,
              store.connect(self.previous, readonly=True) as old,
              store.connect(self.target, readonly=True) as snapshot):
            backup.check_prefix(live, old, 1)
            backup.check_prefix(live, snapshot, 0)
        with patch.object(self, 'path', self.target):
            self.assertEqual(self.call(self.a, 'post', POST, 'second'), self.second)
            self.assert_funded_posts(self.first, self.second)
            self.call(self.a, 'cancel', dict(task_id=self.second['task_id'], version=1))
            self.assertEqual(self.call(self.a, 'wallet')['available_g'], 500)
            self.assert_ledger(2000)
        self.assert_funded_posts(self.first, self.second)
        with patch.object(self, 'path', self.previous):
            self.assert_funded_posts(self.first)

    def test_interrupt_during_copy_is_not_cli_success(self):
        def interrupt(status, remaining, total):
            self.assertTrue(0 < remaining < total)
            self.assertFalse(self.target.exists())
            raise KeyboardInterrupt

        class InterruptedCopy(sqlite3.Connection):
            def backup(db, snapshot):
                super().backup(snapshot, pages=1, progress=interrupt)

        argv = ['yonder.server', 'backup', str(self.path), str(self.target)]
        with (patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=InterruptedCopy)),
              patch.object(sys, 'argv', argv), redirect_stderr(StringIO()), self.assertRaises(SystemExit) as failure):
            server.main()
        self.assertEqual(failure.exception.code, 130)
        self.check_retry()

    def test_sqlite_full_during_copy(self):
        class LimitedCopy(sqlite3.Connection):
            def backup(db, snapshot):
                snapshot.execute('PRAGMA max_page_count=1')
                super().backup(snapshot)

        with (patch.object(sqlite3, 'connect', partial(sqlite3.connect, factory=LimitedCopy)),
              self.assertRaises(sqlite3.OperationalError) as failure):
            store.backup(self.path, self.target)
        self.assertEqual(failure.exception.sqlite_errorcode, sqlite3.SQLITE_FULL)
        self.check_retry()

    def test_invalid_copy_fails_real_foreign_key_check(self):
        check = store.check_database

        def invalidate(snapshot):
            self.assertFalse(self.target.exists())
            self.assertEqual(snapshot.execute('SELECT count(*) FROM tasks').fetchone()[0], 2)
            snapshot.execute('PRAGMA foreign_keys=OFF')
            snapshot.execute("INSERT INTO invites VALUES ('bad','bad','missing','bad')")
            snapshot.commit()
            check(snapshot)

        with patch.object(store, 'check_database', invalidate), self.assertRaisesRegex(ValueError, 'database check'):
            store.backup(self.path, self.target)
        self.check_retry()

    def test_exit_before_validation_leaves_no_loadable_snapshot(self):
        child = subprocess.run(
            [sys.executable, '-S', '-c',
             'import os, sys; from pathlib import Path; from yonder import store; '
             'store.check_database = lambda snapshot: os._exit(70); '
             'store.backup(Path(sys.argv[1]), Path(sys.argv[2]))', self.path, self.target],
            capture_output=True, timeout=10)
        self.assertEqual(child.returncode, 70, child.stderr)
        staging, = self.path.parent.glob('.yonder-backup-*')
        with self.assertRaises(sqlite3.OperationalError):
            server.inspect_guild(staging)
        self.check_retry(staging)
        self.assertTrue(staging.is_dir())

    def test_existing_empty_directory_wins_race(self):
        check = store.check_database

        def reserve(snapshot):
            check(snapshot)
            self.target.mkdir()

        with patch.object(store, 'check_database', reserve), self.assertRaises(FileExistsError):
            store.backup(self.path, self.target)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_publish_failure_releases_empty_directory(self):
        with (patch.object(Path, 'rename', side_effect=OSError('rename failed')),
              self.assertRaisesRegex(OSError, 'rename failed')):
            store.backup(self.path, self.target)
        self.check_retry()
