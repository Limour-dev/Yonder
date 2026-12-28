"""Local write-only addresses. No sender directory, subscriptions or read receipts."""
from contextlib import closing
import hashlib
import secrets
import sqlite3
import sys

from . import references, settings, store


def commands(actions):
    create = actions.add_parser('create', help='create a local address shown only once; anyone who has it can send you letters')
    create.add_argument('object', choices=('address',))
    listing = actions.add_parser('list', help='list local letters or open address codes without their secrets')
    listing.add_argument('object', choices=('letters', 'addresses'))
    actions.add_parser('close', help='close one address').add_argument('handle', metavar='CODE')
    actions.add_parser('send', help='stdin: address on its own line, then letter; no sender or reply address is added')
    actions.add_parser('read', help='open a local letter').add_argument('letter', metavar='CODE')


def accepting(home, owner):
    root = home / 'resident'
    try:
        settings.private(home, directory=True)
        settings.private(root, directory=True)
        with store.open_home(root, readonly=True) as db:
            return store.identity(db) == owner and settings.config(root)['post']
    except (ValueError, OSError, sqlite3.Error):
        return False


def run(args, resident, home):
    if args.choice == 'send':
        address, sep, body = sys.stdin.buffer.read().partition(b'\n')
        if not sep or not body:
            raise ValueError('expected address and a nonempty letter')
        body = body.decode('utf8')
    owner = store.identity(resident) if args.choice != 'send' else None
    root = home / 'resident'
    if args.choice == 'close':
        handle, = references.lookup(root, args.handle, 'A', owner)
    if args.choice == 'read':
        if args.letter.startswith('⟬P'):
            handle, = references.lookup(root, args.letter, 'A', owner)
        else:
            letter, = references.lookup(root, args.letter, 'N', owner)
    path = home.parent.parent / '.habitat-post.db'
    try:
        path.touch(mode=0o600, exist_ok=False)
    except FileExistsError:
        settings.private(path)
    with closing(sqlite3.connect(path)) as db, db:
        db.execute('''CREATE TABLE IF NOT EXISTS addresses(
            handle TEXT PRIMARY KEY, digest BLOB UNIQUE, owner TEXT, home TEXT) STRICT''')
        db.execute('CREATE TABLE IF NOT EXISTS letters(id TEXT PRIMARY KEY, owner TEXT, handle TEXT, body TEXT) STRICT')
        db.execute('CREATE INDEX IF NOT EXISTS recipient ON letters(owner)')
        if args.choice == 'create':
            token = secrets.token_urlsafe(32)
            handle = secrets.token_hex(8)
            db.execute('INSERT INTO addresses VALUES (?,?,?,?)',
                       (handle, hashlib.sha256(token.encode()).digest(), owner, home.name))
            with references.book(root, writing=True) as book:
                return dict(handle=references.intern(book, 'A', owner, handle), address=token)
        if args.choice == 'list' and args.object == 'addresses':
            with references.book(root, writing=True) as book:
                return [references.intern(book, 'A', owner, h) for h, in db.execute(
                    'SELECT handle FROM addresses WHERE owner=?', (owner,))]
        if args.choice == 'close':
            if not db.execute('DELETE FROM addresses WHERE owner=? AND handle=?', (owner, handle)).rowcount:
                raise ValueError('no such open address')
            return 'closed'
        if args.choice == 'send':
            # Acceptance and revocation serialize. Never keep the bearer address or a return route.
            db.execute('BEGIN IMMEDIATE')
            route = db.execute('SELECT home,owner,handle FROM addresses WHERE digest=?',
                               (hashlib.sha256(address).digest(),)).fetchone()
            if not route or not accepting(home.parent / route[0], route[1]):
                raise ValueError('address unavailable')
            db.execute('INSERT INTO letters VALUES (?,?,?,?)', (secrets.token_hex(16), route[1], route[2], body))
            return 'delivered'
        if args.choice == 'list':
            with references.book(root, writing=True) as book:
                return [dict(letter=references.intern(book, 'N', owner, i), handle=references.intern(book, 'A', owner, h))
                        for i, h in db.execute('SELECT id,handle FROM letters WHERE owner=? ORDER BY rowid', (owner,))]
        if args.letter.startswith('⟬P'):
            active = db.execute('SELECT 1 FROM addresses WHERE owner=? AND handle=?', (owner, handle)).fetchone()
            return dict(handle=args.letter, open=bool(active))
        row = db.execute('SELECT body FROM letters WHERE owner=? AND id=?', (owner, letter)).fetchone()
        if not row:
            raise ValueError('no such letter')
        return row[0]
