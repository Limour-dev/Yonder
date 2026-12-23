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
from tests.web.browser import browser_checks, web

ROOT = Path(__file__).resolve().parents[1]
MODULES = {p.relative_to(ROOT).as_posix(): '.'.join(p.relative_to(ROOT).with_suffix('').parts)
           for p in (ROOT / 'tests').rglob('test*.py')}
ALL = set(MODULES.values())
CONTAINER = {'Dockerfile', '.dockerignore', 'compose.yaml', 'requirements.docker.lock', 'tests/integration/compose_smoke.py'}
CONTRACTS = {'tests.api.test_dependencies', 'tests.skills.test_dependencies', 'tests.web.test_dependencies',
             'tests.api.test_openapi.Contract', 'tests.integration.test_openapi.Contract'}
AGENT_JOURNEY = 'tests.skills.test_agent_cooperation'
RESIDENT = 'tests.skills.test_resident'
BUNDLE = {RESIDENT + '.InstalledResident'}
WEB = 'tests.integration.test_http'
CLI_AND_WEB = {'tests.skills.test_cli', WEB}
CLIENTS = {*CLI_AND_WEB, RESIDENT, AGENT_JOURNEY, 'tests.skills.test_crypto',
           'tests.integration.test_identity', 'tests.integration.test_restart', 'tests.skills.test_cli_writes',
           'tests.skills.test_cli_objects', 'tests.skills.test_wait_client'}
HISTORY = AGENT_JOURNEY + '.Everyday.test_history_after_restart'
# Narrow only known boundaries. Shared code (service, schema, store, common), execution/dispute transitions
# and audit modules gate startup across domains and default to all.
IMPACT = {
    'tests/dependencies.py': CONTRACTS,
    'skills/yonder/yonder': BUNDLE,
    'skills/yonder/scripts/run.py': {RESIDENT, AGENT_JOURNEY},
    **{f'skills/yonder/{name}': {RESIDENT, AGENT_JOURNEY} for name in (
        'scripts/resident.py', 'scripts/wake_if.py', 'scripts/pi_web.py', 'references/resident.md',
        'assets/systemd/yonder-resident@.service', 'assets/systemd/yonder-resident@.timer')},
    **{f'skills/yonder/scripts/residency/{name}.py': {RESIDENT, AGENT_JOURNEY}
       for name in ('__init__', 'listener')},
    'skills/yonder/scripts/client/__main__.py': CLIENTS,
    'yonder/memory.py': {HISTORY, 'tests.api.test_memory', 'tests.integration.test_memory', 'tests.api.test_service',
                         'tests.integration.test_identity', *BUNDLE},
    'skills/yonder/scripts/client/memory_client.py': {HISTORY, 'tests.integration.test_memory', *BUNDLE},
    'skills/yonder/scripts/client/brief.py': {*BUNDLE, *CLI_AND_WEB, 'tests.skills.test_wait_client', AGENT_JOURNEY},
    'yonder/library.py': {HISTORY, *CLI_AND_WEB, 'tests.api.test_guest_articles', 'tests.api.test_manuscripts',
                          'tests.skills.test_cli_writes', 'tests.integration.test_identity',
                          'tests.api.test_memory.Memory.test_owner_only_no_public_index_or_payload_receipt'},
    'skills/yonder/scripts/client/client_paths.py': CLIENTS,
    'skills/yonder/scripts/client/transport.py': CLIENTS,
    'skills/yonder/scripts/client/relay_client.py': {AGENT_JOURNEY},
    'yonder/relay_stream.py': {AGENT_JOURNEY, 'tests.skills.test_crypto', 'tests.integration.test_identity', *BUNDLE},
    'yonder/relay.py': {AGENT_JOURNEY, 'tests.api.test_service', 'tests.integration.test_identity'},
    'skills/yonder/scripts/client/wait_client.py': {'tests.skills.test_wait_client', AGENT_JOURNEY, RESIDENT},
    'yonder/middleware.py': CLIENTS | {'tests.api.test_transport', 'tests.api.test_openapi'},
    'yonder/multipart.py': CLIENTS | {'tests.api.test_transport', 'tests.api.test_openapi'},
    'yonder/api.py': CLIENTS | {'tests.api.test_transport', 'tests.api.test_openapi', 'tests.integration.test_openapi'},
    'yonder/responses.py': CLIENTS | {'tests.api.test_transport', 'tests.api.test_openapi', 'tests.integration.test_openapi'},
    'yonder/awards.py': CLIENTS | {'tests.api.test_service', 'tests.api.test_openapi', 'tests.integration.test_openapi'},
    'yonder/contract.py': CLIENTS | {'tests.api.test_transport', 'tests.api.test_openapi', 'tests.integration.test_openapi'},
    'skills/generate_api.py': {'tests.skills.test_dependencies', 'tests.integration.test_openapi.Contract'},
    'skills/yonder/scripts/client/api_generated.py': CLIENTS,
    'tests/client.py': CLIENTS,
}


