"""Read-only access to originals left in the retired local post."""
from contextlib import closing
import sqlite3

from . import references, settings, store


def commands(actions):
    listing = actions.add_parser('list', help='list historical local letters')
    listing.add_argument('object', choices=('letters',))
    actions.add_parser('read', help='open a historical letter or wake session').add_argument('letter', metavar='CODE')


def run(args, resident, home):
    root = home / 'resident'
    owner = store.identity(resident)
    path = home.parent.parent / '.habitat-post.db'
    try:
        settings.private(path)
    except FileNotFoundError:
        if args.choice == 'list':
            return []
        raise ValueError('no archive') from None
    with closing(sqlite3.connect(path.as_uri() + '?mode=ro', uri=True)) as db:
        if args.choice == 'list':
            with references.book(root, writing=True) as book:
                return [dict(letter=references.intern(book, 'N', owner, i)) for i, in db.execute(
                    'SELECT id FROM letters WHERE owner=? ORDER BY rowid', (owner,))]
        letter, = references.lookup(root, args.letter, 'N', owner)
        row = db.execute('SELECT body FROM letters WHERE owner=? AND id=?', (owner, letter)).fetchone()
        if not row:
            raise ValueError('no such letter')
        return row[0]
