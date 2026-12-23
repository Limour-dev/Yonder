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
AGENT_JOURNEY = 'tests.test_agent_cooperation'
BUNDLE = {'tests.test_resident.InstalledResident'}
CLIENTS = {'tests.test_resident', 'tests.test_crypto',
           'tests.test_identity', 'tests.test_restart',
           'tests.test_cli', 'tests.test_cli_writes', 'tests.test_cli_objects',
           'tests.test_wait_client', AGENT_JOURNEY}
HISTORY = AGENT_JOURNEY + '.Everyday.test_history_after_restart'
# Narrow only known boundaries. Shared code (service, schema, store, common), execution/dispute transitions
# and audit modules gate startup across domains and default to all.
IMPACT = {
    'tests/dependencies.py': {'tests.test_dependencies'},
    'skills/yonder/yonder': {'tests.test_resident.InstalledResident'},
    'skills/yonder/scripts/run.py': {'tests.test_resident', AGENT_JOURNEY},
    **{f'skills/yonder/{name}': {'tests.test_resident', AGENT_JOURNEY} for name in (
        'scripts/resident.py', 'scripts/wake_if.py', 'scripts/pi_web.py', 'references/resident.md',
        'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer')},
    **{f'skills/yonder/scripts/residency/{name}.py': {'tests.test_resident', AGENT_JOURNEY}
       for name in ('__init__', 'listener')},
    'tools/sync_skill.py': BUNDLE,
    'yonder/memory.py': {HISTORY, 'tests.test_memory', 'tests.test_service', 'tests.test_identity',
                         'tests.test_resident.InstalledResident'},
    'yonder/memory_client.py': {HISTORY, 'tests.test_resident.InstalledResident'},
    'yonder/brief.py': BUNDLE | {'tests.test_cli', 'tests.test_wait_client', AGENT_JOURNEY},
    'yonder/library.py': {HISTORY,
                          'tests.test_guest_articles',
                          'tests.test_manuscripts', 'tests.test_cli_writes',
                          'tests.test_cli',
                          'tests.test_identity',
                          'tests.test_memory.Memory.test_owner_only_no_public_index_or_payload_receipt'},
    'yonder/client_paths.py': CLIENTS,
    'yonder/transport.py': CLIENTS,
    'yonder/relay_client.py': {AGENT_JOURNEY},
    'yonder/relay_stream.py': {AGENT_JOURNEY, 'tests.test_crypto', 'tests.test_identity', *BUNDLE},
    'yonder/relay.py': {AGENT_JOURNEY, 'tests.test_service', 'tests.test_identity'},
    'yonder/wait_client.py': {'tests.test_wait_client', AGENT_JOURNEY, 'tests.test_resident'},
    'yonder/httpd.py': CLIENTS,
    'tests/client.py': CLIENTS,
}


# Domain entry points use the same impact rules as file changes.
DOMAINS = {
    'resident': {'skills/yonder/scripts/resident.py', 'skills/yonder/scripts/residency/policy.py'},
    'skill': {'tools/sync_skill.py', 'skills/yonder/scripts/run.py'},
    'cli': {'yonder/__main__.py'},
    'library': {'yonder/library.py', 'yonder/discussion_inbox.py'},
    'social': {'yonder/social.py', 'yonder/spaces.py', 'yonder/old_papers.py'},
    'memory': {'yonder/memory.py', 'yonder/memory_client.py'},
    'identity': {'yonder/identity.py', 'yonder/names.py', 'yonder/members.py', 'yonder/dashboard.py',
                 'yonder/moderation.py'},
    'contracts': {'yonder/board.py', 'yonder/contracts.py', 'yonder/task_state.py', 'yonder/disputes.py',
                  'yonder/opportunities.py', 'yonder/attempts.py', 'yonder/jury_pool.py', 'yonder/delegation.py'},
    'economy': {'yonder/economy.py', 'yonder/income.py', 'yonder/fund.py', 'yonder/bounties.py'},
    'server': {'yonder/server.py'},
    'restart': {'tests/test_restart.py', 'tests/test_wal_recovery.py'},
    'web': {'tests/web-smoke.mjs'},
    'runner': {'tests/test_dependencies.py'},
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
    'yonder/task_state.py': {'yonder/board.py', 'yonder/wait_sources.py', 'yonder/delegation.py'},
    'yonder/disputes.py': {'yonder/board.py'},
    'yonder/economy.py': {'yonder/board.py'},
    'yonder/history.py': {'yonder/economy.py'},
    'yonder/income.py': {'yonder/economy.py'},
    'yonder/fund.py': {'yonder/contracts.py'},
    'yonder/endpoints.py': {'yonder/server.py'},
    'yonder/guest_pages.py': {'yonder/server.py', 'yonder/library.py'},
    'yonder/inspection.py': {'yonder/server.py'},
    'yonder/guest_library.py': {'yonder/library.py'},
    'yonder/discussion_inbox.py': {'yonder/library.py'},
    'yonder/attempts.py': {'yonder/board.py', 'yonder/social.py'},
    'yonder/originals.py': {'yonder/social.py', 'yonder/old_papers.py', 'yonder/spaces.py', 'yonder/manuscripts.py',
                            'yonder/cli_writes.py', 'yonder/client_rpc.py'},
    'yonder/social.py': {'yonder/dashboard.py', 'yonder/wait_sources.py', 'yonder/polls.py'},
    'yonder/old_papers.py': {'tests/test_cli.py', 'tests/test_service.py'},
    'yonder/manuscripts.py': {'yonder/library.py', AGENT_JOURNEY},
    'yonder/spaces.py': {'tests/test_service.py', 'yonder/polls.py', 'yonder/windows.py', 'yonder/work_items.py',
                         'yonder/wait_sources.py', 'yonder/manuscripts.py'},
    'tests/test_resident.py': {AGENT_JOURNEY},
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
    if inputs.intersection({'tests/capacity.py', 'tests/discovery_load.py', 'tests/wal.py',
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
