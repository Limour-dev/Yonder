"""Checks for the change selector; no servers, Git checkout or optional tools needed."""

import unittest
from unittest.mock import patch

from tests import __main__ as runner


class Selection(unittest.TestCase):
    def test_focus_and_merge(self):
        self.assertFalse(runner.affected(['docs/quickstart.md']))
        self.assertEqual(runner.affected(['skills/yonder/scripts/run.py']),
                         {'tests.test_resident', 'tests.test_skill', 'tests.test_cooperation', runner.SKILL_PROXY})
        for name in ('scripts/resident.py', 'scripts/wake_if.py', 'scripts/pi_web.py', 'references/resident.md',
                     'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer'):
            self.assertEqual(runner.affected(['skills/yonder/' + name]), {'tests.test_resident', 'tests.test_skill'})
        for path in ('tests/field_capture.py', 'tests/fieldtrial.py'):
            self.assertEqual(runner.affected([path]), {'tests.test_fieldtrial'})
        self.assertEqual(runner.affected(['tests/test_extend.py']), {'tests.test_extend'})
        self.assertEqual(runner.affected(['yonder/names.py', 'tests.test_names.Names']),
                         {'tests.test_names', 'tests.test_service', 'tests.test_outages'})
        for path in ('yonder/web/app.js', 'tests/web-smoke.mjs', 'tests/web-smoke/trial.mjs',
                     'tests/web-smoke/journey/subcontract.mjs'):
            self.assertEqual(runner.affected([path]), {'tests.test_cli.Web'}, path)
        for path in ('yonder/client_paths.py', 'yonder/cli_member.py',
                     'yonder/cli_pages.py', 'yonder/cli_social.py', 'yonder/cli_tasks.py'):
            self.assertEqual(runner.affected([path]), runner.affected(['yonder/__main__.py']))
        self.assertEqual(runner.affected(['yonder/transport.py']), runner.CLIENTS | {'tests.test_server'})
        self.assertEqual(runner.affected(['skills/yonder/SKILL.md']), {'tests.test_skill'})
        self.assertEqual(runner.affected(['skills/yonder/yonder']),
                         {'tests.test_skill', 'tests.test_resident.InstalledResident'})
        for path in ('skills/yonder/scripts/yonder/__main__.py', 'skills/yonder/scripts/yonder/transport.py',
                     'tools/sync_skill.py'):
            self.assertEqual(runner.affected([path]), {'tests.test_skill', 'tests.test_resident.InstalledResident',
                                                       'tests.test_cooperation', 'tests.test_presence.LiveClients', runner.SKILL_PROXY})
        for source in ('yonder/identity.py', 'yonder/rpc.py', 'yonder/limits.py', 'yonder/sealed.py', 'requirements.txt'):
            self.assertEqual(runner.affected([source]), runner.affected(['yonder/server.py']))
            self.assertIn('tests.test_identity', runner.affected([source]))
        self.assertEqual(runner.affected(['tests/wal.py']), {'tests.test_wal', 'tests.test_capacity'})
        self.assertEqual(runner.affected(['tests/backup.py']), {'tests.test_backup', 'tests.test_capacity'})
        self.assertEqual(runner.affected(['yonder/writer.py']), runner.affected(['yonder/server.py']))
        self.assertEqual(runner.affected(['yonder/waiting.py']), runner.affected(['yonder/server.py']))
        self.assertIn('tests.test_backup.AttemptRecovery', runner.affected(['yonder/attempts.py']))
        self.assertIn('tests.test_resident.InstalledResident.test_subcontract_across_skill_replacement',
                      runner.affected(['yonder/attempts.py']))
        self.assertIn('tests.test_resident.InstalledResident', runner.affected(['yonder/memory.py']))
        self.assertLessEqual({'tests.test_market', 'tests.test_income', 'tests.test_recovery.NodeRecovery'},
                             runner.affected(['yonder/income.py']))
        self.assertIn('tests.test_backup.SubcontractRecovery', runner.affected(['yonder/attempts.py']))
        self.assertIn('tests.test_backup.PriorityRecovery', runner.affected(['yonder/attempts.py']))
        for path in ('yonder/attempts.py', 'yonder/server.py', 'yonder/__main__.py', 'tests/client.py'):
            self.assertIn('tests.test_recovery', runner.affected([path]))
        self.assertEqual(runner.affected(['tests/discovery_load.py']),
                         {'tests.test_capacity.DiscoveryLoad', 'tests.test_opportunities'})
        self.assertEqual(runner.affected(['tests/capacity.py']),
                         {'tests.test_backup', 'tests.test_wal', 'tests.test_capacity',
                          'tests.test_server', 'tests.test_timed', 'tests.test_service', 'tests.test_attempts',
                          'tests.test_extend', 'tests.test_abandon', 'tests.test_names.Names'})

    def test_cooperation_suites_follow_shared_dependencies(self):
        for path in ('yonder/social.py', 'yonder/moderation.py', 'tests/guild.py', 'yonder/attempts.py',
                     'yonder/experiments.py', 'yonder/polls.py', 'yonder/spaces.py', 'yonder/windows.py', 'yonder/work_items.py', 'yonder/handoffs.py', 'yonder/peer_review.py'):
            self.assertLessEqual(runner.SOCIAL, runner.affected([path]), path)
        for path in ('yonder/social.py', 'yonder/spaces.py'):
            self.assertIn('tests.test_server', runner.affected([path]))
        self.assertEqual(runner.affected(['tests/test_spaces.py']), {'tests.test_spaces', 'tests.test_work_items'})
        self.assertIn('tests.test_cooperation', runner.SOCIAL & runner.CLIENTS)
        self.assertIn('tests.test_collective', runner.SOCIAL & runner.CLIENTS)
        self.assertIn('tests.test_presence', runner.SOCIAL & runner.CLIENTS)
        self.assertEqual(runner.affected(['yonder/presence.py']), {'tests.test_presence', 'tests.test_identity'})
        self.assertEqual(runner.affected(['tests/reading_pack.py']), {'tests.test_collective'})
        self.assertLessEqual({'tests.test_cooperation', 'tests.test_spaces.Experiments'},
                             runner.affected(['yonder/library.py']))

    def test_shared_or_unknown_code_expands_scope(self):
        audited = ('yonder/income.py', 'yonder/fund.py', 'yonder/delegation.py', 'yonder/bounties.py', 'yonder/moderation.py')
        for path in ('tests/contracts.py', 'tests/guild.py', 'yonder/opportunities.py', *audited):
            self.assertIn('tests.test_audit', runner.affected([path]), path)
        for path in audited:
            self.assertLessEqual({'tests.test_backup.BackupPublication', 'tests.test_recovery.NodeRecovery'},
                                 runner.affected([path]), path)
        for path in ('yonder/schema.sql', 'yonder/service.py', 'yonder/audit.py', 'yonder/audit_checks.py',
                     'yonder/audit_disputes.py', 'yonder/audit_eligibility.py', 'yonder/audit_execution.py',
                     'yonder/audit_restrictions.py',
                     'yonder/arbitration.py', 'yonder/transitions.py', 'yonder/new.py'):
            self.assertEqual(runner.affected([path, 'tests/client.py']), runner.ALL)

    def test_tracked_and_untracked_paths(self):
        with patch.object(runner.subprocess, 'check_output', side_effect=[
                b'yonder/names.py\0docs/with space.md\0', b'tests/test_new.py\0']):
            self.assertEqual(runner.changed('HEAD'),
                             {'yonder/names.py', 'docs/with space.md', 'tests/test_new.py'})