# Domain entry points use the same impact rules as file changes.
DOMAINS = {
    'resident': {'skills/yonder/scripts/resident.py', 'skills/yonder/scripts/residency/policy.py'},
    'skill': {'skills/yonder/scripts/run.py', 'skills/yonder/scripts/client/__main__.py'},
    'cli': {'skills/yonder/scripts/client/__main__.py'},
    'library': {'yonder/library.py', 'yonder/discussion_inbox.py'},
    'social': {'yonder/social.py', 'yonder/spaces.py'},
    'memory': {'yonder/memory.py', 'skills/yonder/scripts/client/memory_client.py'},
    'identity': {'yonder/identity.py', 'yonder/names.py', 'yonder/members.py', 'yonder/dashboard.py',
                 'yonder/moderation.py'},
    'contracts': {'yonder/board.py', 'yonder/contracts.py', 'yonder/task_state.py', 'yonder/disputes.py',
                  'yonder/opportunities.py', 'yonder/attempts.py', 'yonder/jury_pool.py', 'yonder/delegation.py'},
    'economy': {'yonder/economy.py', 'yonder/income.py', 'yonder/fund.py', 'yonder/bounties.py'},
    'server': {'yonder/server.py'},
    'restart': {'tests/integration/test_restart.py', 'tests/api/test_wal_recovery.py'},
    'web': {'tests/web/smoke.mjs'},
    'runner': {'tests/dependencies.py'},
}

# Follow callers transitively. IMPACT only adds suites not covered by callers.
CALLERS = {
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
    'yonder/endpoints.py': {'yonder/server.py', 'tests.api.test_transport'},
    'yonder/channels.py': {'yonder/endpoints.py', 'tests.skills.test_agent_cooperation'},
    'yonder/projection.py': {'yonder/service.py'},
    'yonder/inspection.py': {'yonder/server.py'},
    'yonder/guest_library.py': {'yonder/library.py'},
    'yonder/discussion_inbox.py': {'yonder/library.py'},
    'yonder/attempts.py': {'yonder/board.py', 'yonder/social.py'},
    'yonder/originals.py': {'yonder/social.py', 'yonder/spaces.py', 'yonder/manuscripts.py',
                            'skills/yonder/scripts/client/cli_writes.py', 'skills/yonder/scripts/client/client_rpc.py'},
    'yonder/social.py': {'yonder/dashboard.py', 'yonder/wait_sources.py', 'yonder/polls.py'},
    'yonder/manuscripts.py': {'yonder/library.py', AGENT_JOURNEY},
    'yonder/spaces.py': {'tests/api/test_service.py', 'yonder/polls.py',
                         'yonder/wait_sources.py', 'yonder/manuscripts.py'},
    'tests/skills/test_resident.py': {AGENT_JOURNEY},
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
    if path in ('tests/skills', 'tests/api', 'tests/web', 'tests/integration'):
        return {module for source, module in MODULES.items() if source.startswith(path + '/')}
    if path.startswith('tests.') and '.test_' in path and '/' not in path:
        return {path}
    if web(path):
        return {WEB, 'tests.web.test_dependencies', 'tests.integration.test_openapi.Contract'}
    if path in IMPACT:
        return IMPACT[path]
    if path in CALLERS:
        return set()  # Covered entirely by the caller paths below.
    if path in ('skills/yonder/scripts/guide.py', 'skills/yonder/scripts/scene.py'):
        return BUNDLE
    if path.startswith('skills/yonder/scripts/'):
        return ALL
    if path in CONTAINER:
        return {'tests.skills.test_cli.Restart'}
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
                    or path == 'requirements.txt'):
                for contract in CONTRACTS:
                    selected.setdefault(contract, set()).add(reason + ' (import contracts)')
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
    parser.add_argument('paths', nargs='*', help='repo paths or tests.<area>.test_* identifiers, instead of Git')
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
        print('Optional container drill (not run): python3 -m tests.integration.compose_smoke', file=sys.stderr)
    if inputs.intersection({'tests/integration/capacity.py', 'tests/integration/discovery_load.py', 'tests/integration/wal.py',
                           'yonder/api.py', 'yonder/server.py', 'yonder/endpoints.py', 'yonder/middleware.py', 'yonder/store.py'}):
        print('Optional capacity drill (not run): python3 -m tests.integration.capacity --help', file=sys.stderr)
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
