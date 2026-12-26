"""Static import contracts and test impact. Never import the application to inspect it."""

import ast
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name

from tests import ROOT


# Modules in a group may use each other's public names. Other edges must go
# down to a shared layer or through one of the named ports below.
GROUPS = {
    'protocol': 'common secret_files api_generated',
    'credentials': 'identity client_paths sealed rpc relay_stream',
    'transport': 'transport client_rpc',
    'presentation': 'cli_output brief addresses',
    'commands': 'desk cli_tasks cli_member cli_pages cli_social cli_request cli_writes cli_objects cli_credentials memory_client',
    'client': '__main__ wait_client relay_client',
    'storage': 'store mailbox transaction codes outages originals parameters',
    'kernel': 'kernel',
    'membership': 'members names moderation',
    'library': 'library discussion_inbox guest_library',
    'memory': 'memory',
    'social': 'social correspondence rooms inbox profiles',
    'cooperation': 'spaces manuscripts polls',
    'realtime': 'relay wait_sources',
    'tasks': 'contracts board opportunities attempts statements task_state delegation transitions',
    'cases': 'arbitration disputes cases jury_pool',
    'economy': 'economy income history fund bounties',
    'settlement': 'settlement',
    'dashboard': 'dashboard',
    'assembly': 'access domains service validation projection contract awards responses sessions',
    'audit': 'audit audit_checks audit_disputes audit_eligibility audit_execution audit_restrictions',
    'lifecycle': 'genesis ownership inspection',
    'node': 'server api endpoints channels middleware multipart limits waiting writer',
}
GROUP = {name: group for group, names in GROUPS.items() for name in names.split()}
BUSINESS = {'membership', 'library', 'memory', 'social', 'cooperation', 'realtime', 'tasks', 'cases',
            'economy', 'settlement', 'dashboard'}
LOWER = {
    'transport': {'credentials'}, 'commands': {'credentials', 'presentation'},
    'client': {'commands', 'presentation', 'credentials', 'transport'},
    **{group: {'storage'} for group in BUSINESS | {'kernel', 'audit'}},
    'assembly': {'storage', 'kernel', 'credentials'},
    'lifecycle': {'storage', 'credentials', 'audit'},
    'node': {'storage', 'credentials', 'assembly', 'lifecycle'},
}

