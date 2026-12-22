"""One owner for the validation and handling of each authenticated operation."""

from . import (attempts, board, bounties, contracts, dashboard, delegation, disputes, economy,
               experiments, fund, handoffs, library, manuscripts, members, memory, moderation, names, opportunities,
               peer_review, polls, relay, social, spaces, wait_sources, windows, work_items)


def index(*domains):
    owners = {}
    for domain in domains:
        for action in domain.FIELDS:
            if action in owners:
                raise ValueError(f'duplicate action: {action}')
            owners[action] = domain
    return owners


# Transient operations share authentication and validation, but never write a
# receipt or project stored deadlines.
BY_ACTION = index(library, memory, social, peer_review, handoffs, polls, spaces, manuscripts, experiments, windows, work_items,
                  relay, wait_sources, dashboard, members, names, moderation, board, contracts, attempts,
                  delegation, opportunities, economy, bounties, fund, disputes)
TRANSIENT = {action: owner for action, owner in BY_ACTION.items() if owner in (relay, wait_sources)}
