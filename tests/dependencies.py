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
    'presentation': 'cli_output mail brief addresses cache text_refs connections cli_request',
    'commands': 'desk documents guilds letters enclosures explore pins methods crossings meetings performance cli_ydr ydr ydr_syntax cli_refs cli_tasks question relation notebook answers question_exchange cli_questions cli_forms decisions cli_cq cq_native cli_member cli_pages cli_social receipts cli_writes cli_objects reading encounter marks cli_credentials memory_client',
    'client': '__main__ visits handoff doorstep wait_client relay_client turns',
    'storage': 'experience schema physics custody store mailbox transaction codes outages originals references statements parameters rights',
    'kernel': 'kernel',
    'membership': 'members names',
    'library': 'library guest_library',
    'memory': 'memory',
    'social': 'social correspondence rooms inlets inbox post profiles',
    'cooperation': 'spaces manuscripts',
    'realtime': 'relay wait_sources presence',
    'commons': 'promises pledges transitions',
    'economy': 'economy income objects interiors',
    'dashboard': 'dashboard mentions relations relational',
    'assembly': 'witness access delivery domains service validation projection contract commons_api relation_api questions cq responses sessions',
    'audit': 'audit audit_checks audit_interiors audit_promises audit_restrictions',
    'lifecycle': 'genesis ownership inspection',
    'node': 'server api endpoints channels middleware multipart limits waiting writer',
}
GROUP = {name: group for group, names in GROUPS.items() for name in names.split()}
BUSINESS = {'membership', 'library', 'memory', 'social', 'cooperation', 'realtime', 'commons', 'economy', 'dashboard'}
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
    'genesis': {'service': 'invoke', 'income': 'status'},
    'witness': {name: 'query' for name in 'economy objects members promises social'.split()}
               | {'profiles': 'edition'},
    'questions': {'relations': 'query bind describe', 'mentions': 'parse frame evidence', 'profiles': 'query',
                  'relational': 'Union Fingerprint source CATALOG evaluate facts',
                  'library': 'query search', 'promises': 'query'},
    'access': {'economy': 'restricted_by_accusations', 'inlets': 'preview public_audience'},
    'service': {'dashboard': 'account'},
    'domains': {'social': 'send receipt_view', 'members': 'mutate_authenticated', 'objects': 'receipt_view payer', 'manuscripts': 'FOR_READER',
                'wait_sources': 'signal transient', 'relay': 'transient validate'},
    'endpoints': {'kernel': 'Call'},
    'waiting': {'wait_sources': 'interests', 'presence': 'Encounter Location Visit'},
    'server': {'relay': 'Relays', 'transitions': 'expire_due', 'guest_library': 'guest_query'},
    'library': {'manuscripts': 'source_rows visible_sources require DERIVED VISIBLE'},
    'mentions': {'rooms': 'message_room', 'spaces': 'enter board message_row MISSING GuildMember Correspondent',
                 'library': 'MISSING', 'manuscripts': 'VISIBLE'},
    'dashboard': {
        'promises': 'outstanding',
        'inbox': 'preview dm_context dm_summary',
    },
    'presence': {'rooms': 'membership reachable dm_peer', 'spaces': 'board enter PLACES Participation Correspondent', 'manuscripts': 'require',
                 'witness': 'query', 'mentions': 'parse native',
                 'promises': 'visible', 'correspondence': 'blocked', 'names': 'display'},
    'wait_sources': {'rooms': 'membership dm_peer reachable find_dm', 'inbox': 'deliveries dm_summary notice snapshot last_self',
                     'names': 'display', 'social': 'round_state spatial', 'correspondence': 'blocked require_open',
                     'spaces': 'current locate Correspondent Access'},
    'spaces': {'rooms': 'membership', 'interiors': 'describe destination'},
    'promises': {'spaces': 'board'},
    'manuscripts': {'interiors': 'require_held', 'spaces': 'current'},
    'social': {'spaces': 'message message_context message_row history send enter'},
    'inlets': {'spaces': 'current', 'economy': 'restricted_by_accusations'},
    'profiles': {'interiors': 'require_held'},
    'members': {'objects': 'deposit', 'interiors': 'admit'},
    'objects': {'profiles': 'story'},
    'pledges': {'objects': 'payer', 'spaces': 'board'},
    'transitions': {'delivery': 'pump', 'domains': 'resolve_text', 'kernel': 'Call'},
    'delivery': {'social': 'addressed check_pending send'},
    'post': {'memory': 'envelope_bytes framing'},
    'audit': {'spaces': 'freeze', 'income': 'status'},
    'audit_interiors': {'domains': 'recover_input OPERATIONS', 'objects': 'open_interior fastening',
                        'interiors': 'inside check_arrival acquire enter_invitation display', 'kernel': 'Call'},
}


SCRIPTS = 'skills/yonder/scripts'
HABITAT = 'skills/habitat/scripts'


def sources(root, directory):
    return {'.'.join(path.relative_to(root).with_suffix('').parts): path
            for path in (root / directory).rglob('*.py')}


def graph(root, directory='yonder', *, skill=False):
    # The installed Skill sees scripts.*, never the repository's skills.* or yonder.*.
    files = sources(root / (SCRIPTS if skill is True else skill), '.') if skill else sources(root, directory)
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
            modules.update(sources(ROOT, HABITAT))
    # Keep forbidden cross-distribution imports visible to check(), too.
    local = {'bridge', 'client', 'yonder', 'scripts', 'tests', 'tools', 'web', 'residency', 'scene',
             'resident', 'dispatch', 'run', 'guide', 'backends'}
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
            if module == 'yonder.genesis' and (target, item.name) in {
                    ('skills.yonder.scripts.client.performance', 'Player'),
                    ('skills.yonder.scripts.client.ydr', 'LIMIT'), ('skills.yonder.scripts.client.ydr', 'library')}:
                edges[target].add(item.name)
                continue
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
    for skill in (False, SCRIPTS, HABITAT):
        prefix = skill.replace('/', '.') + '.' if skill else ''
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
            if module == 'yonder.genesis' and target.startswith('skills.yonder.scripts.client.'):
                continue  # Shared .ydr interpreter shipped with both distributions.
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
