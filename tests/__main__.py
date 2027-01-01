"""Run affected unittest suites in parallel. See python3 -m tests -h."""

import argparse
from collections import defaultdict, deque
from concurrent.futures import ThreadPoolExecutor, as_completed
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time

from tests import ROOT
from tests.dependencies import GROUP, HABITAT, SCRIPTS, callers
from tests.plan import partition, shards
from tests.web.browser import browser_checks, web

MODULES = {p.relative_to(ROOT).as_posix(): '.'.join(p.relative_to(ROOT).with_suffix('').parts)
           for p in (ROOT / 'tests').rglob('test*.py')}
ALL = set(MODULES.values())
CONTAINER = {'Dockerfile', '.dockerignore', 'compose.yaml', 'requirements.docker.lock', 'tests/integration/compose_smoke.py'}
GENERATED = 'tests.integration.test_openapi.Contract'

# Cross-process launches and installed assets have no import edge. Point to
# the launching test, not its dependents (e.g. other users of ResidentCase).
LAUNCHERS = {
    **{f'{SCRIPTS}/cq/{name}': {f'{SCRIPTS}/client/cq_native.py'} for name in ('cq.c', 'cq.h', 'Makefile')},
    **{f'{SCRIPTS}/{name}': {'tests/skills/habitat/test_doorstep.py'}
       for name in ('future.py', 'host.py', 'client/doorstep.py', 'client/cli_forms.py', 'client/__main__.py')},
    f'{SCRIPTS}/run.py': {'tests/skills/habitat/test_resident.py', 'tests/skills/yonder/test_wait_client.py',
                          'tests/skills/yonder/test_cli_writes.py', 'tests/skills/yonder/test_entry.py'},
    **{f'bridge/{name}': {'tests/bridge/test_calculator.py'} for name in (
        '__main__.py', 'requirements.txt', 'Dockerfile', '.dockerignore')},
    'bridge/generate_api.py': {'tests/integration/test_openapi.py'},
    'bridge/api.py': {'tests/integration/test_openapi.py'},
    **{f'skills/habitat/{name}': {'tests/skills/habitat/test_resident.py', 'tests/skills/habitat/test_habitat.py'}
       for name in ('habitat', 'scripts/run.py', 'scripts/dispatch.py', 'references/resident.md',
                    'assets/systemd/habitat@.service', 'assets/systemd/habitat@.timer')},
}

# Changes to shared state, rights, money or recovery need checks beyond
# today's importers. Reuse the architectural classifications, not caller lists.
CRITICAL = {'storage', 'kernel', 'membership', 'commons', 'economy',
            'audit', 'lifecycle', 'credentials', 'protocol'}


def server_modules(*groups):
    return {f'yonder/{name}.py' for name, group in GROUP.items() if group in groups}


# Domain entry points use the same impact rules as file changes.
DOMAINS = {
    'bridge': {'tests/bridge', 'bridge/generate_api.py'},
    'resident': {f'{HABITAT}/run.py', f'{HABITAT}/residency/policy.py'},
    'skill': {f'{SCRIPTS}/run.py', f'{SCRIPTS}/client/__main__.py'},
    'cli': {f'{SCRIPTS}/client/__main__.py'},
    'library': server_modules('library'),
    'social': {*server_modules('social'), 'yonder/spaces.py'},
    'memory': {'yonder/memory.py', f'{SCRIPTS}/client/memory_client.py'},
    'identity': {'yonder/identity.py', 'yonder/dashboard.py', *server_modules('membership')},
    'commons': server_modules('commons'),
    'economy': server_modules('economy'),
    'server': {'yonder/server.py'},
    'restart': {'tests/integration/test_restart.py', 'tests/api/test_wal_recovery.py'},
    'web': {'tests/web/smoke.mjs'},
    'runner': {'tests/dependencies.py', 'tests.web.test_dependencies', 'tests.api.test_openapi.Contract', GENERATED},
}


