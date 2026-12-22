"""Static import contracts for production Python. Never import the application to inspect it."""

import ast
from collections import defaultdict
from graphlib import CycleError, TopologicalSorter
from importlib.util import resolve_name


# Modules in a group may use each other's public names. Other edges must go
# down to a shared layer or through one of the named ports below.
GROUPS = {
    'protocol': 'common secret_files',
    'credentials': 'identity client_paths sealed rpc',
    'transport': 'transport client_rpc',
    'presentation': 'cli_output brief',
    'commands': 'cli_tasks cli_member cli_pages cli_social cli_request cli_writes cli_objects cli_credentials memory_client',
    'client': '__main__ wait_client relay_client',
    'storage': 'store codes outages originals parameters',
    'kernel': 'kernel',
    'membership': 'members names moderation',
    'library': 'library discussion_inbox guest_library',
    'memory': 'memory',
    'social': 'social peer_review handoffs',
    'cooperation': 'spaces polls experiments windows work_items',
    'realtime': 'presence relay wait_sources',
    'tasks': 'contracts board opportunities attempts task_state delegation transitions',
    'cases': 'arbitration disputes cases jury_pool',
    'economy': 'economy income history fund bounties',
    'settlement': 'settlement',
    'dashboard': 'dashboard',
    'assembly': 'access domains service validation',
    'audit': 'audit audit_checks audit_disputes audit_eligibility audit_execution audit_restrictions',
    'recovery': 'genesis ownership inspection snapshots archive upgrade',
    'node': 'server endpoints guest_pages httpd limits sessions waiting writer',
}
GROUP = {name: group for group, names in GROUPS.items() for name in names.split()}
BUSINESS = {'membership', 'library', 'memory', 'social', 'cooperation', 'realtime', 'tasks', 'cases',
            'economy', 'settlement', 'dashboard'}
LOWER = {
    'transport': {'credentials'}, 'commands': {'credentials', 'presentation'},
    'client': {'commands', 'presentation', 'credentials', 'transport'},
    **{group: {'storage'} for group in BUSINESS | {'kernel', 'audit'}},
    'assembly': {'storage', 'kernel'},
    'recovery': {'storage', 'credentials', 'audit'},
    'node': {'storage', 'credentials', 'assembly', 'recovery'},
}

# Explicit callers, not a list of entire domains allowed to import one another.
PORTS = {
    'access': {'members': 'register', 'moderation': 'REQUIRED officer enforce'},
    'service': {'members': 'mutate_authenticated', 'dashboard': 'account query',
                'board': 'task_page', 'opportunities': ''},
    'server': {'presence': 'Presence', 'transitions': 'expire_due'},
    'guest_pages': {'guest_library': 'article catalogue'},
    'dashboard': {
        'names': 'identity', 'moderation': 'DUTIES officer', 'arbitration': 'pending_count first_pending',
        'delegation': 'first_pending', 'bounties': 'first_pending',
        'attempts': 'has_accepted_task review_counts worker_counts review_windows',
        'polls': 'pending_count first_pending', 'peer_review': 'counts first_request',
        'handoffs': 'pending_count first_pending', 'spaces': 'pending_count first_pending',
        'opportunities': 'alerts work_summary',
        'library': 'question_counts', 'social': 'preview',
    },
    'presence': {'social': 'membership dm_progress dm_context', 'moderation': 'enforce'},
    'relay': {'moderation': 'enforce'},
    'wait_sources': {'social': 'membership', 'spaces': 'current locate', 'task_state': 'TASK_STATES visible_task'},
    'spaces': {'social': 'membership'},
    'polls': {'social': 'membership'},
    'social': {'attempts': 'closed_counts worker_credit'},
    'board': {'names': 'display', 'arbitration': 'describe details', 'disputes': 'dispute_details',
              'economy': 'sponsorship_open', 'jury_pool': 'sufficient', 'settlement': 'license_beneficiary own_forfeits'},
    'contracts': {'fund': 'authorize', 'jury_pool': 'require_available sufficient',
                  'settlement': 'cancel_task next_open_version'},
    'delegation': {'moderation': 'enforce', 'jury_pool': 'judging_tree'},
    'opportunities': {'moderation': 'restricted', 'jury_pool': 'sufficient judging_tree'},
    'transitions': {'bounties': 'sweep', 'names': 'sweep', 'jury_pool': 'sufficient',
                    'cases': 'expire_review open_case release_due review_window',
                    'settlement': 'cancel_task complete reopen'},
    'cases': {'settlement': 'complete reopen'},
    'disputes': {'attempts': 'disputes', 'task_state': 'CONFLICT', 'transitions': 'checked_task require_plaintext',
                 'settlement': 'allocation complete own_forfeits'},
    'settlement': {'fund': 'refund_destination', 'opportunities': 'index_open', 'task_state': 'WEEK'},
    'economy': {'jury_pool': 'judging_tree require_available', 'settlement': 'next_open_version',
                'task_state': 'CONFLICT check_open_time task_by_id'},
    'history': {'attempts': 'split_reward'},
    # Audit compares actual projections to independent replay. No settlement decisions.
    'audit': {'moderation': 'DUTIES', 'fund': 'commitments', 'income': 'MAX_SPONSORSHIPS status'},
    'audit_execution': {'transitions': 'ACTIVE'},
    'inspection': {'attempts': 'inspect_attempt', 'opportunities': 'open_clock_ok priority_active', 'transitions': 'ACTIVE'},
}


