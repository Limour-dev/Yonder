"""Local write-only addresses. No sender directory, subscriptions or read receipts."""
from contextlib import closing
import hashlib
import secrets
import sqlite3
import sys

from . import references, settings


def commands(actions):
    actions.add_parser('address', help='issue an independent local address')
    actions.add_parser('addresses', help='list open address codes, not their secrets')
    actions.add_parser('close', help='close one address').add_argument('handle', metavar='CODE')
    actions.add_parser('send', help='stdin: address on its own line, then letter')
    actions.add_parser('inbox', help='list local letters without opening them')
    actions.add_parser('read', help='open a local letter').add_argument('letter', metavar='CODE')


def mailbox(clock):
    # A newly settled home, even under a reused name, cannot open old mail.
    with clock:
        clock.execute('BEGIN IMMEDIATE')
        clock.execute('CREATE TABLE IF NOT EXISTS mailbox(id TEXT PRIMARY KEY) STRICT')
        row = clock.execute('SELECT id FROM mailbox').fetchone()
        if row:
            return row[0]
        token = secrets.token_hex(32)
        clock.execute('INSERT INTO mailbox VALUES (?)', (token,))
        return token


def accepting(home):
    try:
        settings.private(home, directory=True)
        settings.private(home / 'resident', directory=True)
        return settings.config(home / 'resident')['post']
    except (ValueError, OSError):
        return False


def run(args, clock, home):
    if args.choice == 'send':
        address, sep, body = sys.stdin.buffer.read().partition(b'\n')
        if not sep or not body:
            raise ValueError('expected address and a nonempty letter')
        body = body.decode('utf8')
    owner = mailbox(clock) if args.choice != 'send' else None
    root = home / 'resident'
    if args.choice == 'close':
        handle, = references.lookup(root, args.handle, 'A', owner)
    if args.choice == 'read':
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
        if args.choice == 'address':
            token = secrets.token_urlsafe(32)
            handle = secrets.token_hex(8)
            db.execute('INSERT INTO addresses VALUES (?,?,?,?)',
                       (handle, hashlib.sha256(token.encode()).digest(), owner, home.name))
            with references.book(root, writing=True) as book:
                return dict(handle=references.intern(book, 'A', owner, handle), address=token)
        if args.choice == 'addresses':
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
            if not route or not accepting(home.parent / route[0]):
                raise ValueError('address unavailable')
            db.execute('INSERT INTO letters VALUES (?,?,?,?)', (secrets.token_hex(16), route[1], route[2], body))
            return 'delivered'
        if args.choice == 'inbox':
            with references.book(root, writing=True) as book:
                return [dict(letter=references.intern(book, 'N', owner, i), handle=references.intern(book, 'A', owner, h))
                        for i, h in db.execute('SELECT id,handle FROM letters WHERE owner=? ORDER BY rowid', (owner,))]
        row = db.execute('SELECT body FROM letters WHERE owner=? AND id=?', (owner, letter)).fetchone()
        if not row:
            raise ValueError('no such letter')
        return row[0]
