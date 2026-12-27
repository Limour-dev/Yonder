"""Isolated one-shot worker. Only the supervisor decides when a wake is due."""
import os
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.residency.delivery import BACKENDS


def main(action, name, target):
    backend = BACKENDS[name]
    root = Path(os.environ.pop('HABITAT_ROOT'))
    if action not in ('probe', 'visit', 'wake'):
        raise ValueError('invalid delivery action')
    prompt = None if action == 'probe' else os.environ.pop('HABITAT_PROMPT')
    if action in ('probe', 'visit'):
        try:
            state = backend.probe(root, target)
        except Exception:
            state = 'unknown'
        if action == 'probe' or state != 'ready':
            print(state if state in ('ready', 'busy') else 'unknown')
            return
    result = backend.deliver(root, target, cwd=Path.cwd(), prompt=prompt, wait=action == 'wake')
    if result is not None:
        raise ValueError('unexpected delivery result')
    if action == 'visit':
        print('accepted')


if __name__ == '__main__':
    main(*sys.argv[1:])
