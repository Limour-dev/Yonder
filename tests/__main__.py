"""Run affected unittest suites in parallel. See python3 -m tests -h."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from tests.plan import partition, shards
from tests.browser import browser_checks, web
from tools.sync_skill import FILES as SKILL_FILES

ROOT = Path(__file__).resolve().parents[1]
MODULES = {p.relative_to(ROOT).as_posix(): '.'.join(p.relative_to(ROOT).with_suffix('').parts)
           for p in (ROOT / 'tests').rglob('test*.py')}
ALL = set(MODULES.values())
CONTAINER = {'Dockerfile', '.dockerignore', 'compose.yaml', 'requirements.docker.lock', 'tests/compose_smoke.py'}
SKILL_PROXY = 'tests.test_https.DirectHTTPS.test_skill_me_through_connect'
AGENT_JOURNEY = 'tests.test_agent_cooperation'
BUNDLE = {'tests.test_skill', 'tests.test_resident.InstalledResident', 'tests.test_cooperation', 'tests.test_presence.LiveClients', SKILL_PROXY}
CLIENTS = {'tests.test_skill', 'tests.test_cooperation', 'tests.test_collective', 'tests.test_resident', 'tests.test_crypto',
           'tests.test_identity', 'tests.test_https', 'tests.test_recovery', 'tests.test_archive',
           'tests.test_cli', 'tests.test_cli_writes', 'tests.test_cli_objects', 'tests.test_fieldtrial', 'tests.test_names.NameCLI', 'tests.test_market.MarketCLI',
           'tests.test_memory.MemoryCLI', 'tests.test_income.IncomeCLI', 'tests.test_fund.FundCLI',
           'tests.test_wait_client', 'tests.test_presence', 'tests.test_relay', AGENT_JOURNEY,
           'tests.test_rotate.RotateCLI'}
# Mixed CLI journeys keep their real setup and cross-domain transitions. In particular,
# a member parser change affects join/invite even for tests of unrelated commands.
SKILL_ENTRY = {'tests.test_skill.Bundle', 'tests.test_skill.SkillEntry', 'tests.test_skill.SkillInstallation'}
SKILL_SOCIAL = SKILL_ENTRY | {'tests.test_skill.' + name + 'Skill' for name in
                              ('Library', 'Letters', 'Space', 'Peer', 'Poll', 'Reference', 'Subcontract')}
# MemorySkill posts a job before waking, SubcontractSkill verifies the DM thread.
SKILL_TASKS = SKILL_ENTRY | {'tests.test_skill.' + name + 'Skill' for name in
                             ('Agreement', 'Discovery', 'Subcontract', 'Board', 'Commission', 'Memory')}
CLI_JOURNEYS = {'tests.test_cli.TwoClients', 'tests.test_cli.Recovery', SKILL_PROXY,
                'tests.test_cooperation', 'tests.test_collective.ReadingPack', 'tests.test_fieldtrial',
                'tests.test_resident.Listener', 'tests.test_resident.InstalledResident',
                AGENT_JOURNEY, 'tests.test_wait_client.Waiting', 'tests.test_archive.ArchiveRecovery'}
CLI_COMMANDS = {
    'social': CLI_JOURNEYS | SKILL_SOCIAL | {
        'tests.test_cli_units.Social', 'tests.test_presence.LiveClients', 'tests.test_wait_client.HTTPSWait'},
    'pages': CLI_JOURNEYS | {'tests.test_skill', 'tests.test_cli_units.Pages', 'tests.test_presence.LiveClients', 'tests.test_https',
                            'tests.test_crypto.PrivateBodies', 'tests.test_memory.MemoryCLI', 'tests.test_wait_client.HTTPSWait',
                            'tests.test_recovery', 'tests.test_market.MarketCLI', 'tests.test_fund.FundCLI',
                            'tests.test_income.IncomeCLI', 'tests.test_rotate.RotateCLI'},
    # label_options is also used by the list page.
    'tasks': CLI_JOURNEYS | SKILL_TASKS | {
        'tests.test_cli_units.Tasks', 'tests.test_cli_units.Pages', 'tests.test_crypto',
        'tests.test_presence.LiveClients', 'tests.test_recovery.NodeRecovery',
        'tests.test_identity.Identity', 'tests.test_https', 'tests.test_rotate.RotateCLI',
        'tests.test_income.IncomeCLI', 'tests.test_fund.FundCLI', 'tests.test_wait_client.HTTPSWait'},
    'member': (CLIENTS - {'tests.test_presence', 'tests.test_identity', 'tests.test_collective', 'tests.test_archive'}) |
              {'tests.test_presence.LiveClients', 'tests.test_identity.Identity', 'tests.test_collective.ReadingPack',
               'tests.test_archive.ArchiveRecovery', 'tests.test_cli_units.Member'},
}
CLI_SHARED = CLIENTS | {'tests.test_cli_units'}
SERVER = CLIENTS | {'tests.test_server', 'tests.test_extend', 'tests.test_names',
                    'tests.test_capacity.DiscoveryLoad',
                    'tests.test_capacity.WriteTiming', 'tests.test_capacity.WriterRecovery',
                    'tests.test_wal', 'tests.test_wal_recovery', 'tests.test_backup', 'tests.test_upgrade', 'tests.test_outages'}
CONTRACTS = {'tests.test_' + name for name in
             ('transactions', 'market', 'fund', 'income', 'cancel', 'timed', 'outages', 'abandon', 'penalty', 'extend', 'delegation', 'dispute', 'arbitration', 'subcontract', 'eligibility', 'opportunities', 'attempts')}
SOCIAL = {'tests.test_social', 'tests.test_presence', 'tests.test_cooperation', 'tests.test_collective', 'tests.test_spaces',
          'tests.test_work_items', 'tests.test_peers', 'tests.test_polls'}
DISPUTE_CLI = {
    'tests.test_cli.TwoClients.test_extend_then_dispute_and_settle_across_snapshots',
    'tests.test_cli.TwoClients.test_arbitration_full_refund_and_replay_after_restore',
    'tests.test_cli.TwoClients.test_arbitration_replacement_and_appeal_restore',
    'tests.test_cli.TwoClients.test_fallback_cli_duration_and_restart_guard_without_panel',
}
HISTORY = AGENT_JOURNEY + '.Everyday.test_restore_history'
# The projections observed by audit.verify also gate snapshot publication and restart.
AUDIT = {'tests.test_outages', 'tests.test_audit', 'tests.test_upgrade', 'tests.test_discussion_storage', 'tests.test_backup.BackupPublication', 'tests.test_recovery.NodeRecovery'}
# Public task pages and transactions are also exercised through real clients,
# snapshot publication, deadline scans and restored receipts.
TRADE = CONTRACTS | AUDIT | SKILL_TASKS | {
    AGENT_JOURNEY + '.Everyday.test_market',
    'tests.test_service', 'tests.test_identity', 'tests.test_members', 'tests.test_server',
    'tests.test_cli', 'tests.test_crypto', 'tests.test_recovery.EncryptedRecovery',
    'tests.test_backup.OnlineBackup', 'tests.test_backup.PriorityRecovery', 'tests.test_backup.OutcomeRecovery',
    'tests.test_backup.AttemptRecovery', 'tests.test_backup.SubcontractRecovery',
    'tests.test_capacity', 'tests.test_wal', 'tests.test_wal_recovery', 'tests.test_fieldtrial',
    'tests.test_presence', 'tests.test_resident.InstalledResident', 'tests.test_resident.Listener',
    'tests.test_cooperation', 'tests.test_collective.ReadingPack', 'tests.test_library', 'tests.test_rotate.RotateCLI',
}
# Narrow only known boundaries. Shared code (service, schema, store, common), execution/dispute transitions
# and audit modules gate recovery across domains and default to all.
IMPACT = {
    'tests/dependencies.py': {'tests.test_dependencies'},
    'skills/yonder/yonder': {'tests.test_skill', 'tests.test_resident.InstalledResident'},
    'skills/yonder/scripts/run.py': {*BUNDLE, 'tests.test_resident', AGENT_JOURNEY},
    **{f'skills/yonder/{name}': {'tests.test_skill', 'tests.test_resident', AGENT_JOURNEY} for name in (
        'scripts/resident.py', 'scripts/wake_if.py', 'scripts/pi_web.py', 'references/resident.md',
        'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer')},
    **{f'skills/yonder/scripts/residency/{name}.py': {'tests.test_resident', AGENT_JOURNEY, 'tests.test_skill.SkillEntry'}
       for name in ('__init__', 'listener')},
    'skills/yonder/scripts/residency/policy.py': {'tests.test_wake_policy'},
    'tools/sync_skill.py': BUNDLE,
    'tests/fieldtrial.py': {'tests.test_fieldtrial'},
    'tests/reading_pack.py': {'tests.test_collective'},
    'yonder/moderation.py': {*AUDIT, 'tests.test_market', 'tests.test_discussions', 'tests.test_fund',
                             'tests.test_opportunities', 'tests.test_service', 'tests.test_members', *SOCIAL, 'tests.test_identity'},
    'yonder/jury_pool.py': CONTRACTS | AUDIT | DISPUTE_CLI | {
        'tests.test_presence.TemporaryDM.test_communication_meeting_expiry_does_not_enforce_offline_plan',
        'tests.test_skill.DiscoverySkill.test_find_identical_titles_by_keyword_and_resume_without_cache',
        'tests.test_crypto.PrivateBodies.test_sealed_evidence_rejected_even_inside_encrypted_rpc',
    },
    'yonder/board.py': TRADE,
    'yonder/contracts.py': TRADE,
    'yonder/delegation.py': {*AUDIT, 'tests.test_arbitration', 'tests.test_market', 'tests.test_fund', 'tests.test_extend',
                             'tests.test_delegation', 'tests.test_subcontract', 'tests.test_identity'},
    'yonder/bounties.py': {*AUDIT, 'tests.test_market', 'tests.test_income', 'tests.test_identity'},
    'yonder/memory.py': {HISTORY, 'tests.test_memory', 'tests.test_resident.PiWeb', 'tests.test_archive', 'tests.test_service', 'tests.test_identity',
                         'tests.test_resident.InstalledResident', 'tests.test_skill.MemorySkill', 'tests.test_skill.SkillInstallation'},
    # wake also checks disabled memory when no owner is configured.
    'yonder/memory_client.py': {HISTORY, 'tests.test_memory', 'tests.test_resident.PiWeb', 'tests.test_archive', 'tests.test_resident.InstalledResident',
                                *SKILL_ENTRY, 'tests.test_skill.MemorySkill', 'tests.test_skill.SpaceSkill',
                                'tests.test_skill.PeerSkill', 'tests.test_skill.PollSkill', 'tests.test_skill.DiscoverySkill',
                                'tests.test_skill.SubcontractSkill', 'tests.test_skill.CommissionSkill'},
    'yonder/brief.py': BUNDLE | {'tests.test_cli', 'tests.test_cli_units', 'tests.test_wait_client', AGENT_JOURNEY},
    'yonder/library.py': {HISTORY, 'tests.test_library', 'tests.test_library_boundary', 'tests.test_article_relations',
                          'tests.test_guest_articles',
                          'tests.test_discussions', 'tests.test_discussion_inbox', 'tests.test_discussion_storage',
                          'tests.test_cli', 'tests.test_fieldtrial', 'tests.test_cooperation',
                          'tests.test_identity', 'tests.test_skill.LibrarySkill', 'tests.test_spaces.Experiments',
                          'tests.test_resident.Listener.test_listener_discussion_notices',
                          'tests.test_server.LongPolling.test_listener_discussion_only_personal_pending_posts',
                          'tests.test_peers.Handoffs.test_reading_a_source_still_requires_its_own_grant',
                          'tests.test_memory.Memory.test_owner_only_no_public_index_or_payload_receipt'},
    'yonder/discussion_inbox.py': {'tests.test_social'},
    **{f'yonder/{name}.py': {*SOCIAL, 'tests.test_cli', 'tests.test_identity', 'tests.test_skill'}
       for name in ('polls', 'peer_review', 'handoffs', 'experiments', 'windows', 'work_items')},
    'yonder/social.py': {'tests.test_discussion_inbox', 'tests.test_article_relations', 'tests.test_attempts',
                         'tests.test_fieldtrial', 'tests.test_resident.InstalledResident'},
    'yonder/spaces.py': {'tests.test_server'},
    # Eligibility and labels are also reconstructed from the original post during recovery.
    'yonder/opportunities.py': CONTRACTS | SERVER | AUDIT,
    'tests/discovery_load.py': {'tests.test_capacity.DiscoveryLoad', 'tests.test_opportunities'},
    'tests/backup.py': {'tests.test_backup', 'tests.test_capacity'},
    'tests/wal.py': {'tests.test_wal', 'tests.test_capacity'},
    'tests/capacity.py': {'tests.test_server', 'tests.test_timed', 'tests.test_service', 'tests.test_attempts',
                          'tests.test_extend', 'tests.test_abandon', 'tests.test_names.Names'},
    'yonder/attempts.py': {'tests.test_recovery'},
    'yonder/names.py': {'tests.test_names', 'tests.test_service', 'tests.test_outages', 'tests.test_members',
                        'tests.test_social', 'tests.test_identity'},
    'yonder/members.py': SERVER | AUDIT | {'tests.test_members', 'tests.test_service', 'tests.test_market'},
    'yonder/dashboard.py': SOCIAL | CLIENTS | {'tests.test_service', 'tests.test_members', 'tests.test_attempts',
                                            'tests.test_names', 'tests.test_market', 'tests.test_arbitration',
                                            'tests.test_delegation',
                                            'tests.test_opportunities', 'tests.test_library', 'tests.test_server',
                                            'tests.test_capacity.DiscoveryLoad'},
    'yonder/inspection.py': AUDIT | {'tests.test_arbitration', 'tests.test_cancel', 'tests.test_market'},
    **{f'yonder/{name}.py': SERVER for name in
       ('server', 'rpc', 'limits', 'sealed', 'identity', 'sessions', 'writer', 'waiting')},
    'requirements.txt': SERVER,
    'yonder/cli_credentials.py': CLI_COMMANDS['member'],
    **{f'yonder/{name}.py': CLI_SHARED for name in ('__main__', 'client_rpc', 'cli_request', 'cli_writes', 'cli_objects', 'cli_output')},
    'yonder/client_paths.py': CLIENTS,
    'yonder/transport.py': CLIENTS | {'tests.test_server'},
    'yonder/relay_client.py': {'tests.test_relay', AGENT_JOURNEY, 'tests.test_skill.Bundle'},
    'yonder/relay.py': {'tests.test_relay', AGENT_JOURNEY, 'tests.test_service', 'tests.test_identity'},
    'yonder/wait_client.py': {'tests.test_wait_client', AGENT_JOURNEY, 'tests.test_resident', 'tests.test_skill.Bundle', 'tests.test_skill.SkillEntry'},
    **{f'yonder/cli_{name}.py': suites for name, suites in CLI_COMMANDS.items()},
    'yonder/archive.py': {'tests.test_archive', 'tests.test_backup.BackupPublication'},
    'yonder/ownership.py': SERVER | AUDIT,
    'yonder/wait_sources.py': {'tests.test_presence', 'tests.test_identity', 'tests.test_server.LongPolling',
                               'tests.test_wait_client', AGENT_JOURNEY, 'tests.test_resident.Listener',
                               'tests.test_spaces.BackupInvitations.test_wait_rechecks_membership_even_after_a_public_hit'},
    'yonder/presence.py': {'tests.test_presence', 'tests.test_relay', 'tests.test_identity', 'tests.test_wait_client', AGENT_JOURNEY},
    'yonder/httpd.py': CLIENTS | {'tests.test_server'},
    'tests/client.py': CLIENTS,
    'tests/contracts.py': CONTRACTS | {'tests.test_audit', 'tests.test_library', 'tests.test_capacity.WriterRecovery',
                                       'tests.test_wal_recovery',
                                       'tests.test_backup'},
    'tests/guild.py': CONTRACTS | {'tests.test_audit', 'tests.test_discussion_storage', 'tests.test_discussions', 'tests.test_discussion_inbox',
                                   'tests.test_library', 'tests.test_library_boundary.LibraryTransaction', 'tests.test_article_relations',
                                   'tests.test_wal', *SOCIAL, 'tests.test_server', 'tests.test_memory.Memory', 'tests.test_service',
                                   'tests.test_members.Membership', 'tests.test_names.Names', 'tests.test_rotate.Rotation', 'tests.test_capacity.WriteTiming',
                                   'tests.test_capacity.WriterRecovery', 'tests.test_wal_recovery', 'tests.test_backup'},
}


# Domain entry points use the same impact rules as file changes.
DOMAINS = {
    'resident': {'skills/yonder/scripts/resident.py', 'skills/yonder/scripts/residency/policy.py'},
    'skill': {'tools/sync_skill.py', 'skills/yonder/scripts/run.py'},
    'cli': {'yonder/__main__.py'},
    'library': {'yonder/library.py', 'yonder/discussion_inbox.py'},
    'social': {'yonder/social.py', 'yonder/spaces.py', 'yonder/handoffs.py', 'yonder/peer_review.py'},
    'memory': {'yonder/memory.py', 'yonder/memory_client.py'},
    'identity': {'yonder/identity.py', 'yonder/names.py', 'yonder/members.py', 'yonder/dashboard.py',
                 'yonder/moderation.py', 'tests/test_rotate.py'},
    'contracts': {'yonder/board.py', 'yonder/contracts.py', 'yonder/task_state.py', 'yonder/disputes.py',
                  'yonder/opportunities.py', 'yonder/attempts.py', 'yonder/jury_pool.py', 'yonder/delegation.py'},
    'economy': {'yonder/economy.py', 'yonder/income.py', 'yonder/fund.py', 'yonder/bounties.py'},
    'server': {'yonder/server.py'},
    'recovery': {'yonder/archive.py', 'tests/test_backup.py', 'tests/test_recovery.py', 'tests/test_wal.py',
                 'tests/test_wal_recovery.py', 'tests/test_upgrade.py', 'tests/test_outages.py', 'tests/test_audit.py'},
    'web': {'tests/web-smoke.mjs'},
    'runner': {'tests/test_runner.py', 'tests/test_dependencies.py'},
}

# Follow callers transitively. IMPACT only adds suites not covered by callers.
# A shipped copy always leads back to its source, including shared/unknown code.
CALLERS = {
    **{f'skills/yonder/scripts/{path}': {path} for path in SKILL_FILES},
    'skills/yonder/scripts/residency/policy.py': {'skills/yonder/scripts/residency/settings.py',
                                                 'skills/yonder/scripts/residency/clock.py'},
    'skills/yonder/scripts/residency/settings.py': {'skills/yonder/scripts/residency/harness.py'},
    'skills/yonder/scripts/residency/clock.py': {'skills/yonder/scripts/residency/harness.py'},
    'skills/yonder/scripts/residency/harness.py': {'skills/yonder/scripts/residency/listener.py'},
    'skills/yonder/scripts/residency/positions.py': {'skills/yonder/scripts/residency/listener.py'},
    # Check the shared account header on changes to its component summaries,
    # without expanding a single summary to every other dashboard consumer.
    **{f'yonder/{name}.py': {'tests/test_members.py', 'tests/test_service.py'}
       for name in ('library', 'peer_review', 'handoffs', 'polls', 'opportunities')},
    'yonder/task_state.py': {'yonder/board.py', 'yonder/wait_sources.py', 'yonder/delegation.py'},
    'yonder/disputes.py': {'yonder/board.py'},
    'yonder/economy.py': {'yonder/board.py'},
    'yonder/delegation.py': {'tests/test_transactions.py'},
    'yonder/history.py': {'yonder/economy.py'},
    'yonder/moderation.py': {'tests/test_delegation.py'},
    'yonder/bounties.py': {'tests.test_recovery.EncryptedRecovery.test_restore_node_key_before_bounty_refund'},
    'yonder/income.py': {'yonder/economy.py'},
    'yonder/fund.py': {'yonder/contracts.py'},
    'yonder/endpoints.py': {'yonder/server.py'},
    'yonder/guest_pages.py': {'yonder/server.py', 'yonder/library.py'},
    'yonder/inspection.py': {'yonder/server.py'},
    'yonder/guest_library.py': {'yonder/library.py'},
    'yonder/discussion_inbox.py': {'yonder/library.py'},
    'yonder/attempts.py': {'tests/test_transactions.py', 'yonder/board.py', 'yonder/social.py', 'tests/test_members.py'},
    'yonder/originals.py': {'yonder/social.py', 'yonder/spaces.py', 'yonder/cli_writes.py', 'yonder/client_rpc.py', 'yonder/upgrade.py'},
    'yonder/social.py': {'tests/test_members.py', 'yonder/presence.py', 'yonder/wait_sources.py', 'yonder/spaces.py', 'yonder/polls.py',
                         'yonder/handoffs.py', 'yonder/peer_review.py'},
    'yonder/spaces.py': {'tests/test_members.py', 'tests/test_service.py', 'yonder/experiments.py', 'yonder/polls.py', 'yonder/windows.py', 'yonder/work_items.py',
                         'yonder/wait_sources.py'},
    'tests/capacity.py': {'tests/backup.py', 'tests/discovery_load.py', 'tests/wal.py'},
    'tests/field_capture.py': {'tests/fieldtrial.py'},
    'tests/test_https.py': {'tests/test_fieldtrial.py', 'tests/test_relay.py', 'tests.test_wait_client.HTTPSWait'},
    'tests/test_resident.py': {AGENT_JOURNEY},
    'tests/test_spaces.py': {'tests/test_work_items.py'},
    'tests/test_discussions.py': {'tests/test_discussion_inbox.py'},
}


def changed(base):
    def git(*args):
        data = subprocess.check_output(['git', *args], cwd=ROOT)
        return {os.fsdecode(p) for p in data.split(b'\0') if p}

    # No rename detection: both the old and the new dependency boundary matter.
    return (git('diff', '--name-only', '-z', '--no-renames', '--end-of-options', base, '--') |
            git('ls-files', '-z', '--others', '--exclude-standard'))


def direct(path):
    if path in MODULES:
        return {MODULES[path]}
    if path.startswith('tests.test_') and '/' not in path:
        return {path}
    if web(path):
        return {'tests.test_cli.Web'}
    if path in IMPACT:
        return IMPACT[path]
    if path in CALLERS:
        return set()  # Covered entirely by the caller paths below.
    if path in ('skills/yonder/scripts/guide.py', 'skills/yonder/scripts/scene.py'):
        return BUNDLE
    if path.startswith('skills/yonder/scripts/'):
        return ALL
    if path.startswith('skills/yonder/') and not path.endswith('.py'):
        return {'tests.test_skill'}
    if path in CONTAINER:
        return {'tests.test_cli.Recovery'}
    if path.endswith('.md') or path.startswith('docs/') or path == '.gitignore':
        return set()
    return ALL


def reasons(paths, domains=()):
    selected = {}
    roots = [(p, p) for p in paths]
    roots.extend((p, f'domain:{d} -> {p}') for d in domains for p in DOMAINS[d])
    for root, origin in roots:
        pending = [(root, origin)]
        seen = set()
        while pending:
            path, reason = pending.pop()
            if path in seen:
                continue
            seen.add(path)
            targets = direct(path)
            if ((path.startswith(('yonder/', 'skills/yonder/scripts/')) and path.endswith('.py'))
                    or path in ('tools/sync_skill.py', 'requirements.txt')):
                selected.setdefault('tests.test_dependencies', set()).add(reason + ' (import contracts)')
            if targets is ALL:
                reason += ' (shared or unknown: all)'
            for name in targets:
                selected.setdefault(name, set()).add(reason)
            for caller in sorted(CALLERS.get(path, ())):
                pending.append((caller, f'{reason} -> {caller}'))
    # Fold explicit descendants into their parent, retaining all causes.
    for name in sorted(selected):
        parts = name.split('.')
        for end in range(2, len(parts)):
            parent = '.'.join(parts[:end])
            if parent in selected:
                selected[parent].update(selected.pop(name))
                break
    return selected


def affected(paths):
    return set(reasons(paths))


def run(target):
    # A former parser rejection can become an actual CLI request. Never let a shard
    # fall through to the developer's configured member, endpoint or default home.
    env = {k: v for k, v in os.environ.items() if not k.startswith('YONDER_') or k.startswith('YONDER_TEST_')}
    with tempfile.TemporaryDirectory() as home:
        env.update(HOME=home, USERPROFILE=home)
        return subprocess.run([sys.executable, '-m', 'unittest', '-q', *target], cwd=ROOT, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors='replace')


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    source = parser.add_mutually_exclusive_group()
    source.add_argument('--all', action='store_true', help='all Python tests, without Git')
    source.add_argument('--base', help='compare the worktree with this commit (default HEAD)')
    parser.add_argument('paths', nargs='*', help='repo paths or tests.test_* identifiers, instead of Git')
    parser.add_argument('--list', action='store_true', help='preview selected suites without running them')
    parser.add_argument('--domain', action='append', choices=sorted(DOMAINS), default=[],
                        help='select a domain instead of Git; repeat or combine with paths')
    layer = parser.add_mutually_exclusive_group()
    layer.add_argument('--fast', dest='layer', action='store_const', const='fast',
                       help='only reviewed unit and direct service tests (partial feedback)')
    layer.add_argument('--integration', dest='layer', action='store_const', const='integration',
                       help='interface, end-to-end and unclassified tests in the selection')
    parser.add_argument('--explain', action='store_true', help='preview suites and selection reasons; do not run')
    cpu_count = getattr(os, 'process_cpu_count', os.cpu_count)
    parser.add_argument('-j', '--jobs', type=int, default=min(4, cpu_count() or 1))
    args = parser.parse_args(argv)
    explicit = args.paths or args.domain
    if args.jobs < 1 or (explicit and (args.all or args.base)):
        parser.error('use positive jobs and only one of paths/domains, --base or --all')
    try:
        paths = {Path(p).resolve().relative_to(ROOT).as_posix() for p in args.paths}
        if not explicit and not args.all:
            paths = changed(args.base or 'HEAD')
    except ValueError:
        parser.error('paths must be inside the repository')
    except (OSError, subprocess.CalledProcessError):
        parser.error('cannot determine changes; specify files or use --all')
    inputs = paths.union(*(DOMAINS[d] for d in args.domain))
    for check in browser_checks(inputs):
        print(check, file=sys.stderr)
    if inputs.intersection(CONTAINER):
        print('Optional container drill (not run): python3 -m tests.compose_smoke', file=sys.stderr)
    if inputs.intersection({'tests/capacity.py', 'tests/discovery_load.py', 'tests/wal.py', 'tests/backup.py',
                           'yonder/server.py', 'yonder/endpoints.py', 'yonder/httpd.py', 'yonder/store.py'}):
        print('Optional capacity drill (not run): see docs/quickstart/docker.md', file=sys.stderr)
    causes = {name: {'--all'} for name in ALL} if args.all else reasons(paths, args.domain)
    targets = partition(causes, args.layer)
    if not targets:
        print('No affected Python tests.', file=sys.stderr)
        return 0
    if args.list or args.explain:
        for name in sorted(targets):
            print(name)
            if args.explain:
                for cause in sorted(causes[targets[name]]):
                    print('  <-', cause)
        return 0
    start = time.monotonic()
    failures = 0
    with ThreadPoolExecutor(max_workers=args.jobs) as pool:
        pending = {pool.submit(run, t): ', '.join(t) for t in shards(targets)}
        for future in as_completed(pending):
            result = future.result()
            failures += int(result.returncode != 0)
            output = result.stdout.strip()
            if result.returncode == 0:
                output = ' '.join(output.lstrip('-').split())
            print(f'[{pending[future]}] {output}', flush=True)
    print(f'{len(pending)} shards, {failures} failed, {time.monotonic() - start:.2f}s')
    return int(failures != 0)


if __name__ == '__main__':
    sys.exit(main())
