"""Measure shelf and review reads by distinct members during publication in a disposable guild."""
import argparse
from .capacity import guild, inspect_guild, invoke, join, key_hash, mixed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--members', type=int, default=100)
    parser.add_argument('--visitors', type=int, default=32)
    parser.add_argument('--unrelated', type=int, default=100)
    parser.add_argument('--pattern', choices=('burst', 'staggered'), default='burst')
    args = parser.parse_args()
    if not (2 <= args.members <= 1000 and 0 <= args.visitors < args.members and 0 <= args.unrelated <= 10000):
        parser.error('use 2..1000 members, fewer visitors and 0..10000 unrelated notices')
    with guild(members=args.members) as (path, a, b):
        readers = [b]
        for _ in range(args.members - 2):
            readers.append(key_hash())
            join(path, a, readers[-1])
        for i in range(args.unrelated):
            invoke(path, a, 'publish-article', dict(share_with_guild=True, title='Map', body=str(i)), str(i))
        mixed(path, a, readers[:args.visitors], 8, stagger=args.pattern == 'staggered')
        inspect_guild(path)


if __name__ == '__main__':
    main()
