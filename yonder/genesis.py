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


def convert_offline(directory: Path):
    """Stopped copies only. No conversion from either divergent trial schema."""
    from .codes import ACTION, CHOICE, RULE, label
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=OFF')  # Replace both parents in one transaction.
        db.execute('PRAGMA legacy_alter_table=OFF')
        db.execute('BEGIN EXCLUSIVE')
        if db.execute('PRAGMA user_version').fetchone()[0] == 137:
            store.check_rules(db)
            store.check_database(db)
            if db.execute('SELECT 1 FROM rulings LIMIT 1').fetchone():
                raise ValueError('unresolved historical rulings; retain v137')
            if db.execute('''SELECT 1 FROM original_uses u LEFT JOIN original_uses s ON s.event_id=u.source_id
                             WHERE u.root_id<>coalesce(s.root_id,u.source_id) OR NOT EXISTS (
                             SELECT 1 FROM originals WHERE event_id=u.root_id AND offset=0) LIMIT 1''').fetchone():
                raise ValueError('unresolved original provenance')
            upgrade(db)
            return
        if db.execute('PRAGMA user_version').fetchone()[0] != 135:
            raise ValueError('expected schema v135')
        store.check_rules(db)
        store.check_database(db)
        # A stay was not a permanent passage. A revocable offer, a nomination
        # or a limited delegation is not an unconditional grant either.
        if db.execute('''SELECT 1 FROM spaces WHERE maintainer_id IS NOT NULL
                         UNION ALL SELECT 1 FROM space_offers
                         UNION ALL SELECT 1 FROM space_members m
                         WHERE NOT EXISTS (SELECT 1 FROM interiors i WHERE i.space_id=m.space_id)
                         LIMIT 1''').fetchone():
            raise ValueError('unresolved space rights; keep the v135 guild unchanged')

        db.execute('''CREATE TABLE merged (
            space_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
            room_id INTEGER REFERENCES rooms(id),
            title TEXT NOT NULL,
            version INTEGER NOT NULL CHECK (version>0),
            object_id INTEGER UNIQUE REFERENCES objects(id),
            authority_id INTEGER,
            CHECK (space_id<>5 OR (object_id IS NULL AND authority_id IS space_id))
        ) STRICT''')
        db.execute('''INSERT INTO merged SELECT space_id,room_id,title,version,object_id,authority_id
                      FROM spaces LEFT JOIN interiors USING(space_id)''')
        db.execute('DROP TABLE space_offers')
        db.execute('DROP TABLE interiors')
        db.execute('DROP TABLE spaces')
        # SQLite rewrites every incoming reference to interiors on the second rename.
        db.execute('ALTER TABLE merged RENAME TO interiors')
        db.execute('ALTER TABLE interiors RENAME TO spaces')
        db.execute('CREATE INDEX grant_bearers ON spaces(authority_id,space_id)')
        # Never guess at missing receipt fields or silently choose one of two histories.
        if db.execute(f'''SELECT 1 FROM polls p JOIN events e ON e.id=p.poll_id
                WHERE e.actor IS NOT p.proposer_id OR e.created_at IS NOT p.opened_at
                   OR e.action != CASE WHEN p.room_id IS NULL THEN {ACTION['open-space-poll']}
                                      ELSE {ACTION['open-poll']} END
                   OR e.result->>'rule' IS NOT {label('p.rule', RULE)}
                   OR e.result->>'quorum' IS NOT p.quorum
                UNION ALL SELECT 1 FROM poll_votes v JOIN events e ON e.id=v.event_id
                WHERE e.actor IS NOT v.member_id OR e.action!={ACTION['poll-vote']}
                   OR e.object_id!=v.poll_id OR e.result->>'choice' IS NOT {label('v.choice', CHOICE)}
                LIMIT 1''').fetchone():
            raise ValueError('poll and receipt histories disagree')

        schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf8')
        start = schema.index('CREATE TABLE polls (')
        ddl = schema[start:schema.index(';', start)]
        guards = db.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='polls' AND type IN ('index','trigger') AND sql IS NOT NULL").fetchall()
        db.execute(ddl.replace('CREATE TABLE polls ', 'CREATE TABLE reduced_polls '))
        db.execute('''INSERT INTO reduced_polls SELECT poll_id,room_id,space_id,space_version,seq,
                      title,body_bytes,closes_at,previous_poll_id FROM polls''')
        db.execute('DROP TABLE polls')
        db.execute('ALTER TABLE reduced_polls RENAME TO polls')
        for sql, in guards:
            db.execute(sql)
        db.execute('ALTER TABLE poll_votes DROP COLUMN choice')
        upgrade(db)


