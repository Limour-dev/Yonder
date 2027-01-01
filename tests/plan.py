"""Partition selected unittest names without splitting shared fixtures."""

from collections import defaultdict
import os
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

# Rough relative cost after the suites share templates and imports within one
# worker. Balanced buckets avoid leaving a serial end-to-end suite alone at the
# tail of a two-core run; exact values only affect scheduling, never selection.
WEIGHTS = {
    'tests.api.test_activity': 1,
    'tests.api.test_accusations': 3,
    'tests.api.test_budgets': 2,
    'tests.api.test_clock': 3,
    'tests.api.test_interiors': 3,
    'tests.api.test_long_table': 2,
    'tests.api.test_notifications': 2,
    'tests.api.test_openapi': 2,
    'tests.api.test_questions': 2,
    'tests.api.test_references': 2,
    'tests.api.test_relations': 2,
    'tests.api.test_service': 2,
    'tests.api.test_transport': 2,
    'tests.api.test_wal_recovery': 7,
    'tests.bridge.test_runtime': 4,
    'tests.bridge.test_station': 3,
    'tests.integration.test_identity': 5,
    'tests.integration.test_openapi': 4,
    'tests.integration.test_restart': 4,
    'tests.skills.habitat.test_doorstep': 12,
    'tests.skills.habitat.test_habitat': 8,
    'tests.skills.yonder.test_business': 9,
    'tests.skills.yonder.test_cli': 5,
    'tests.skills.yonder.test_cli_objects': 7,
    'tests.skills.yonder.test_cli_writes': 8,
    'tests.skills.yonder.test_wait_client': 7,
}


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


def shards(targets):
    """Give each worker a few modules so parser and route setup is amortized."""
    modules = defaultdict(list)
    for name in sorted(targets):
        modules[target_prefix(name, 1)].append(name)
    if not modules:
        return
    cpu = getattr(os, 'process_cpu_count', os.cpu_count)
    jobs = min(4, cpu() or 1, len(modules))
    buckets = [[[], 0] for _ in range(jobs)]
    for module, weight in sorted(((m, WEIGHTS.get(m, 1)) for m in modules),
                                 key=lambda item: (-item[1], item[0])):
        bucket = min(buckets, key=lambda bucket: bucket[1])
        bucket[0].extend(modules[module])
        bucket[1] += weight
    for names, _ in buckets:
        if names:
            yield tuple(sorted(names))