# Explicit callers, not a list of entire domains allowed to import one another.
PORTS = {
    'contract': {'wait_sources': 'TASK_STATES', 'spaces': 'BACKUP_SECONDS', 'moderation': 'DUTIES SCOPES'},
    'access': {'members': 'register', 'moderation': 'REQUIRED officer enforce'},
    'service': {'dashboard': 'account'},
    'domains': {'members': 'mutate_authenticated', 'opportunities': 'validate',
                'wait_sources': 'progress transient', 'relay': 'transient validate'},
    'endpoints': {'kernel': 'Call'},
    'waiting': {'wait_sources': 'interests'},
    'server': {'relay': 'Relays', 'transitions': 'expire_due', 'guest_library': 'guest_query'},
    'library': {'manuscripts': 'source_rows visible_sources require DERIVED VISIBLE'},
    'dashboard': {
        'board': 'task_page',
        'names': 'identity TERM PRIORITY', 'moderation': 'DUTIES officer',
        'arbitration': 'pending_count first_pending APPEAL_SECONDS', 'task_state': 'periods windows',
        'delegation': 'first_pending', 'bounties': 'first_pending',
        'attempts': 'has_accepted_task review_counts worker_counts review_windows dispute_windows',
        'polls': 'pending_count first_pending', 'spaces': 'pending_count first_pending',
        'opportunities': 'alerts work_summary',
        'inbox': 'preview dm_context dm_summary',
    },
    'relay': {'moderation': 'enforce'},
    'wait_sources': {'rooms': 'membership dm_peer', 'inbox': 'deliveries dm_summary notice snapshot',
                     'social': 'round_state', 'correspondence': 'blocked require_open',
                     'spaces': 'current locate', 'task_state': 'TASK_STATES visible_task'},
    'polls': {'rooms': 'membership'},
    'social': {'attempts': 'cooperation'},
    'profiles': {'attempts': 'closed_counts'},
    'board': {'names': 'display', 'arbitration': 'details', 'disputes': 'dispute_details',
              'economy': 'sponsorship_open', 'jury_pool': 'sufficient'},
    'contracts': {'fund': 'authorize', 'jury_pool': 'sufficient', 'arbitration': 'rules',
                  'settlement': 'cancel_task license_beneficiary next_open_version'},
    'delegation': {'moderation': 'enforce', 'jury_pool': 'judging_tree'},
    'opportunities': {'moderation': 'restricted', 'jury_pool': 'judging_tree'},
    'transitions': {'bounties': 'due expire', 'names': 'due expire', 'jury_pool': 'sufficient',
                    'cases': 'expire_review release_due review_window',
                    'settlement': 'cancel_task complete reopen'},
    'cases': {'settlement': 'complete'},
    'disputes': {'attempts': 'disputes', 'task_state': 'CONFLICT', 'transitions': 'checked_task require_plaintext',
                 'settlement': 'allocation complete'},
    'settlement': {'fund': 'refund_destination', 'opportunities': 'index_open', 'task_state': 'REOPEN_SECONDS'},
    'economy': {'jury_pool': 'judging_tree', 'settlement': 'next_open_version', 'statements': 'for_history',
                'task_state': 'CONFLICT check_open_time task_by_id'},
    # Audit compares actual projections to independent replay. No settlement decisions.
    'audit': {'moderation': 'DUTIES', 'fund': 'commitments', 'income': 'status'},
    'audit_execution': {'transitions': 'ACTIVE'},
    'inspection': {'attempts': 'inspect_attempt', 'opportunities': 'open_clock_ok priority_active', 'transitions': 'ACTIVE'},
}


SCRIPTS = 'skills/yonder/scripts'


def sources(root, directory):
    return {'.'.join(path.relative_to(root).with_suffix('').parts): path
            for path in (root / directory).rglob('*.py')}


def graph(root, directory='yonder', *, skill=False):
    # The installed Skill sees scripts.*, never the repository's skills.* or yonder.*.
    files = sources(root / SCRIPTS, '.') if skill else sources(root, directory)
    return {name: imports(name, path.read_text(encoding='utf-8'), modules=files)
            for name, path in files.items()}


def imports(module, source, *, modules=None):
    """Map local dependencies to symbols, including imports inside functions.

    Tests can address all distributions by their full repository names. Only
    production code is subject to the alias and public interface contracts.
    """
    tree = ast.parse(source, filename=module)
    edges = defaultdict(set)
    aliases = {}
    test = module.startswith('tests.')
    skill = not test and not module.startswith(('yonder.', 'bridge.'))
    if modules is None:
        directory = 'bridge' if module.startswith('bridge.') else 'yonder'
        modules = sources(ROOT / SCRIPTS, '.') if skill else sources(ROOT, directory)
        if test:
            modules.update(sources(ROOT, 'tests'))
            modules.update(sources(ROOT, 'bridge'))
            modules.update(sources(ROOT, SCRIPTS))
    # Keep forbidden cross-distribution imports visible to check(), too.
    local = {'bridge', 'client', 'yonder', 'scripts', 'tests', 'tools', 'web', 'residency', 'scene',
             'resident', 'run', 'guide', 'pi_web'}
    local.update(name.partition('.')[0] for name in modules)
    packages = {name.removesuffix('.__init__') for name in modules if name.endswith('.__init__')}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        base = ''
        if isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                package = (('scripts.' if skill else '') + module).rpartition('.')[0]
                base = resolve_name('.' * node.level + base, package)
        for item in node.names:
            child = f'{base}.{item.name}' if base else item.name
            if skill:
                child = child.removeprefix('scripts.')
            # A name exported by __init__ is not necessarily a submodule.
            submodule = not base or child in modules or child in packages
            target = child if submodule else base
            if skill:
                target = '__init__' if target == 'scripts' else target.removeprefix('scripts.')
            if not test and target.split('.')[0] == 'skills':
                raise ValueError(f'{module}: distribution cannot import from repository: {target}')
            if module == 'residency.policy' and target not in {'dataclasses', 'hashlib', 'json', 'typing'}:
                raise ValueError(f'{module}: non-policy import {target}')
            if target.split('.')[0] not in local:
                continue
            if target in packages:
                target += '.__init__'
            if not submodule:
                edges[target].add(item.name)
            else:
                edges.setdefault(target, set())  # even a side-effect import is an edge
                if test:
                    continue
                if not item.asname and '.' in item.name:
                    raise ValueError(f'{module}: use an explicit alias for {item.name}')
                alias = item.asname or item.name
                if aliases.setdefault(alias, target) != target:
                    raise ValueError(f'{module}: ambiguous import alias {alias}')
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            edges[aliases[node.value.id]].add(node.attr)
    return dict(edges)


