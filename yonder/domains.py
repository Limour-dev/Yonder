"""One owner for the validation, query and mutation of each migrated action."""

from . import library, memory


def index(*domains):
    owners = {}
    for domain in domains:
        for action in domain.FIELDS:
            if action in owners:
                raise ValueError(f'duplicate action: {action}')
            owners[action] = domain
    return owners


BY_ACTION = index(library, memory)