def sources(root):
    for package in ('yonder', 'skills/yonder/scripts'):
        base = root / package
        for path in base.rglob('*.py'):
            relative = path.relative_to(base)
            if package != 'yonder' and relative.parts[0] == 'yonder':
                continue  # Bundle tests require byte-identical copies of the CLI.
            parts = relative.with_suffix('').parts
            if package == 'yonder':
                parts = ('yonder', *parts)
            yield '.'.join(parts), path.read_text(encoding='utf-8')


def imports(module, source):
    """Map local dependencies to imported symbols and direct module attributes, including lazy imports."""
    tree = ast.parse(source, filename=module)
    edges = defaultdict(set)
    aliases = {}
    packages = {'yonder', 'residency', 'scene'}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.Import, ast.ImportFrom)):
            continue
        base = ''
        if isinstance(node, ast.ImportFrom):
            base = node.module or ''
            if node.level:
                base = resolve_name('.' * node.level + base, module.rpartition('.')[0] or 'scripts')
            base = base.removeprefix('skills.yonder.scripts.').removeprefix('scripts.')
        for item in node.names:
            submodule = base in {'yonder', 'residency'}
            target = f'{base}.{item.name}' if submodule else base or item.name
            target = target.removeprefix('skills.yonder.scripts.')
            if module == 'residency.policy' and target not in {'dataclasses', 'hashlib', 'json', 'typing'}:
                raise ValueError(f'{module}: non-policy import {target}')
            if target.split('.')[0] not in packages | {'resident', 'run', 'guide', 'pi_web', 'wake_if', 'tests', 'tools'}:
                continue
            if target in packages:
                target += '.__init__'
            if base and not submodule:
                edges[target].add(item.name)
            else:
                if not item.asname and '.' in item.name:
                    raise ValueError(f'{module}: use an explicit alias for {item.name}')
                alias = item.asname or item.name
                if aliases.setdefault(alias, target) != target:
                    raise ValueError(f'{module}: ambiguous import alias {alias}')
                edges.setdefault(target, set())  # even a side-effect import is an edge
    for node in ast.walk(tree):
        if isinstance(node, ast.Attribute) and isinstance(node.value, ast.Name) and node.value.id in aliases:
            edges[aliases[node.value.id]].add(node.attr)
    return dict(edges)


def check(graph, shipped):
    try:
        TopologicalSorter(graph).prepare()
    except CycleError as err:
        raise ValueError('cycle: ' + ' -> '.join(err.args[1])) from None
    for module, edges in graph.items():
        caller = module.removeprefix('yonder.')
        group = GROUP.get(caller)
        if module.startswith('yonder.') and not group and (caller != '__init__' or edges):
            raise ValueError(f'unclassified module: {module}')
        for target, names in edges.items():
            edge = f'{module} -> {target}'
            if target not in graph:
                raise ValueError(f'unknown dependency: {edge}')
            if any(name.startswith('_') or name == '*' for name in names):
                raise ValueError(f'private or wildcard import: {edge} {sorted(names)}')
            client = module in shipped or not module.startswith('yonder.')
            if client and target.startswith('yonder.') and target not in shipped:
                raise ValueError(f'not shipped: {edge}')
            if not module.startswith('yonder.'):
                if module.startswith('residency.') and target in {'resident', 'run'}:
                    raise ValueError(f'reverse import: {edge}')
                continue
            if not target.startswith('yonder.'):
                raise ValueError(f'reverse import: {edge}')
            owner = target.removeprefix('yonder.')
            layer = GROUP.get(owner)
            if layer in {'protocol', group} | LOWER.get(group, set()):
                continue
            if caller == 'domains' and layer in BUSINESS and not names:
                continue  # module objects registered by FIELDS, not business calls
            port = PORTS.get(caller, {}).get(owner)
            if port is None:
                raise ValueError(f'forbidden dependency: {edge}')
            extra = names - set(port.split())
            if extra:
                raise ValueError(f'outside interface: {edge} {sorted(extra)}')
