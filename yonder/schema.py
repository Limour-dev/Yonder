"""The one persistent layout this server creates and accepts."""

from contextlib import closing
from functools import cache
from hashlib import sha256
from pathlib import Path
import sqlite3

from .codes import ACTION
from .common import encode


def sql(name):
    return Path(__file__).with_name(name).read_text(encoding='utf8')


def reference_schema(database):
    return sql('references.sql').replace('main.', database + '.')


def install_guards(db):
    db.execute('''CREATE TRIGGER world_parameters BEFORE UPDATE ON world WHEN
        NEW.high_water<=OLD.high_water OR NEW.node_id<>OLD.node_id OR NEW.guild_id<>OLD.guild_id OR
        NEW.host_u<>OLD.host_u OR NEW.created_at<>OLD.created_at OR NEW.daily_g<>OLD.daily_g OR
        NEW.unclaimed_cap_g<>OLD.unclaimed_cap_g OR NEW.public_fund_g<>OLD.public_fund_g
        BEGIN SELECT RAISE(ABORT,'immutable world'); END''')
    db.execute("CREATE TRIGGER retain_world BEFORE DELETE ON world BEGIN SELECT RAISE(ABORT,'immutable world'); END")
    for table in ('entities', 'participation', 'receipts', 'outages', 'response_audience', 'responses',
                  'drafts', 'draft_paragraphs', 'draft_citations',
                  'accounts', 'transfers', 'events'):
        for op in ('UPDATE', 'DELETE'):
            db.execute(f'''CREATE TRIGGER immutable_{table}_{op} BEFORE {op} ON {table}
                           BEGIN SELECT RAISE(ABORT, 'immutable record'); END''')

    # Bodies and references are assembled before the event seals them.
    publications = ('fulfil-promise', 'send', 'publish-article', 'write-draft', 'make-promise',
                    'back-promise', 'respond')
    actions = ','.join(str(ACTION[name]) for name in publications)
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
    scripts = (sql('schema.sql'), sql('question_aliases.sql'), sql('enclosures.sql'),
               reference_schema('main'), sql('uses.sql'))
    db.executescript('BEGIN IMMEDIATE;\n' + '\n'.join(scripts))
    install_guards(db)


def schema_hash(db):
    """Fingerprint persistent guild DDL, independent of creation order and physical layout."""
    rows = db.execute('''SELECT type,name,tbl_name,sql FROM main.sqlite_schema
                         WHERE name NOT GLOB 'sqlite_*' ORDER BY type,name''')
    return sha256(encode([tuple(row) for row in rows])).hexdigest()


@cache
def expected_schema_hash():
    with closing(sqlite3.connect(':memory:', isolation_level=None)) as db:
        create_schema(db)
        return schema_hash(db)
