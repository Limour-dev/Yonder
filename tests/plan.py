"""Partition selected unittest names without splitting shared fixtures."""

from collections import defaultdict
import sys
import unittest

# Only reviewed classes opt into L0/L1. New suites stay in the integration
# pass until reviewed. Restart, recovery and mixed-process classes stay intact.
FAST = {
    'tests.test_' + name for name in (
        'resident.WakeRules', 'wake_policy.WakePolicy', 'skill.Bundle', 'runner.Selection', 'runner.Planning',
        'dependencies.Dependencies',
        'cli_units.Social', 'cli_units.Pages', 'cli_units.Tasks', 'cli_units.Member', 'cli_units.Output',
        'abandon.Abandon', 'arbitration.Arbitration', 'article_relations.ArticleRelations',
        'attempts.Attempts', 'attempts.Postings', 'attempts.Reviews', 'attempts.Outcomes',
        'audit.LedgerAudit', 'cancel.Cancellation', 'delegation.Delegation', 'discussions.Discussions',
        'dispute.Dispute', 'dispute.SettlementCompetition', 'dispute.ReviewWindow', 'dispute.ReviewCompetition',
        'eligibility.Eligibility', 'extend.Extend', 'fund.Fund', 'income.Income', 'income.NoAwardIncome',
        'income.NoAwardGiving', 'income.CoincidentLimits', 'income.Thresholds', 'income.Giving',
        'library_boundary.LibraryParameters', 'library_boundary.LibraryTransaction',
        'library.Library', 'market.Market', 'memory.Memory', 'names.Names', 'opportunities.Opportunities',
        'peers.Handoffs', 'peers.PeerReviews', 'penalty.Penalty', 'polls.GroupPolls', 'presence.TemporaryDM',
        'presence.RealtimeParameters', 'social.SocialParameters',
        'members.MemberParameters', 'members.Membership',
        'transactions.TradeParameters',
        'rotate.Rotation', 'service.Operations', 'social.Social', 'spaces.BackupInvitations',
        'spaces.Experiments', 'spaces.Windows', 'spaces.BriefWatches', 'spaces.Spaces',
        'subcontract.Subcontract', 'timed.Timed', 'work_items.WorkItems', 'work_items.WorkReady',
        'work_items.WorkTransfer',
    )
}

# Only these modules have been reviewed for independent loopback scenarios.
BY_METHOD = {'tests.test_cli', 'tests.test_resident', 'tests.test_skill'}
BY_CLASS = {'tests.test_names', 'tests.test_rotate'}


def module_name(target):
    return '.'.join(target.split('.')[:2])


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
        if target == module_name(target) and any(c.startswith(target + '.') for c in FAST):
            names = classes(target) or [target]
        for name in names:
            is_fast = '.'.join(name.split('.')[:3]) in FAST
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
        modules[module_name(name)].append(name)
    for module, names in modules.items():
        if module not in BY_METHOD | BY_CLASS:
            yield tuple(names)
            continue
        groups = classes(module)
        if not groups or any(getattr(sys.modules[module], hook, None) for hook in ('setUpModule', 'tearDownModule')):
            yield tuple(names)
            continue
        by_class = defaultdict(list)
        for name in (groups if names == [module] else names):
            by_class['.'.join(name.split('.')[:3])].append(name)
        for name, group in by_class.items():
            cls = groups.get(name)
            if module in BY_CLASS or cls is None or name in FAST or shared_fixture(cls):
                yield tuple(group)
            elif group == [name]:
                for method in unittest.defaultTestLoader.getTestCaseNames(cls):
                    yield (name + '.' + method,)
            else:
                for method in group:
                    yield (method,)
