"""Read snapshots must remain stable across concurrent notice writes and WAL checkpoints."""
import argparse
from .capacity import connect, guild, inspect_guild, invoke, seed


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--posts', type=int, default=256)
    parser.add_argument('--history', type=int, default=0)
    parser.add_argument('--pin-reader', action='store_true')
    args = parser.parse_args()
    if not (2 <= args.posts <= 1000 and 0 <= args.history <= 10000):
        parser.error('use 2..1000 posts and 0..10000 historical payments')
    with guild() as (path, a, b):
        seed(path, a, b, args.history)
        with connect(path, readonly=True) as reader, connect(path) as writer:
            if args.pin_reader:
                reader.execute('BEGIN')
            count = lambda: reader.execute('SELECT count(*) FROM published').fetchone()[0]
            initial = count()
            for i in range(args.posts):
                invoke(path, a, 'publish-article', dict(share_with_guild=True, title='Map', body=str(i)), str(i))
            print('passive:', tuple(writer.execute('PRAGMA wal_checkpoint(PASSIVE)').fetchone()))
            if count() != initial + (0 if args.pin_reader else args.posts):
                raise AssertionError('inconsistent read snapshot')
            reader.rollback()
            if count() != initial + args.posts or writer.execute('PRAGMA wal_checkpoint(TRUNCATE)').fetchone()[0]:
                raise AssertionError('checkpoint failed')
        inspect_guild(path)


if __name__ == '__main__':
    main()