def callers(root):
    """Reverse imports by repository path, keeping distributions separate."""
    tests = sources(root, 'tests') | sources(root, 'tools')
    edges = {}
    for skill in (False, True):
        prefix = SCRIPTS.replace('/', '.') + '.' if skill else ''
        for name, imports_by_name in graph(root, skill=skill).items():
            edges[prefix + name] = {prefix + target for target in imports_by_name}
    for name, targets in graph(root, 'bridge').items():
        edges[name] = set(targets)
    modules = edges.keys() | tests.keys()
    for name, path in tests.items():
        edges[name] = imports(name, path.read_text(encoding='utf-8'), modules=modules).keys()

    paths = {name: name.replace('.', '/') + '.py' for name in modules}
    reverse = {path: set() for path in paths.values()}
    for name, targets in edges.items():
        for target in targets:
            if target not in paths:
                raise ValueError(f'unknown dependency: {name} -> {target}')
            reverse[paths[target]].add(paths[name])
        # Initializers run before their children. Keep these implicit edges out
        # of check(): the initializer itself can legitimately import a child.
        package = name.removesuffix('.__init__').rpartition('.')[0]
        parent = package + '.__init__'
        if parent in paths:
            reverse[paths[parent]].add(paths[name])
    return reverse


def check(graph):
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as err:
        raise ValueError('cycle: ' + ' -> '.join(err.args[1])) from None
    for module, edges in graph.items():
        prefix = 'client.' if module.startswith('client.') else 'yonder.'
        caller = module.removeprefix(prefix)
        group = GROUP.get(caller)
        if module.startswith(prefix) and not group and (caller != '__init__' or edges):
            raise ValueError(f'unclassified module: {module}')
        for target, names in edges.items():
            edge = f'{module} -> {target}'
            if target not in graph:
                raise ValueError(f'unknown dependency: {edge}')
            if any(name.startswith('_') or name == '*' for name in names):
                raise ValueError(f'private or wildcard import: {edge} {sorted(names)}')
            if not module.startswith(prefix):
                if module.startswith('residency.') and target in {'resident', 'run'}:
                    raise ValueError(f'reverse import: {edge}')
                continue
            if not target.startswith(prefix):
                raise ValueError(f'reverse import: {edge}')
            owner = target.removeprefix(prefix)
            layer = GROUP.get(owner)
            if layer in {'protocol', group} | LOWER.get(group, set()):
                continue
            if caller == 'domains' and layer in BUSINESS and not names:
                continue  # module objects registered by domain, not business calls
            port = PORTS.get(caller, {}).get(owner)
            if port is None:
                raise ValueError(f'forbidden dependency: {edge}')
            extra = names - set(port.split())
            if extra:
                raise ValueError(f'outside interface: {edge} {sorted(extra)}')
