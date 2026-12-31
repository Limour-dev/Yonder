"""Create a fresh guild, then bind its initial writer authority."""

from contextlib import closing
import json
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3

from . import ownership, store
from .statements import FOUNDING
from .common import encode, epoch_ms
from .secret_files import create_invite, private_file
from .store import (CONSUMED, DAILY_G, DB_NAME, ISSUANCE, MAX_G, PUBLIC_FUND, UNCLAIMED_CAP_G,
                    check_database, transfer, uid, utc_now)


def install_guards(db):
    for table in ('genesis', 'outages', 'invites', 'polls', 'poll_voters', 'poll_votes',
                  'drafts', 'draft_paragraphs', 'draft_citations',
                  'accounts', 'transfers', 'events'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f'''CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table}
                           BEGIN SELECT RAISE(ABORT, 'immutable record'); END''')

    # Bodies and references are assembled before the event seals them.
    publications = ('fulfil-promise', 'send', 'publish-article', 'write-draft', 'make-promise',
                    'back-promise', 'open-poll', 'open-space-poll', 'poll-vote')
    actions = ','.join(str(store.ACTION[name]) for name in publications)
    for op, ids in (('INSERT', 'NEW.event_id'), ('DELETE', 'OLD.event_id'), ('UPDATE', 'OLD.event_id,NEW.event_id')):
        guard = f'id IN ({ids}) AND (action IN ({actions}) OR id IN (SELECT event_id FROM description_changes))'
        if op == 'DELETE':
            guard += " AND NOT EXISTS (SELECT 1 FROM original_lives WHERE root_id=events.id AND state='clearing')"
        db.execute(f'''CREATE TRIGGER immutable_publication_{op} BEFORE {op} ON originals
                       WHEN EXISTS (SELECT 1 FROM events WHERE {guard})
                       BEGIN SELECT RAISE(ABORT, 'immutable publication'); END''')
        db.execute(f'''CREATE TRIGGER immutable_refs_{op} BEFORE {op} ON original_references
                       WHEN EXISTS (SELECT 1 FROM events WHERE {guard})
                         OR EXISTS (SELECT 1 FROM promises WHERE promise_id IN ({ids}))
                       BEGIN SELECT RAISE(ABORT, 'immutable publication'); END''')


def create_schema(db):
    from .references import schema
    scripts = ''.join(Path(__file__).with_name(name).read_text(encoding='utf8')
                      for name in ('schema.sql', 'question_aliases.sql', 'enclosures.sql'))
    uses = Path(__file__).with_name('uses.sql').read_text(encoding='utf8')
    db.executescript('BEGIN IMMEDIATE;\n' + scripts + schema('main') + uses)
    install_guards(db)
    db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')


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
        db.executemany('INSERT INTO relations VALUES (?,NULL,?,?)',
                       ((key, spec.title, json.dumps(spec.roles, ensure_ascii=False, separators=(',', ':')))
                        for key, spec in FOUNDING.items()))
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
