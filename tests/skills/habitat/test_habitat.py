"""A standalone Habitat keeps local arrangements and clock choices private."""
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest

from skills.habitat.scripts.residency.settings import SKILL


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class Habitat(unittest.TestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(TemporaryDirectory()))
        installed = root / 'skills' / 'habitat'
        shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns('__pycache__'))
        self.project = root / 'project'
        self.project.mkdir()
        self.env = dict(HOME=str(root), PATH=os.pathsep.join([str(root), str(Path(sys.executable).parent), os.defpath]))
        self.entry = installed / 'habitat'

    def cli(self, *args, success=True, body=b''):
        named = args[0] in ('settle', 'visit') or args[:2] == ('list', 'residents') or (
            args[:2] == ('list', 'sessions') and len(args) > 2 and not args[2].startswith('-'))
        if args[0] == 'self':
            cmd = [self.home / 'bin/habitat', *args]
        elif named or args[0].startswith('--'):
            cmd = [self.entry, *args]
        else:
            cmd = [self.entry, '--home', self.home, *args]
        result = subprocess.run(cmd, cwd=self.project, env=self.env, input=body,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout.strip()

    def settle(self, name, grants=''):
        home = Path(self.cli('settle', name).decode())
        self.home = home
        self.cli('init')
        with (home / 'resident/resident.toml').open('a') as cfg:
            cfg.write(grants)
        return home


    def test_waiting_is_not_authority_to_wake(self):
        from skills.habitat.scripts.residency import life, settings, store, wishes
        home = self.settle('autumn')
        self.cli('self', 'plan', '--sleep')
        self.cli('resume')
        now = int(time.time())
        root = home / 'resident'
        cfg = settings.config(root)
        paths = settings.Paths(home)
        with store.open_home(root) as db:
            for form in ({'延时': '1s'}, {'延时': '2s'}, {'勿扰至': str(now + 1000)}):
                with db:
                    wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                     wishes.prepare(paths, db, cfg, form, now), now)
            wishes.observe(paths, db, cfg, now + 10, lambda: False)
            self.assertEqual(len(life.choices(db).outlook.pending), 2)
            self.assertEqual(self.cli('tick'), b'idle')
            self.assertEqual(life.conditions(db, cfg)['used_today'], 0)
            self.assertEqual(len(life.choices(db).outlook.pending), 2)

    def test_quiet_applies_to_speech_and_knocks_until_both_periods_end(self):
        from unittest.mock import patch
        from skills.habitat.scripts.residency import ledger, life, perception, reminders, settings, store, wishes
        sender = settings.Paths(self.settle('visitor', 'doorbell = true\n'))
        home = self.settle('autumn', 'doorbell = true\n')
        root = home / 'resident'
        cfg = settings.config(root)
        now = int(time.time())
        self.cli('self', 'plan', '--knocks', 'on', '--quiet-until', str(now + 600))
        form = {'勿扰至': str(now + 1200)}
        with store.open_home(root) as db, patch.object(reminders.harness, 'query', return_value={'sender': '⟬U2⟭'}):
            with db:
                ref = wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                       wishes.prepare(settings.Paths(home), db, cfg, form, now), now)
            self.assertEqual(life.conditions(db, cfg)['quiet_until'], now + 1200)
            self.cli('self', 'plan', '--quiet-until', '0')
            reminders.knock(sender, cfg, '⟬U1⟭')
            self.assertIsNone(store.get(db, 'knock'))
            self.assertEqual(perception.reserve(root, cfg), 'quiet')
            self.assertIsNone(store.get(db, 'interruptions'))
            with db:
                ledger.cancel(db, ledger.get(db, ref), now)
            self.assertIsNone(perception.reserve(root, cfg))
            reminders.knock(sender, cfg, '⟬U1⟭')
            self.assertEqual(store.get(db, 'knock')[0], '⟬U2⟭')
