"""Checks for the change selector; no servers, Git checkout or optional tools needed."""

from contextlib import redirect_stderr, redirect_stdout
import os
from io import StringIO
from pathlib import Path
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

from tests import __main__ as runner
from tests import browser, plan


class Selection(unittest.TestCase):
    def test_focus_and_merge(self):
        self.assertFalse(runner.affected(['docs/quickstart.md']))
        self.assertEqual(runner.affected(['skills/yonder/scripts/run.py']),
                         {'tests.test_resident', runner.AGENT_JOURNEY, 'tests.test_skill', 'tests.test_cooperation',
                          'tests.test_presence.LiveClients', runner.SKILL_PROXY, 'tests.test_dependencies'})
        for name in ('scripts/resident.py', 'scripts/wake_if.py', 'scripts/pi_web.py', 'references/resident.md',
                     'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer'):
            expected = {'tests.test_resident', runner.AGENT_JOURNEY, 'tests.test_skill'}
            if name.endswith('.py'):
                expected.add('tests.test_dependencies')
            self.assertEqual(runner.affected(['skills/yonder/' + name]), expected)
        for path in ('tests/field_capture.py', 'tests/fieldtrial.py'):
            self.assertEqual(runner.affected([path]), {'tests.test_fieldtrial'})
        self.assertEqual(runner.affected(['tests/test_extend.py']), {'tests.test_extend'})
        self.assertEqual(runner.affected(['yonder/names.py', 'tests.test_names.Names']),
                         {'tests.test_names', 'tests.test_service', 'tests.test_outages', 'tests.test_members',
                          'tests.test_social', 'tests.test_identity', 'tests.test_dependencies'})
        for path in ('yonder/web/app.js', 'tests/web-smoke.mjs', 'tests/web-smoke/trial.mjs',
                     'tests/web-smoke/journey/subcontract.mjs'):
            self.assertEqual(runner.affected([path]), {'tests.test_cli.Web'}, path)
        self.assertEqual(runner.affected(['yonder/client_paths.py']), runner.CLIENTS | {'tests.test_dependencies'})
        for path in ('yonder/cli_request.py', 'yonder/cli_output.py', 'yonder/client_rpc.py'):
            self.assertEqual(runner.affected([path]), runner.affected(['yonder/__main__.py']))
        self.assertEqual(runner.affected(['yonder/transport.py']), runner.CLIENTS | {'tests.test_server', 'tests.test_dependencies'})
        self.assertEqual(runner.affected(['skills/yonder/SKILL.md']), {'tests.test_skill'})
        self.assertEqual(runner.affected(['skills/yonder/yonder']),
                         {'tests.test_skill', 'tests.test_resident.InstalledResident'})
        self.assertEqual(runner.affected(['tools/sync_skill.py']),
                         {'tests.test_skill', 'tests.test_resident.InstalledResident', 'tests.test_cooperation',
                          'tests.test_presence.LiveClients', runner.SKILL_PROXY, 'tests.test_dependencies'})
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

    def test_command_consumers(self):
        for name, required, unrelated in (
            ('social', 'tests.test_presence.LiveClients', 'tests.test_crypto'),
            ('tasks', 'tests.test_crypto', 'tests.test_memory.MemoryCLI'),
            ('pages', 'tests.test_memory.MemoryCLI', 'tests.test_names.NameCLI'),
            ('member', 'tests.test_names.NameCLI', 'tests.test_presence.TemporaryDM'),
        ):
            source = f'yonder/cli_{name}.py'
            selected = runner.affected([source])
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

    def test_every_shipped_copy_follows_its_source(self):
        for path in runner.SKILL_FILES:
            with self.subTest(source=path):
                copy = 'skills/yonder/scripts/' + path
                selected = runner.affected([path])
                self.assertEqual(runner.affected([copy]), selected)
                self.assertEqual(runner.affected([copy, path]), selected)
                self.assertTrue({'tests.test_skill.Bundle', 'tests.test_skill'} & selected)
                self.assertTrue(any(f'{copy} -> {path}' in cause
                                    for causes in runner.reasons([copy]).values() for cause in causes))
        self.assertEqual(runner.affected(['skills/yonder/scripts/yonder/common.py']), runner.ALL)

    def test_skill_workflows_and_cross_domain_calls(self):
        tasks = runner.affected(['yonder/cli_tasks.py'])
        social = runner.affected(['yonder/cli_social.py'])
        self.assertIn('tests.test_skill.SubcontractSkill', tasks & social)
        self.assertIn('tests.test_skill.MemorySkill', tasks - social)
        self.assertIn('tests.test_skill.LibrarySkill', social - tasks)
        self.assertIn('tests.test_skill.ReferenceSkill', social - tasks)
        self.assertEqual({name for name in tasks | social if name.startswith('tests.test_skill')},
                         set(plan.classes('tests.test_skill')))
        for domain, required, unrelated in [('library', 'Library', 'Subcontract'), ('memory', 'Memory', 'Library')]:
            selection = runner.reasons([], [domain])
            self.assertIn(f'tests.test_skill.{required}Skill', selection)
            self.assertNotIn(f'tests.test_skill.{unrelated}Skill', selection)
            self.assertNotIn('tests.test_skill', selection)

    def test_browser_topics_match_the_real_entry_and_pages(self):
        entry = (runner.ROOT / 'tests/web-smoke.mjs').read_text(encoding='utf-8')
        self.assertCountEqual(re.findall(r"import './web-smoke/([\w-]+)\.mjs'", entry), browser.TOPICS)
        for path in browser.SUITES:
            self.assertTrue((runner.ROOT / path).is_file(), path)
        for shared in ('app', 'runtime', 'identity', 'mldsa', 'ui', 'account', 'listings', 'cards'):
            self.assertNotIn(f'yonder/web/{shared}.js', browser.SUITES)

    def test_browser_preview_keeps_cross_page_and_shared_checks(self):
        def preview(*paths):
            stderr = StringIO()
            with redirect_stderr(stderr), redirect_stdout(StringIO()), patch.object(runner, 'run') as worker:
                self.assertEqual(runner.main(['--list', *paths]), 0)
                worker.assert_not_called()
            return stderr.getvalue()

        focused = preview('yonder/web/discussions.js', 'yonder/web/library.js', 'yonder/web/reader.js', 'tests/web-smoke/skill.mjs')
        self.assertIn('--test-concurrency=1', focused)
        self.assertCountEqual(re.findall(r'tests/web-smoke/([\w-]+)\.mjs', focused),
                              ['journey', 'navigation', 'library', 'realtime'])
        for path in ('yonder/guest_pages.py', 'yonder/guest_library.py'):
            self.assertIn('tests/web-smoke/library.mjs', preview(path))
            self.assertLessEqual({'tests.test_guest_articles', 'tests.test_cli'}, runner.affected([path]))
        self.assertIn('tests/web-smoke/account.mjs', preview('yonder/web/chat.js'))
        self.assertIn('YONDER_CHAT_CHROME=1', preview('yonder/web/live-chat.js'))
        self.assertIn('tests/web-smoke/journey.mjs', preview('tests/web-smoke/journey/subcontract.mjs'))
        full = preview('--domain', 'web')
        self.assertIn('node --test tests/web-smoke.mjs', full)
        for path in ('yonder/web/runtime.js', 'tests/web-smoke/trial.mjs', 'yonder/web/new.js'):
            self.assertEqual(preview(path, 'yonder/web/library.js'), full)
        self.assertFalse(preview('tests/test_names.py'))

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
        self.assertEqual(runner.affected(['yonder/presence.py']),
                         {'tests.test_dependencies', runner.AGENT_JOURNEY, 'tests.test_presence', 'tests.test_relay',
                          'tests.test_identity', 'tests.test_wait_client'})
        for source in ('tests/test_resident.py', 'yonder/relay.py', 'yonder/relay_client.py', 'yonder/brief.py',
                       'yonder/cli_social.py', 'yonder/wait_client.py', 'yonder/wait_sources.py'):
            self.assertIn('tests.test_agent_cooperation', runner.affected([source]), source)
        self.assertEqual(runner.affected(['tests/reading_pack.py']), {'tests.test_collective'})
        self.assertLessEqual({'tests.test_cooperation', 'tests.test_spaces.Experiments'},
                             runner.affected(['yonder/library.py']))

    def test_wait_sources_follow_membership_without_selecting_the_server_lifecycle(self):
        source = 'yonder/wait_sources.py'
        selected = runner.affected([source])
        self.assertLessEqual({'tests.test_presence', 'tests.test_server.LongPolling', 'tests.test_resident.Listener',
                              'tests.test_wait_client', 'tests.test_identity'}, selected)
        self.assertFalse({'tests.test_backup', 'tests.test_server', 'tests.test_resident'} & selected)
        self.assertIn('tests.test_presence.RealtimeParameters', plan.partition(selected, 'fast'))
        for path in ('yonder/social.py', 'yonder/spaces.py'):
            self.assertIn(f'{path} -> {source}', runner.reasons([path])['tests.test_resident.Listener'])
        self.assertIn('tests.test_social.SocialParameters', plan.partition(runner.reasons([], ['social']), 'fast'))

    def test_membership_header_and_server_adapters(self):
        selected = runner.reasons([], ['identity'])
        self.assertLessEqual({'tests.test_members.MemberParameters', 'tests.test_members.Membership',
                              'tests.test_rotate.Rotation'}, plan.partition(selected, 'fast').keys())
        self.assertLessEqual({'tests.test_server', 'tests.test_identity', 'tests.test_rotate.RotateCLI'},
                             plan.partition(selected, 'integration').keys())
        for name in ('members', 'moderation', 'dashboard', 'library', 'spaces', 'polls', 'social', 'attempts'):
            self.assertIn('tests.test_members', runner.affected([f'yonder/{name}.py']))
        self.assertNotIn('tests.test_backup', runner.affected(['yonder/dashboard.py']))
        self.assertEqual(runner.affected(['yonder/endpoints.py']), runner.affected(['yonder/server.py']))
        self.assertLessEqual({'tests.test_backup', 'tests.test_arbitration', 'tests.test_market', 'tests.test_cancel'},
                             runner.affected(['yonder/inspection.py']))
        self.assertEqual(runner.affected(['skills/yonder/scripts/yonder/secret_files.py']), runner.ALL)

    def test_baseline_journeys(self):
        for name in ('library', 'guest_library', 'memory', 'memory_client'):
            self.assertIn(runner.HISTORY, runner.affected([f'yonder/{name}.py']))
        for name in ('board', 'contracts'):
            self.assertIn(runner.AGENT_JOURNEY + '.Everyday.test_market', runner.affected([f'yonder/{name}.py']))

    def test_library_and_memory_boundaries(self):
        library = runner.affected(['yonder/library.py'])
        self.assertLessEqual({'tests.test_library_boundary', 'tests.test_skill.LibrarySkill',
                              'tests.test_identity', 'tests.test_resident.Listener.test_listener_discussion_notices',
                              'tests.test_peers.Handoffs.test_reading_a_source_still_requires_its_own_grant'}, library)
        self.assertFalse({'tests.test_audit', 'tests.test_backup', 'tests.test_skill'} & library)
        self.assertLessEqual({'tests.test_library_boundary.LibraryParameters',
                              'tests.test_library_boundary.LibraryTransaction'}, set(plan.partition(library, 'fast')))
        self.assertIn('tests.test_library_boundary.LibraryTransaction', runner.affected(['tests/guild.py']))
        memory = runner.affected(['yonder/memory.py'])
        self.assertIn('tests.test_memory', memory)
        self.assertNotIn('tests.test_library_boundary', memory)

    def test_trade_domains_include_cross_contract_replay_and_waiters(self):
        for domain in ('contracts', 'economy'):
            selected = runner.reasons([], [domain])
            self.assertIn('tests.test_transactions.TradeParameters', plan.partition(selected, 'fast'))
            self.assertIn('tests.test_transactions.ChildSettlement', plan.partition(selected, 'integration'))
            self.assertLessEqual({'tests.test_audit', 'tests.test_dispute', 'tests.test_subcontract'}, selected.keys())
            cases = {name for group in runner.shards(selected) for name in group}
            self.assertTrue(any(name.startswith('tests.test_skill.SubcontractSkill.') for name in cases))
            self.assertTrue('tests.test_backup' in selected or 'tests.test_backup.SubcontractRecovery' in selected)
            self.assertNotIn('tests.test_memory', selected)
        reasons = runner.reasons(['yonder/task_state.py'])
        self.assertIn('yonder/task_state.py -> yonder/wait_sources.py', reasons['tests.test_server'])
        self.assertIn('yonder/disputes.py -> yonder/board.py',
                      runner.reasons(['yonder/disputes.py'])['tests.test_opportunities'])

    def test_shared_or_unknown_code_expands_scope(self):
        audited = ('yonder/income.py', 'yonder/fund.py', 'yonder/delegation.py', 'yonder/bounties.py', 'yonder/moderation.py')
        for path in ('tests/contracts.py', 'tests/guild.py', 'yonder/opportunities.py', *audited):
            self.assertIn('tests.test_audit', runner.affected([path]), path)
        for path in audited:
            self.assertLessEqual({'tests.test_backup.BackupPublication', 'tests.test_recovery.NodeRecovery'},
                                 runner.affected([path]), path)
        for path in ('yonder/schema.sql', 'yonder/service.py', 'yonder/codes.py', 'yonder/common.py',
                     'yonder/secret_files.py', 'yonder/kernel.py', 'yonder/access.py', 'yonder/domains.py',
                     'yonder/validation.py', 'yonder/parameters.py', 'yonder/store.py', 'yonder/genesis.py',
                     'yonder/snapshots.py', 'yonder/audit.py', 'yonder/audit_checks.py', 'yonder/audit_disputes.py',
                     'yonder/audit_eligibility.py', 'yonder/audit_execution.py', 'yonder/audit_restrictions.py',
                     'yonder/arbitration.py', 'yonder/transitions.py', 'yonder/cases.py', 'yonder/settlement.py',
                     'yonder/new.py'):
            self.assertEqual(runner.affected([path, 'tests/client.py']), runner.ALL)

    def test_host_policy_and_adapters(self):
        base = 'skills/yonder/scripts/residency/'
        loopback = {'tests.test_dependencies', 'tests.test_resident', runner.AGENT_JOURNEY, 'tests.test_skill.SkillEntry'}
        for module in ('__init__', 'clock', 'settings', 'positions', 'listener', 'harness'):
            self.assertEqual(runner.affected([base + module + '.py']), loopback)
        policy = base + 'policy.py'
        self.assertEqual(runner.affected([policy]), loopback | {'tests.test_wake_policy'})
        domain = runner.reasons([], ['resident'])
        self.assertIn('tests.test_wake_policy', domain)
        self.assertIn('tests.test_resident', domain)
        self.assertEqual(set(plan.partition(runner.affected([policy]), 'fast')),
                         {'tests.test_wake_policy.WakePolicy', 'tests.test_resident.WakeRules',
                          'tests.test_dependencies.Dependencies'})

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
        self.assertNotIn('tests.test_skill.LibrarySkill', preview)

    def test_new_deleted_and_renamed_paths(self):
        with patch.object(runner.subprocess, 'check_output', side_effect=[
                b'yonder/names.py\0yonder/memory.py\0docs/with space.md\0', b'tests/test_new.py\0']) as git, \
                patch.dict(runner.MODULES, {'tests/test_new.py': 'tests.test_new'}):
            paths = runner.changed('HEAD~1')
            self.assertEqual(paths, {'yonder/names.py', 'yonder/memory.py', 'docs/with space.md', 'tests/test_new.py'})
            selected = runner.affected(paths)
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
        for path in runner.CALLERS:
            targets = runner.affected([path])
            self.assertTrue(targets - {'tests.test_dependencies'}, path)
            names.update(targets)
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
        for name in ('tests.test_resident.Listener', 'tests.test_skill.LibrarySkill'):
            self.assertCountEqual(list(plan.shards([name])), [(case,) for case in self.ids([name])])

    def test_partial_class_and_module_fixtures_stay_together(self):
        from tests import test_skill
        module = test_skill.__name__
        cls = module + '.LibrarySkill'
        methods = sorted(self.ids([cls]))[:2]
        with patch.object(test_skill.LibrarySkill, 'setUpClass', classmethod(lambda cls: None)):
            self.assertEqual(list(plan.shards([cls])), [(cls,)])
            self.assertEqual(list(plan.shards(methods)), [tuple(methods)])
        with patch.object(test_skill, 'tearDownModule', lambda: None, create=True):
            self.assertEqual(list(plan.shards([module])), [(module,)])
            names = sorted([*methods, module + '.SkillEntry'])
            self.assertEqual(list(plan.shards(names)), [tuple(names)])


class Workers(unittest.TestCase):
    def test_shard_never_inherits_member_state(self):
        with patch.dict(os.environ, YONDER_HOME='private', YONDER_KEY='key', YONDER_PORT='1',
                        YONDER_MEMORY_KEY='secret', YONDER_TEST_COSTS='1'), patch.object(runner.subprocess, 'run') as call:
            runner.run(['tests.test_cli_objects'])
            env = call.call_args.kwargs['env']
            self.assertFalse({'YONDER_HOME', 'YONDER_KEY', 'YONDER_PORT', 'YONDER_MEMORY_KEY'} & env.keys())
            self.assertNotEqual(env['HOME'], os.environ.get('HOME'))
            self.assertEqual(env['USERPROFILE'], env['HOME'])
            self.assertEqual(env['YONDER_TEST_COSTS'], '1')
            self.assertFalse(Path(env['HOME']).exists())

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
