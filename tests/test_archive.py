"""Only temporary guilds, test keys and loopback clients. No existing vault or daemon."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.exceptions import InvalidTag

from tests.client import ClientCase
from yonder import archive, audit, genesis, ownership, snapshots, store
from yonder.common import iso_time
from yonder.server import inspect_guild


class Publication(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.guild = self.root / 'guild'
        genesis.initialize(self.guild, 1000)
        self.home = self.root / 'offline'
        self.pin = archive.keygen(self.home)
        self.public = self.home / 'archive.pub'
        self.vault = self.root / 'vault'
        self.vault.mkdir(mode=0o700)
        self.target = self.root / 'restored'
        self.digest = self.save()['sha256']
        self.good = self.vault / self.digest / archive.NAME

    def save(self):
        return archive.save(self.guild, self.vault, self.public, self.pin)

    def test_reject_wrong_key_tampering_and_untrusted_receipt_before_audit(self):
        wrong = self.root / 'wrong'
        archive.keygen(wrong)
        damaged = self.root / 'damaged'
        data = self.good.read_bytes()
        with patch.object(snapshots, 'audit_file') as check:
            with self.assertRaises(InvalidTag):
                archive.restore(self.good, self.target, wrong, self.digest)
            with self.assertRaisesRegex(ValueError, 'receipt mismatch'):
                archive.restore(self.good, self.target, self.home, '0' * 64)
            for blob in (data[:100], data[:-1], data + b'!', data[:-17] + bytes([data[-17] ^ 1]) + data[-16:]):
                damaged.write_bytes(blob)
                with self.assertRaises((ValueError, InvalidTag)):
                    archive.restore(damaged, self.target, self.home, sha256(blob).hexdigest())
            check.assert_not_called()
        self.assertFalse(self.target.exists())
        self.assertFalse(list(self.root.glob('.yonder-restore-*')))
        if os.name == 'posix':
            (self.home / 'archive.key').chmod(0o644)
            with self.assertRaisesRegex(ValueError, 'unsafe'):
                archive.restore(self.good, self.target, self.home, self.digest)

    def test_failed_audit_or_sync_never_reports_success_and_keeps_previous(self):
        with patch.object(audit, 'verify', side_effect=RuntimeError('private marker')):
            with self.assertRaisesRegex(ValueError, '^ledger audit could not complete$'):
                self.save()
            with self.assertRaisesRegex(ValueError, '^ledger audit could not complete$'):
                archive.restore(self.good, self.target, self.home, self.digest)
        with patch.object(os, 'fsync', side_effect=OSError('disk full')):
            with self.assertRaisesRegex(OSError, 'disk full'):
                self.save()
            with self.assertRaisesRegex(OSError, 'disk full'):
                snapshots.backup(self.guild, self.target)
        self.assertFalse(self.target.exists())
        self.assertEqual(list(self.vault.iterdir()), [self.good.parent])
        with patch.object(store, 'sync_directory', side_effect=OSError('directory sync failed')):
            with self.assertRaisesRegex(OSError, 'directory sync failed'):
                self.save()  # a renamed file without a success receipt is not a backup
        self.assertEqual(sha256(self.good.read_bytes()).hexdigest(), self.digest)
        with patch.object(archive, 'CHUNK', 4096):
            fresh = self.save()['sha256']
            self.assertNotEqual(fresh, self.digest)
            archive.restore(self.vault / fresh / archive.NAME, self.target, self.home, fresh)
        with self.assertRaises(FileExistsError):
            archive.restore(self.good, self.target, self.home, self.digest)
        self.assertEqual(list(self.target.iterdir()), [self.target / store.DB_NAME])
        self.assertFalse(list(self.guild.glob('.yonder-backup-*')))

    def test_interrupted_retirement_only_finishes_to_prepared_copy(self):
        archive.restore(self.good, self.target, self.home, self.digest)
        alternate = self.root / 'alternate'
        snapshots.backup(self.guild, alternate)
        sync = store.sync_directory

        def fail_retirement(directory):
            if directory == self.guild:
                raise OSError('retirement not synced')
            sync(directory)

        with patch.object(store, 'sync_directory', fail_retirement):
            with self.assertRaisesRegex(OSError, 'not synced'):
                ownership.handover(self.guild, self.target)
        for directory in self.guild, self.target, alternate:
            with self.assertRaisesRegex(ValueError, 'no active writer'):
                ownership.require_active(directory, inspect_guild(directory))
        with self.assertRaisesRegex(ValueError, 'no matching writer'):
            ownership.handover(self.guild, alternate)
        ownership.handover(self.guild, self.target)
        ownership.handover(self.guild, self.target)  # lost success response
        ownership.require_active(self.target, inspect_guild(self.target))
        ownership.handover(self.target, alternate)
        with self.assertRaisesRegex(ValueError, 'no matching writer'):
            ownership.handover(self.guild, self.target)  # must not reactivate a retired successor
        ownership.require_active(alternate, inspect_guild(alternate))


class ArchiveRecovery(ClientCase):
    command = [sys.executable, '-m', 'yonder.archive']

    def test_running_writer_blocks_restart_and_handover_even_without_timers(self):
        target = self.root / 'restored'
        self.server_command('backup', self.guild, target)
        self.assert_serve_refused(self.guild, b'writer already running')
        with self.assertRaisesRegex(ValueError, 'writer already running'):
            ownership.handover(self.guild, target)
        self.stop()
        clone = self.root / 'clone'
        shutil.copytree(self.guild, clone)
        self.assert_serve_refused(clone, b'no active writer authority')
        with self.assertRaisesRegex(ValueError, 'no matching writer'):
            ownership.handover(clone, target)
        self.server_command('handover', self.guild, target)
        self.assert_serve_refused(self.guild, b'no active writer authority')
        self.start(target)
        self.assertEqual(self.http('/')[0], 200)

    def test_crash_after_unrelated_wal_commit_invalidates_restoration(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        older = self.root / 'older'
        self.server_command('backup', self.guild, older)
        main = self.guild / store.DB_NAME
        before = main.read_bytes()
        args = ('chat', '--key', 'last')
        receipt = self.cli('A', *args, body=b'after backup')
        self.stop()  # kill before clean shutdown/checkpoint
        self.assertEqual(main.read_bytes(), before)
        self.assertGreater((self.guild / (store.DB_NAME + '-wal')).stat().st_size, 0)
        with self.assertRaisesRegex(ValueError, 'recovery point differs'):
            ownership.handover(self.guild, older)
        self.assert_serve_refused(older, b'no active writer authority')
        latest = self.root / 'latest'
        self.server_command('backup', self.guild, latest)
        self.server_command('handover', self.guild, latest)
        self.start(latest)
        self.assertEqual(self.cli('A', *args, body=b'after backup'), receipt)

    def test_scheduled_archive_and_isolated_restart(self):
        offline = self.root / 'offline'
        pin = subprocess.check_output([*self.command, 'keygen', offline], timeout=10).strip().decode()
        public = self.root / 'archive.pub'
        shutil.copyfile(offline / 'archive.pub', public)
        vault = self.root / 'vault'
        vault.mkdir(mode=0o700)
        save = [*self.command, 'save', self.guild, vault, '--public', public, '--fingerprint', pin]
        self.cli('A', 'join', '', self.guild / 'root.invite')
        old = self.cli('A', 'me')['credential_id']
        shutil.copytree(self.root / 'A', self.root / 'old')
        key = self.root / 'memory.key'
        self.cli('A', 'memory-keygen', key)
        note = self.cli('A', 'save-memory', key, self.root / 'retry', body=b'forget this')
        stale = json.loads(subprocess.check_output(save, timeout=10))['sha256']
        forget = self.cli('A', 'forget-memory', note['memory_id'])
        new = self.cli('A', 'rotate', '--credential-id', old)['credential_id']
        args = ('post', 'private-marker', '--criteria', 'text', '--reward', '100', '--deposit', '10', '--key', 'job')
        post = self.cli('A', *args)

        # The writer is quiescent from here until stopped, with all writes known.
        with subprocess.Popen([*save, '--interval', '1'], stdout=subprocess.PIPE, stderr=subprocess.PIPE) as proc:
            try:
                first = json.loads(proc.stdout.readline())
                second = json.loads(proc.stdout.readline())
                # Swapping the recipient stops the loop rather than falling back to plaintext.
                archive.keygen(self.root / 'other')
                shutil.copyfile(self.root / 'other' / 'archive.pub', public)
                extra, errors = proc.communicate(timeout=10)
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertEqual(proc.returncode, 1)
        self.assertIn(b'fingerprint mismatch', errors)
        self.assertFalse(extra)
        self.assertNotEqual(first['sha256'], second['sha256'])
        self.stop()
        start = iso_time(store.utc_now())
        digest = second['sha256']
        packed = vault / digest / archive.NAME
        self.assertEqual(second['bytes'], packed.stat().st_size)
        self.assertEqual(sha256(packed.read_bytes()).hexdigest(), digest)
        self.assertNotIn(b'private-marker', packed.read_bytes())
        self.assertNotIn(b'SQLite format 3', packed.read_bytes())
        if os.name == 'posix':
            self.assertEqual(packed.stat().st_mode & 0o077, 0)
        self.assertEqual({p.name for p in vault.rglob('*') if p.is_file()}, {archive.NAME})
        target = self.root / 'replacement'
        options = ['--credential-id', old, '--credential-id', new, '--event-id', forget['event_id'],
                   '--event-id', post['event_id'], '--task-id', post['task_id']]
        before = self.inspect(self.guild, *options)
        self.guild.rename(self.root / 'retired')
        restore = ['--home', offline, '--sha256', digest]
        rejected = subprocess.run([*self.command, 'restore', vault / stale / archive.NAME, target, *restore],
                                  capture_output=True, timeout=10)
        self.assertEqual(rejected.returncode, 1)
        self.assertIn(b'receipt mismatch', rejected.stderr)
        self.assertFalse(target.exists())
        subprocess.run([*self.command, 'restore', packed, target, *restore], check=True, timeout=10)
        report = self.inspect(target, *options)
        self.assertEqual(report, before | {'as_of': report['as_of']})
        self.assertEqual(report['credential_states'], {old: 'revoked', new: 'active'})
        self.assertEqual(report['event_states'], {forget['event_id']: 'present', post['event_id']: 'present'})
        self.assertEqual(report['waiting_timers']['escrow_g'], 100)
        with store.connect(target, readonly=True) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memories').fetchone()[0], 0)
        # An authentic older package passes every archive check with its own receipt.
        # It has no timers, but must not resurrect a credential or forgotten memory.
        earlier = self.root / 'earlier'
        archive.restore(vault / stale / archive.NAME, earlier, offline, stale)
        self.assertEqual(self.inspect(earlier, *options)['credential_states'][old], 'active')
        self.assert_serve_refused(earlier, b'no active writer authority')
        with self.assertRaisesRegex(ValueError, 'recovery point differs'):
            ownership.handover(self.root / 'retired', earlier)
        self.assert_serve_refused(target, b'no active writer authority', '--resume-timers', '--outage-start', start)
        self.server_command('handover', self.root / 'retired', target)
        self.assert_resume_required(target)
        self.start(target, '--resume-timers', '--outage-start', start)
        self.assert_serve_refused(self.root / 'retired', b'no active writer authority',
                                  '--resume-timers', '--outage-start', start)
        self.assertEqual(self.inspect(self.root / 'retired')['outages']['intervals'], 0)
        self.cli('old', 'me', error='unauthorized')
        self.assertFalse(self.cli('A', 'memory')['items'])
        self.assertEqual(self.cli('A', *args), post)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 900)
        self.stop()
        self.assertEqual(self.inspect(target)['outages']['intervals'], 1)
