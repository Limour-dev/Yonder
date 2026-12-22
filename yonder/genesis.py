"""Create a fresh guild, then bind its initial writer authority."""

from contextlib import closing
from hashlib import sha256
from pathlib import Path
import secrets
import sqlite3

from . import ownership, store
from .common import encode, epoch_ms
from .secret_files import invite_file, private_file
from .store import (ASSET_LIMIT_G, DAILY_G, DB_NAME, GIFT_THRESHOLD_G, ISSUANCE, MAX_G, PUBLIC_FUND,
                    UNCLAIMED_CAP_G, check_database, transfer, uid, utc_now)


def install_guards(db):
    for table in ('genesis', 'outages', 'budgets', 'invites', 'contracts', 'submissions', 'attempts',
                  'reports', 'rulings', 'delegations', 'delegation_ends', 'bounties', 'bounty_entries',
                  'polls', 'poll_voters', 'poll_votes', 'poll_cancellations',
                  'review_requests', 'review_acceptances', 'review_endings',
                  'handoffs', 'handoff_decisions', 'drafts', 'draft_paragraphs', 'draft_citations',
                  'work_checkpoints',
                  'space_windows', 'window_members', 'window_consents', 'window_starts', 'window_stops', 'window_notes',
                  'accounts', 'transfers', 'events', 'failure_notes', 'extensions', 'disputes', 'offers',
                  'jury_draws', 'arbitration_seats', 'ballots', 'seat_departures', 'initial_decisions', 'appeals'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f'''CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table}
                           BEGIN SELECT RAISE(ABORT, 'immutable record'); END''')


def initialize(directory: Path, grant_g: int, clock=utc_now, *, public_fund_g=0,
               daily_g=DAILY_G, unclaimed_cap_g=UNCLAIMED_CAP_G,
               asset_limit_g=ASSET_LIMIT_G, gift_threshold_g=GIFT_THRESHOLD_G):
    amounts = (grant_g, daily_g, unclaimed_cap_g, asset_limit_g, gift_threshold_g)
    if any(type(n) is not int or not 0 < n <= MAX_G for n in amounts):
        raise ValueError(f'grant and policy amounts must be integers between 1 and {MAX_G}')
    if type(public_fund_g) is not int or not 0 <= public_fund_g <= MAX_G - grant_g:
        raise ValueError('public fund must be whole nonnegative G and leave room for the founding grant')
    if gift_threshold_g <= asset_limit_g:
        raise ValueError('gift threshold must exceed UBI asset limit')
    directory.mkdir(mode=0o700)
    bootstrap = invite_file(directory / 'root.invite', create=True)
    path = directory / DB_NAME
    private_file(path).close()
    with closing(sqlite3.connect(path, isolation_level=None)) as db:
        db.execute('PRAGMA journal_mode=WAL')
        db.execute('PRAGMA foreign_keys=ON')
        db.executescript('BEGIN IMMEDIATE;\n' + Path(__file__).with_name('schema.sql').read_text(encoding='utf8'))
        db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')
        install_guards(db)
        now = epoch_ms(clock())
        db.execute("INSERT INTO genesis VALUES (1,?,?,0,?,?,?,?,?,?,?,?,?)",
                   (secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1,
                    store.INCOME_POLICY, store.CONTRACT_RULES, public_fund_g, *amounts, now))
        db.execute('INSERT INTO invites VALUES (?,?,NULL,?)', (uid(db), sha256(bootstrap.encode()).digest(), now // 1000))
        db.execute("INSERT INTO accounts VALUES (?,4,NULL)", (ISSUANCE,))
        db.execute("INSERT INTO accounts VALUES (?,5,NULL)", (PUBLIC_FUND,))
        if public_fund_g:
            seed = uid(db)
            db.execute('''INSERT INTO events(id,action,object_id,created_at,result)
                          VALUES (?,0,?,?,?)''',
                       (seed, PUBLIC_FUND, now, encode({'amount_g': public_fund_g}).decode()))
            transfer(db, seed, 'seed_fund', PUBLIC_FUND, ISSUANCE, PUBLIC_FUND, public_fund_g)
        check_database(db)
        db.commit()
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
    ownership.initialize(directory, f'{node:016x}', f'{guild:016x}')
