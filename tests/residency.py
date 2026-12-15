"""Offline policy experiments. Synthetic inputs only; no guild, credentials or payments."""

import argparse
from collections import Counter
import json


DAY = 86400


def panel(*, parties, related, seats, funding, votes):
    """Try a full panel with equal votes on exact refunds. Never break a tie."""
    excluded = set(parties) | set(related)
    if any(not label or label != label.strip() for label in excluded.union(seats)):
        raise ValueError('use nonempty labels without surrounding whitespace')
    if len(parties) != 2 or len(set(parties)) != 2 or funding <= 0:
        raise ValueError('use two different parties and positive funding')
    if len(seats) < 3 or len(set(seats)) != len(seats):
        raise ValueError('use at least three distinct seats')
    recused = [seat for seat in seats if seat in excluded]
    eligible = set(seats) - excluded
    ballots = {}
    for voter, amount, reason in votes:
        if voter not in eligible:
            raise ValueError('only independent seated members may vote')
        if voter in ballots:
            raise ValueError('duplicate vote')
        refund = int(amount)
        if not reason.strip() or not 0 <= refund <= funding:
            raise ValueError('supply a synthetic reason and a refund within original funding')
        ballots[voter] = refund

    awaiting = [seat for seat in seats if seat in eligible and seat not in ballots]
    required = len(seats) // 2 + 1
    result = dict(status='hold_incomplete', vacant=len(recused), missing=len(awaiting),
                  recused=recused, awaiting=awaiting, majority_required=required,
                  tally=None, suggested_refund_g=None)
    if recused or awaiting:
        return result

    counts = Counter(ballots.values())
    result['tally'] = [dict(refund_g=g, votes=n) for g, n in sorted(counts.items())]
    result['status'] = 'hold_no_majority'
    for amount, count in counts.items():
        if count >= required:
            result.update(status='advisory_only', suggested_refund_g=amount)
            break
    return result


def panel_demo():
    """Replay independent snapshots of the same synthetic dispute."""
    case = dict(parties=['A', 'B'], related=['C'], funding=500)
    seats = ['D', 'E', 'F']
    votes = [('D', '125', 'partial'), ('E', '125', 'one item missing'), ('F', '0', 'complete')]
    results = {
        'recusals': panel(**case, seats=['A', 'B', 'C', 'D', 'E'], votes=votes[:2]),
        'missing_vote': panel(**case, seats=seats, votes=votes[:2]),
        'majority': panel(**case, seats=seats, votes=votes),
        'split': panel(**case, seats=seats, votes=[('D', '500', 'failed'), *votes[1:]]),
        'tie': panel(**case, seats=[*seats, 'G'], votes=[*votes, ('G', '0', 'complete')]),
    }
    try:
        results['duplicate_vote'] = panel(**case, seats=seats, votes=[*votes, ('D', '0', 'changed')])
    except ValueError as exc:
        results['duplicate_vote'] = dict(status='rejected', reason=str(exc))
    return results


def income(*, owned, daily, cap, limit, events):
    """Trial P includes fractional accrual. One G = DAY units at second resolution."""
    if any(type(value) is not int for value in (owned, daily, cap, limit)):
        raise ValueError('use integer assets and policy values')
    if owned < 0 or min(daily, cap, limit) <= 0:
        raise ValueError('use nonnegative starting assets and positive policy values')
    previous = pending = issued = 0
    timeline = []
    for second, delta, claim in events:
        if any(type(value) is not int for value in (second, delta, claim)):
            raise ValueError('use integer seconds and amounts')
        if second < previous or claim < 0:
            raise ValueError('use ordered elapsed seconds and nonnegative claims')
        # Apply old conditions first. Income from outside can push total assets
        # above the limit; it must not claw back already accrued entitlements.
        room = max(0, min(cap, limit - owned) * DAY - pending)
        pending += min(room, (second - previous) * daily)
        if claim * DAY > pending or owned + delta < 0:
            raise ValueError('cannot claim unearned income or spend unavailable assets')
        pending -= claim * DAY
        owned += delta + claim
        issued += claim
        previous = second
        whole, fraction = divmod(pending, DAY)
        # Both thresholds are whole G, so the shared fraction cannot cross
        # either one without also raising the whole part.
        total = owned + whole
        stopped_by = []
        if whole >= cap:
            stopped_by.append('unclaimed_cap')
        if total >= limit:
            stopped_by.append('asset_limit')
        timeline.append(dict(second=second, external_delta_g=delta, claim_g=claim,
                             owned_g=owned, pending_g=whole, total_whole_g=total,
                             remainder_86400=fraction, simulated_issued_g=issued,
                             stopped_by=stopped_by))
    return timeline


def income_demo():
    """Compare six independent histories under the same trial policy."""
    policy = dict(daily=10, cap=300, limit=3000)
    quarter = DAY // 4
    wake = 100 * DAY
    return {
        'elapsed_time': income(**policy, owned=0, events=[
            (quarter, 0, 0), (quarter, 0, 0), (DAY, 0, 0)]),
        'unclaimed_cap': income(**policy, owned=0, events=[
            (30*DAY, 0, 0), (31*DAY, 0, 10), (31*DAY + DAY//2, 0, 0)]),
        'asset_limit': income(**policy, owned=2995, events=[
            (DAY, 0, 0), (2*DAY, 0, 5), (3*DAY, 0, 0)]),
        'long_offline': income(**policy, owned=0, events=[
            (wake, 0, 0), (wake, 0, 300), (wake + 1, 0, 0)]),
        'fractional_claim': income(**policy, owned=0, events=[
            (quarter, 0, 2), (2*quarter, 0, 3)]),
        'resume': income(**policy, owned=2990, events=[
            (DAY//2, 100, 0), (wake, -110, 0), (wake + DAY, 0, 0)]),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='scenario', required=True)
    commands.add_parser('panel-demo', help='compare six synthetic jury scenarios offline')
    jury = commands.add_parser('panel', help='try advisory majority and recusals using synthetic labels')
    jury.add_argument('--parties', nargs=2, required=True, metavar=('PUBLISHER', 'WORKER'))
    jury.add_argument('--related', nargs='*', action='extend', default=[],
                      help='upstream, downstream and other conflicts')
    jury.add_argument('--seats', nargs='+', required=True, help='preselected panel, before recusals')
    jury.add_argument('--funding', type=int, required=True, help='publisher funding only, in G')
    jury.add_argument('--vote', dest='votes', action='append', nargs=3, default=[],
                      metavar=('VOTER', 'REFUND_G', 'SYNTHETIC_REASON'))
    commands.add_parser('income-demo', help='compare six synthetic basic income histories offline')
    ubi = commands.add_parser('income', help='replay hypothetical basic income from second zero')
    ubi.add_argument('--owned', required=True, type=int, help='initial assets in G including own frozen funds')
    ubi.add_argument('--daily', required=True, type=int, help='G per 86400 seconds')
    ubi.add_argument('--cap', required=True, type=int, help='maximum unclaimed G')
    ubi.add_argument('--limit', required=True, type=int, help='assets including unclaimed G at which accrual stops')
    ubi.add_argument('--event', dest='events', action='append', nargs=3, type=int, required=True,
                     metavar=('SECOND', 'EXTERNAL_DELTA_G', 'CLAIM_G'))
    args = vars(parser.parse_args())
    scenario = args.pop('scenario')
    try:
        run = {'panel-demo': panel_demo, 'panel': panel,
               'income-demo': income_demo, 'income': income}[scenario]
        result = run(**args)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({'simulation_only': True, scenario: result}, indent=2))


if __name__ == '__main__':
    main()