def changed(base):
    def git(*args):
        data = subprocess.check_output(['git', *args], cwd=ROOT)
        return {os.fsdecode(p) for p in data.split(b'\0') if p}

    # No rename detection: both the old and the new dependency boundary matter.
    return (git('diff', '--name-only', '-z', '--no-renames', '--end-of-options', base, '--') |
            git('ls-files', '-z', '--others', '--exclude-standard'))


def selection(root, origin, reverse):
    if root.startswith('tests.') and '.test_' in root and '/' not in root:
        return {root: origin}
    if root in ('tests/skills', 'tests/skills/yonder', 'tests/skills/habitat',
                'tests/api', 'tests/bridge', 'tests/web', 'tests/integration'):
        return {module: origin for path, module in MODULES.items() if path.startswith(root + '/')}
    if root in CONTAINER:
        return {'tests.skills.yonder.test_cli.Restart': origin + ' (container)'}
    if root == 'skills/yonder/yonder':
        return {'tests.skills.habitat.test_resident.InstalledResident': origin}
    if root.startswith(SCRIPTS + '/stdlib/') and root.endswith('.ydr'):
        return {'tests.skills.yonder.test_business': origin + ' (resident source)',
                'tests.api.test_genesis': origin + ' (initial work)'}
    if root == 'skills/generate_api.py':
        return {GENERATED: origin, 'tests.skills.yonder.test_dependencies': origin}
    if root not in LAUNCHERS and (root.endswith('.md') or root.startswith('docs/') or root == '.gitignore'):
        return {}

    # Breadth first: one shortest witness per suite and input, even through
    # cycles, diamonds and tests that import other test modules.
    found = {}
    if web(root) and root not in MODULES:
        for name in ('tests.integration.test_http', 'tests.web.test_dependencies', GENERATED):
            found[name] = origin + ' (web)'
    pending = deque([(root, origin)])
    seen = {root}
    while pending:
        path, reason = pending.popleft()
        if path in MODULES:
            found[MODULES[path]] = reason
        for callers_of_path, label in ((reverse, ''), (LAUNCHERS, '(launch) ')):
            for caller in sorted(callers_of_path.get(path, ())):
                if caller not in seen:
                    seen.add(caller)
                    pending.append((caller, f'{reason} -> {label}{caller}'))

    # A static scan alone is not evidence of runtime coverage. In particular,
    # the worktree cannot tell us the former callers of a deleted module.
    if root.endswith('.py') and root.startswith(('tests/', 'yonder/', SCRIPTS + '/', HABITAT + '/')) and root not in reverse:
        return {name: origin + ' (missing module, original callers unknown: all)' for name in ALL}
    if not found:
        return {name: origin + ' (shared or unknown: all)' for name in ALL}
    if root.startswith('yonder/'):
        found['tests.api.test_dependencies'] = origin + ' (server import contract)'
    elif root.startswith((SCRIPTS + '/', HABITAT + '/')):
        skill = root.split('/')[1]
        found[f'tests.skills.{skill}.test_dependencies'] = origin + ' (Skill import contract)'
        if root == f'{SCRIPTS}/client/api_generated.py':
            found[GENERATED] = origin + ' (generated protocol)'
    if (root in {'yonder/service.py', 'yonder/access.py', 'tests/__main__.py', 'tests/plan.py'} or
            root.startswith('yonder/') and GROUP.get(Path(root).stem) in CRITICAL):
        for name in ALL:
            found.setdefault(name, origin + ' (critical boundary: all)')
    return found


def reasons(paths, domains=()):
    selected = defaultdict(set)
    roots = [(p, p) for p in paths]
    roots.extend((p, f'domain:{d} -> {p}') for d in domains for p in DOMAINS[d])
    if not roots:
        return {}
    reverse = {}
    # Explicit unittest names and area runs must work even if an unrelated
    # distribution is absent or broken.
    if any(root.endswith('.py') or root in LAUNCHERS for root, _ in roots):
        try:
            reverse = callers(ROOT)
        except (OSError, SyntaxError, ImportError, ValueError) as exc:
            return {name: {f'{origin} (cannot resolve imports: {exc}; all)' for _, origin in roots} for name in ALL}
    for root, origin in roots:
        for name, reason in selection(root, origin, reverse).items():
            selected[name].add(reason)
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
