"""Offline policy experiments. Synthetic inputs only; no guild, credentials or payments."""

import argparse
from collections import Counter
import json


DAY = 86400


def panel(*, parties, related, seats, funding, votes):
    """Try a full panel with equal votes on exact refunds. Never break a tie."""
    if len(set(parties)) != 2 or funding <= 0 or len(seats) < 3 or len(set(seats)) != len(seats):
        raise ValueError('use two different parties, positive funding and at least three distinct seats')
    excluded = set(parties) | set(related)
    eligible = set(seats) - excluded
    ballots = {}
    for voter, amount, reason in votes:
        if voter not in eligible or voter in ballots:
            raise ValueError('only one vote per independent seated member')
        refund = int(amount)
        if not reason.strip() or not 0 <= refund <= funding:
            raise ValueError('supply a synthetic reason and a refund within original funding')
        ballots[voter] = refund
    vacant = len(seats) - len(eligible)
    missing = len(eligible) - len(ballots)
    recommendation = None
    if vacant or missing:
        status = 'hold_incomplete'
    else:
        amount, count = Counter(ballots.values()).most_common(1)[0]
        if count * 2 > len(seats):
            status, recommendation = 'advisory_only', amount
        else:
            status = 'hold_no_majority'
    return dict(status=status, vacant=vacant, missing=missing, suggested_refund_g=recommendation)


def income(*, owned, daily, cap, limit, events):
    """Trial P includes fractional accrual. One G = DAY units at second resolution."""
    if owned < 0 or min(daily, cap, limit) <= 0:
        raise ValueError('use nonnegative starting assets and positive policy values')
    previous = pending = issued = 0
    timeline = []
    for second, delta, claim in events:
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
        timeline.append(dict(second=second, owned_g=owned, pending_g=whole,
                             remainder_86400=fraction, simulated_issued_g=issued))
    return timeline


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest='scenario', required=True)
    jury = commands.add_parser('panel', help='try advisory majority and recusals using synthetic labels')
    jury.add_argument('--parties', nargs=2, required=True, metavar=('PUBLISHER', 'WORKER'))
    jury.add_argument('--related', nargs='*', default=[], help='upstream, downstream and other conflicts')
    jury.add_argument('--seats', nargs='+', required=True, help='preselected panel, before recusals')
    jury.add_argument('--funding', type=int, required=True, help='publisher funding only, in G')
    jury.add_argument('--vote', dest='votes', action='append', nargs=3, default=[],
                      metavar=('VOTER', 'REFUND_G', 'SYNTHETIC_REASON'))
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
        result = panel(**args) if scenario == 'panel' else income(**args)
    except ValueError as exc:
        parser.error(str(exc))
    print(json.dumps({'simulation_only': True, scenario: result}, indent=2))


if __name__ == '__main__':
    main()
