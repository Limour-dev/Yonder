"""Checks for the change selector; no servers, Git checkout or optional tools needed."""

from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import __main__ as runner
from tests import plan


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
        self.assertEqual(runner.affected(['yonder/client_paths.py']), runner.CLIENTS)
        for path in ('yonder/cli_request.py', 'yonder/cli_output.py', 'yonder/client_rpc.py'):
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
                      {name for group in runner.shards(runner.affected(['yonder/attempts.py'])) for name in group})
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
                         {'tests.test_backup', 'tests.test_wal', 'tests.test_opportunities', 'tests.test_capacity',
                          'tests.test_server', 'tests.test_timed', 'tests.test_service', 'tests.test_attempts',
                          'tests.test_extend', 'tests.test_abandon', 'tests.test_names.Names'})

    def test_command_consumers_and_shipped_sources(self):
        for name, required, unrelated in (
            ('social', 'tests.test_presence.LiveClients', 'tests.test_crypto'),
            ('tasks', 'tests.test_crypto', 'tests.test_memory.MemoryCLI'),
            ('pages', 'tests.test_memory.MemoryCLI', 'tests.test_names.NameCLI'),
            ('member', 'tests.test_names.NameCLI', 'tests.test_presence.TemporaryDM'),
        ):
            source = f'yonder/cli_{name}.py'
            copy = 'skills/yonder/scripts/' + source
            selected = runner.affected([source])
            self.assertEqual(selected, runner.affected([copy]))
            self.assertEqual(selected, runner.affected([source, copy]))
            fast = plan.partition(selected, 'fast')
            self.assertIn('tests.test_cli_units.' + name.title(), fast)
            self.assertIn('tests.test_skill.Bundle', fast)
            integration = plan.partition(selected, 'integration')
            self.assertIn(required, integration)
            self.assertIn('tests.test_skill.SkillInstallation', integration)
            self.assertTrue({'tests.test_cli', 'tests.test_cli.TwoClients'} & integration.keys())
            self.assertNotIn(unrelated, set(fast) | set(integration))
        self.assertIn('tests.test_cli_units.Pages', runner.affected(['yonder/cli_tasks.py']))
        # The restore drill saves CLI receipts through a local helper (post, take, extend).
        self.assertIn('tests.test_recovery.NodeRecovery', runner.affected(['yonder/cli_tasks.py']))
        self.assertEqual(runner.affected(['yonder/cli_extra.py']), runner.ALL)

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

    def test_host_policy_and_adapters(self):
        base = 'skills/yonder/scripts/residency/'
        loopback = {'tests.test_resident', 'tests.test_skill.SkillEntry'}
        for module in ('__init__', 'clock', 'settings', 'positions', 'listener', 'harness'):
            self.assertEqual(runner.affected([base + module + '.py']), loopback)
        policy = base + 'policy.py'
        self.assertEqual(runner.affected([policy]), loopback | {'tests.test_wake_policy'})
        domain = runner.reasons([], ['resident'])
        self.assertIn('tests.test_wake_policy', domain)
        self.assertIn('tests.test_resident', domain)
        self.assertEqual(set(plan.partition(runner.affected([policy]), 'fast')),
                         {'tests.test_wake_policy.WakePolicy', 'tests.test_resident.WakeRules'})

    def test_domains_callers_and_explanations(self):
        reasons = runner.reasons(['yonder/attempts.py', 'tests.test_skill.Bundle'], ['library', 'social'])
        self.assertIn('yonder/attempts.py -> yonder/social.py -> yonder/presence.py', reasons['tests.test_presence'])
        self.assertIn('tests.test_skill.Bundle', reasons['tests.test_skill'])
        self.assertNotIn('tests.test_skill.Bundle', reasons)
        self.assertIn('domain:library -> yonder/library.py', reasons['tests.test_library'])
        with patch.dict(runner.CALLERS, {'yonder/presence.py': {'yonder/attempts.py'}}):
            self.assertIn('tests.test_attempts', runner.affected(['yonder/presence.py']))
        output = StringIO()
        with patch.object(runner, 'changed', side_effect=AssertionError), patch.object(runner, 'run') as worker, \
                redirect_stdout(output):
            self.assertEqual(runner.main(['--domain', 'resident', '--domain', 'skill', '--fast', '--explain',
                                          'tests/test_runner.py']), 0)
            worker.assert_not_called()
        preview = output.getvalue().splitlines()
        self.assertEqual(preview.count('tests.test_skill.Bundle'), 1)
        self.assertIn('tests.test_runner.Selection', preview)
        self.assertIn('  <- domain:resident -> skills/yonder/scripts/resident.py', preview)
        self.assertNotIn('tests.test_skill.InstalledSkill', preview)

    def test_new_deleted_and_renamed_paths(self):
        with patch.object(runner.subprocess, 'check_output', side_effect=[
                b'yonder/names.py\0yonder/memory.py\0', b'tests/test_new.py\0']) as git, \
                patch.dict(runner.MODULES, {'tests/test_new.py': 'tests.test_new'}):
            selected = runner.affected(runner.changed('HEAD~1'))
            self.assertIn('--no-renames', git.call_args_list[0].args[0])
            self.assertLessEqual({'tests.test_names', 'tests.test_memory', 'tests.test_new'}, selected)
        for deleted in ('tests/test_gone.py', 'yonder/removed.py', 'skills/yonder/scripts/unknown.py'):
            self.assertEqual(runner.affected([deleted, 'tests/test_names.py']), runner.ALL)
        for args in (['--fast', '--integration'], ['--domain', 'unknown'], ['--domain', 'memory', '--all']):
            with self.assertRaises(SystemExit) as error, redirect_stderr(StringIO()):
                runner.main(args)
            self.assertEqual(error.exception.code, 2)