def upgrade(db):
    from . import audit
    schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf8')
    widen_ledger(db, schema)
    # Do not infer a deadline for any pre-policy root. Install only schema, not births.
    if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='original_lives'").fetchone():
        db.execute('DROP TRIGGER new_use')
        uses = Path(__file__).with_name('uses.sql').read_text(encoding='utf8')
        sql = ''
        for line in uses[:uses.index('CREATE TABLE original_uses')].splitlines(True):
            sql += line
            if sqlite3.complete_statement(sql):
                db.execute(sql)
                sql = ''
        db.execute(uses[uses.index('CREATE TRIGGER new_use'):uses.index('CREATE TRIGGER fixed_use')])
        db.execute('DROP VIEW letters')
        db.execute(uses[uses.index('CREATE VIEW letters'):])
    db.execute('DROP INDEX IF EXISTS duty_changes')
    store.check_database(db)
    audit.verify(db)
    db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')
    db.commit()


def widen_ledger(db, schema):
    """Extend the two codebooks inside the exclusive offline conversion, FKs off.

    Keep append order, including gaps. Views and incoming references must keep
    their original names while each parent is briefly absent.
    """
    db.execute('PRAGMA legacy_alter_table=ON')
    for table in ('events', 'transfers'):
        declaration = 'CREATE TABLE "events"' if table == 'events' else 'CREATE TABLE transfers'
        start = schema.index(declaration)
        ddl = schema[start:schema.index(';', start)]
        guards = db.execute("""SELECT sql FROM sqlite_schema WHERE tbl_name=? AND type IN ('index','trigger')
                               AND sql IS NOT NULL""", (table,)).fetchall()
        db.execute(ddl.replace(declaration, 'CREATE TABLE widened'))
        if table == 'events':
            db.execute('INSERT INTO widened(rowid,id,actor,credential_id,action,request_key,request_hash,object_id,created_at,result) '
                       'SELECT rowid,* FROM events')
        else:
            db.execute('INSERT INTO widened SELECT * FROM transfers')
        db.execute(f'DROP TABLE {table}')
        db.execute(f'ALTER TABLE widened RENAME TO {table}')
        for sql, in guards:
            db.execute(sql)
    db.execute('PRAGMA legacy_alter_table=OFF')
    for line in schema.splitlines():
        if line.startswith('CREATE INDEX accusation_'):
            db.execute(line.replace('CREATE INDEX', 'CREATE INDEX IF NOT EXISTS'))
        if line.startswith('CREATE UNIQUE INDEX eternal_originals'):
            db.execute(line.replace('INDEX', 'INDEX IF NOT EXISTS'))


def install_guards(db):
    for table in ('genesis', 'outages', 'invites', 'reports', 'rulings',
                  'polls', 'poll_voters', 'poll_votes', 'poll_cancellations',
                  'drafts', 'draft_paragraphs', 'draft_citations',
                  'accounts', 'transfers', 'events'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f'''CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table}
                           BEGIN SELECT RAISE(ABORT, 'immutable record'); END''')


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
        from .references import schema
        scripts = ''.join(Path(__file__).with_name(name).read_text(encoding='utf8')
                          for name in ('schema.sql', 'question_aliases.sql', 'enclosures.sql'))
        uses = Path(__file__).with_name('uses.sql').read_text(encoding='utf8')
        db.executescript('BEGIN IMMEDIATE;\n' + scripts + schema('main') + uses)
        db.executemany('INSERT INTO relations VALUES (?,NULL,?,?)',
                       ((key, spec.title, json.dumps(spec.roles, ensure_ascii=False, separators=(',', ':')))
                        for key, spec in FOUNDING.items()))
        db.execute(f'PRAGMA user_version={store.SCHEMA_VERSION}')
        install_guards(db)
        now = epoch_ms(clock())
        db.execute('INSERT INTO genesis VALUES (1,?,?,0,?,?,?,?,?,?)',
                   (secrets.randbelow(2**63 - 1) + 1, secrets.randbelow(2**63 - 1) + 1,
                    store.INCOME_POLICY, store.CONTRACT_RULES, public_fund_g, *amounts, now))
        db.execute("INSERT INTO events(id,action,object_id,created_at,result) VALUES (?,?,?,?,'{}')",
                   (store.HALL, store.ACTION['found-hall'], store.HALL, now))
        db.execute("INSERT INTO spaces(space_id,title,version,authority_id) VALUES (?,'大厅',1,?)",
                   (store.HALL, store.HALL))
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
