"""Once, offline: python3 -m tools.upgrade GUILD_DIRECTORY (v101–v109 → v110)."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from yonder import audit, genesis, originals, ownership, store


def upgrade(directory):
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with ownership.exclusive(directory), closing(sqlite3.connect(uri, uri=True)) as db:
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=OFF')  # Rebuild referenced tables inside one transaction.
        db.execute('BEGIN IMMEDIATE')
        version = db.execute('PRAGMA user_version').fetchone()[0]
        if store.SCHEMA_VERSION != 110 or version not in range(101, 110):
            raise ValueError('expected v101–v109 guild and v110 code')
        node, guild = db.execute('SELECT node_id,guild_id FROM genesis').fetchone()
        ownership.require_active(directory, dict(node_id=f'{node:016x}', guild_id=f'{guild:016x}'))
        store.check_rules(db)
        store.check_database(db)
        # This trial has no old commissions. Never rewrite signed terms or existing locks.
        if db.execute('SELECT 1 FROM tasks LIMIT 1').fetchone():
            raise ValueError('existing commissions require separate settlement before conversion')
        if any(r['name'] == 'share_credit' for r in db.execute('PRAGMA table_info(profiles)')):
            db.execute('ALTER TABLE profiles DROP COLUMN share_credit')
        tables = {'contracts', 'extensions', 'delegations'}
        db.execute('DROP TABLE contracts')
        db.execute('DROP TABLE extensions')
        db.execute('DROP TABLE delegations')
        if version < 108:
            tables.add('article_drafts')
        if version < 107:
            tables.update(('article_citations', 'revision_notices'))
            db.execute('CREATE TEMP TABLE notices AS SELECT * FROM revision_notices')
            db.execute('DROP TABLE revision_notices')
            db.execute('DROP INDEX article_backlinks')
        if version < 106:
            tables.add('space_drafts')
        if version < 105:
            tables.add('draft_grants')
        if version < 104:
            tables.update(('events', 'drafts', 'guild_drafts', 'draft_paragraphs', 'draft_citations'))
            db.execute('CREATE TEMP TABLE receipts AS SELECT rowid,* FROM events')
            db.execute('DROP TABLE events')
        if version == 103:
            db.execute('CREATE TEMP TABLE old_drafts AS SELECT * FROM drafts')
            db.execute('DROP TABLE drafts')
        elif version < 103:
            tables.add('spaces')
            db.execute('CREATE TEMP TABLE old_spaces AS SELECT * FROM spaces')
            db.execute('DROP TABLE spaces')
            # Brief n was always written against n-1. Preserve each exact event as a private draft.
            db.execute('''CREATE TEMP TABLE old_drafts AS
                          SELECT brief_id,space_id,lag(brief_id) OVER (PARTITION BY space_id ORDER BY revision),body_bytes
                          FROM space_briefs''')
            db.execute('DROP TABLE space_briefs')
            db.execute('DROP TABLE brief_watches')  # Private watch/mark receipts remain in events.
        if version == 101:
            tables.update(('letters', 'chat_blocks', 'unread_mail'))
        with closing(sqlite3.connect(':memory:')) as schema:
            schema.executescript(Path(genesis.__file__).with_name('schema.sql').read_text(encoding='utf8'))
            genesis.install_guards(schema)
            for name, table, sql in schema.execute('SELECT name,tbl_name,sql FROM sqlite_schema WHERE sql IS NOT NULL ORDER BY rowid'):
                if table in tables or name == 'extension_events':
                    db.execute(sql)
        if version < 103:
            db.execute('INSERT INTO spaces SELECT * FROM old_spaces')
        if version < 104:
            db.execute('''INSERT INTO events(rowid,id,actor,credential_id,action,request_key,request_hash,
                                              object_id,created_at,result) SELECT * FROM receipts''')
            db.execute('INSERT INTO drafts(draft_id,space_id,parent_draft_id,body_bytes) SELECT * FROM old_drafts')
            for draft, in db.execute('SELECT draft_id FROM drafts'):
                originals.index_paragraphs(db, draft, draft=True)
        if version < 106:
            db.execute("INSERT INTO space_drafts SELECT draft_id,'continue',draft_id FROM drafts")
        if version < 107:
            db.execute('''INSERT INTO article_citations
                          SELECT a.article_id,0,a.cite_id,NULL,
                                 CASE r.kind WHEN 0 THEN 'revision' WHEN 1 THEN 'response' ELSE 'citation' END,
                                 p.cite_post_id
                          FROM articles a LEFT JOIN article_relations r USING(article_id)
                          LEFT JOIN article_post_sources p USING(article_id) WHERE a.cite_id IS NOT NULL''')
            db.execute('INSERT INTO revision_notices SELECT * FROM notices')
            db.execute('DROP TABLE article_relations')
            db.execute('DROP TABLE article_post_sources')
            db.execute('ALTER TABLE articles DROP COLUMN cite_id')
        store.check_database(db)
        audit.verify(db)
        db.execute('PRAGMA user_version=110')
        db.commit()


if __name__ == '__main__':
    upgrade(Path(sys.argv[1]))