class Planning(unittest.TestCase):
    def ids(self, names):
        loader = unittest.TestLoader()
        suite = loader.loadTestsFromNames(sorted(names))
        self.assertFalse(loader.errors, loader.errors)
        return [case.id() for case in plan.cases(suite)]

    def test_impact_and_layer_names_exist(self):
        names = set.union(*runner.IMPACT.values()) | plan.FAST
        for target in names - runner.ALL:
            self.assertTrue(self.ids([target]), target)
        for domain in runner.DOMAINS:
            self.assertTrue(runner.reasons([], [domain]), domain)

    def test_shards_and_layers_match_serial_unittest(self):
        serial = self.ids(runner.ALL)
        self.assertEqual(len(serial), len(set(serial)))
        def planned(layer):
            targets = plan.partition(runner.ALL, layer)
            return self.ids([name for group in plan.shards(targets) for name in group])
        self.assertCountEqual(planned(None), serial)
        fast, integration = planned('fast'), planned('integration')
        self.assertCountEqual(fast + integration, serial)
        self.assertIn('tests.test_resident.WakeRules.test_example_rules', fast)
        self.assertIn('tests.test_skill.SkillEntry.test_auto_install_can_be_disabled', integration)
        unknown = 'tests.test_future.NewCase'
        self.assertEqual(plan.partition([unknown], 'integration'), {unknown: unknown})
        for name in ('tests.test_resident.Listener', 'tests.test_skill.InstalledSkill'):
            self.assertCountEqual(list(plan.shards([name])), [(case,) for case in self.ids([name])])

    def test_partial_class_and_module_fixtures_stay_together(self):
        from tests import test_skill
        module = test_skill.__name__
        cls = module + '.InstalledSkill'
        methods = sorted(self.ids([cls]))[:2]
        with patch.object(test_skill.InstalledSkill, 'setUpClass', classmethod(lambda cls: None)):
            self.assertEqual(list(plan.shards([cls])), [(cls,)])
            self.assertEqual(list(plan.shards(methods)), [tuple(methods)])
        with patch.object(test_skill, 'tearDownModule', lambda: None, create=True):
            self.assertEqual(list(plan.shards([module])), [(module,)])
            names = sorted([*methods, module + '.SkillEntry'])
            self.assertEqual(list(plan.shards(names)), [tuple(names)])


class Workers(unittest.TestCase):
    def test_serial_parallel_skip_failure_and_import_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            package = root / 'sample'
            package.mkdir()
            (package / '__init__.py').touch()
            (package / 'test_cases.py').write_text('''import unittest
from pathlib import Path
class Example(unittest.TestCase):
    def test_one(self): Path('one').touch(exist_ok=False)
    def test_two(self): Path('two').touch(exist_ok=False)
    @unittest.skip('optional')
    def test_skip(self): pass
''')
            (package / 'test_failure.py').write_text('''import unittest
class Failure(unittest.TestCase):
    def test_bad(self): self.fail('worker failure')
''')
            (package / 'test_broken.py').write_text("raise ImportError('broken import')")
            good = 'sample.test_cases'
            with patch.object(runner, 'ROOT', root), patch.object(plan, 'BY_METHOD', {good, 'sample.test_broken'}), \
                    patch.object(sys, 'path', [tmp, *sys.path]), patch.dict(sys.modules):
                for jobs in ('1', '2'):
                    log = StringIO()
                    with patch.object(runner, 'ALL', {good}), redirect_stdout(log):
                        self.assertEqual(runner.main(['--all', '-j', jobs]), 0, log.getvalue())
                    self.assertIn('3 shards, 0 failed', log.getvalue())
                    self.assertIn('skipped=1', log.getvalue())
                    for marker in ('one', 'two'):
                        (root / marker).unlink()
                log = StringIO()
                with patch.object(runner, 'ALL', {'sample.test_failure', 'sample.test_broken'}), redirect_stdout(log):
                    self.assertEqual(runner.main(['--all', '-j', '2']), 1)
                for message in ('2 shards, 2 failed', 'broken import', 'worker failure'):
                    self.assertIn(message, log.getvalue())
