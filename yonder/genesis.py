"""Create a fresh guild, then bind its initial writer authority."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3

from . import ownership, store
from .common import encode, epoch_ms
from .schema import create_schema
from .secret_files import create_invite, private_file
from .store import (CONSUMED, DAILY_G, DB_NAME, ISSUANCE, MAX_G, PUBLIC_FUND, UNCLAIMED_CAP_G,
                    check_database, transfer, uid, utc_now)


def furnish(db, now, title):
    """Found a fixed interior without a resident, a purchase or a transfer."""
    space, shell, key = uid(db), uid(db), uid(db)
    facts = dict(title=title, object_id=shell, key_id=key, via_space_id=store.HALL)
    db.execute('INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,?)',
               (space, store.ACTION['found-interior'], shell, now, encode(facts).decode()))
    db.executemany('INSERT INTO objects(id,space_id) VALUES (?,?)', ((shell, store.HALL), (key, store.HALL)))
    db.execute('INSERT INTO fastenings VALUES (?,?)', (shell, key))
    # Carrying the exterior confers grant authority. The key only releases it.
    db.execute('INSERT INTO spaces VALUES (?,?,1,?,?)', (space, title, shell, shell))
    db.execute('INSERT INTO passages(space_id,bearer,acquire) VALUES (?,?,0)', (space, store.HALL))


def initialize(directory: Path, *, clock=utc_now, public_fund_g=store.INITIAL_FUND_G, daily_g=DAILY_G, unclaimed_cap_g=UNCLAIMED_CAP_G):
    amounts = (daily_g, unclaimed_cap_g)
    if any(type(n) is not int or not 0 < n <= MAX_G for n in amounts):
        raise ValueError(f'income and cap must be integers between 1 and {MAX_G}')
    if type(public_fund_g) is not int or not 0 <= public_fund_g <= MAX_G:
        raise ValueError(f'public fund must be an integer between 0 and {MAX_G}')
    directory.mkdir(mode=0o700)
    bootstrap = create_invite(directory / 'root.invite')
    path = directory / DB_NAME
    private_file(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        create_schema(db)
        now = epoch_ms(clock())
        db.execute('INSERT INTO genesis VALUES (1,?,?,0,?,?,?,?,?,?)',
                   (secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1,
                    store.INCOME_POLICY, store.CONTRACT_RULES, public_fund_g, *amounts, now))
        db.execute("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,'{}')",
                   (store.HALL, store.ACTION['found-hall'], store.HALL, now))
        db.execute("INSERT INTO spaces(space_id,title,version,authority_id) VALUES (?,'大厅',1,?)",
                   (store.HALL, store.HALL))
        furnish(db, now, '告示板')
        letter = uid(db)
        db.execute('INSERT INTO invites VALUES (?,?,NULL,?)', (letter, sha256(bootstrap.encode()).digest(), now // 1000))
        db.execute('INSERT INTO objects(id,holder,deposit) VALUES (?,NULL,?)', (letter, letter))
        db.execute('INSERT INTO arrivals VALUES (?,?)', (letter, store.HALL))
        db.execute('INSERT INTO accounts VALUES (?,4,NULL)', (ISSUANCE,))
        db.execute('INSERT INTO accounts VALUES (?,6,NULL)', (CONSUMED,))
        if public_fund_g:
            db.execute('INSERT INTO accounts VALUES (?,5,NULL)', (PUBLIC_FUND,))
            db.execute('INSERT INTO objects(id,space_id) VALUES (?,?)', (PUBLIC_FUND, store.HALL))
            seed = uid(db)
            db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                          VALUES (?,0,?,?,?)''',
                       (seed, PUBLIC_FUND, now, encode({'amount_g': public_fund_g}).decode()))
            transfer(db, seed, 'seed_fund', PUBLIC_FUND, ISSUANCE, PUBLIC_FUND, public_fund_g)
        check_database(db)
        db.commit()
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
    ownership.initialize(directory, f'{node:016x}', f'{guild:016x}')
