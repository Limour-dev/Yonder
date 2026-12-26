"""Partition selected unittest names without splitting shared fixtures."""

from collections import defaultdict
import sys
import unittest

# Only reviewed classes opt into L0/L1. New suites stay in the integration
# pass until reviewed. Restart, recovery and mixed-process classes stay intact.
FAST = {
    'tests.api.test_dependencies.Dependencies',
    'tests.skills.habitat.test_dependencies.Dependencies',
    'tests.skills.yonder.test_dependencies.Dependencies',
    'tests.web.test_dependencies.Dependencies',
    'tests.integration.test_selection.Selection',
    'tests.api.test_openapi.Contract',
    'tests.api.test_memory.Memory',
    'tests.api.test_service.Operations',
}

# Only these modules have been reviewed for independent loopback scenarios.
BY_METHOD = {'tests.skills.yonder.test_cli', 'tests.skills.habitat.test_resident', 'tests.integration.test_http'}


def target_prefix(target, depth):
    """Count from the test module, regardless of the enclosing package depth."""
    package, marker, rest = target.partition('.test_')
    return package + marker + '.'.join(rest.split('.')[:depth])


def cases(suite):
    for item in suite:
        if isinstance(item, unittest.TestSuite):
            yield from cases(item)
        else:
            yield item


def classes(module):
    loader = unittest.TestLoader()
    try:
        suite = loader.loadTestsFromName(module)
    except Exception:
        return {}  # Let the isolated worker report import errors.
    if loader.errors or getattr(sys.modules.get(module), 'load_tests', None):
        return {}
    return {case.id().rsplit('.', 1)[0]: type(case) for case in cases(suite)}


def partition(targets, layer):
    """Return selected names mapped to the original target for explanations."""
    if layer is None:
        return {name: name for name in targets}
    selected = {}
    for target in targets:
        names = [target]
        if target == target_prefix(target, 1) and any(c.startswith(target + '.') for c in FAST):
            names = classes(target) or [target]
        for name in names:
            is_fast = target_prefix(name, 2) in FAST
            if is_fast == (layer == 'fast'):
                selected[name] = target
    return selected


def shared_fixture(cls):
    return any(hook in base.__dict__ for base in cls.__mro__ if base is not unittest.TestCase
               for hook in ('setUpClass', 'tearDownClass'))


def shards(targets):
    """Each tuple is one worker invocation, including partial fixture groups."""
    modules = defaultdict(list)
    for name in sorted(targets):
        modules[target_prefix(name, 1)].append(name)
    for module, names in modules.items():
        if module not in BY_METHOD:
            yield tuple(names)
            continue
        groups = classes(module)
        if not groups or any(getattr(sys.modules[module], hook, None) for hook in ('setUpModule', 'tearDownModule')):
            yield tuple(names)
            continue
        by_class = defaultdict(list)
        for name in (groups if names == [module] else names):
            by_class[target_prefix(name, 2)].append(name)
        for name, group in by_class.items():
            cls = groups.get(name)
            if cls is None or name in FAST or shared_fixture(cls):
                yield tuple(group)
            elif group == [name]:
                for method in unittest.defaultTestLoader.getTestCaseNames(cls):
                    yield (name + '.' + method,)
            else:
                for method in group:
                    yield (method,)
