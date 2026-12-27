"""One offline, atomic v119 → v120 conversion: python -m yonder.convert_references DIRECTORY."""
from contextlib import closing
from pathlib import Path
import sqlite3
import sys

from . import ownership, references, store


def convert(directory):
    path = directory.resolve() / store.DB_NAME
    with ownership.exclusive(directory), closing(sqlite3.connect(path.as_uri() + '?mode=rw', uri=True)) as db:
        # SQLite's table rebuild procedure: disable cascades, then verify all FKs
        # inside the same transaction. Never use executescript (implicit COMMIT).
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('BEGIN IMMEDIATE')
        if db.execute('PRAGMA user_version').fetchone() != (119,) or store.SCHEMA_VERSION != 120:
            raise ValueError('expected schema 119 and converter for 120')
        store.check_rules(db)
        store.check_database(db)
        schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf8')

        def table(name):
            start = schema.index('CREATE TABLE ' + name + ' (')
            return schema[start:schema.index(';', start)]

        for obj in ('VIEW mentions', 'TRIGGER remove_mentions', 'TRIGGER release_address', 'INDEX by_target'):
            db.execute('DROP ' + obj)
        db.execute('ALTER TABLE original_references RENAME TO inline_refs')
        ddl = references.schema('main')
        statement = ''
        for line in ddl[ddl.index('CREATE TABLE main.original_references'):ddl.index('CREATE TRIGGER main.fixed_address')].splitlines(True):
            statement += line
            if sqlite3.complete_statement(statement):
                db.execute(statement)
                statement = ''
        db.execute('''INSERT INTO original_references(event_id,offset,address_id)
                      SELECT event_id,offset,address_id FROM inline_refs''')
        db.execute('DROP TABLE inline_refs')
        db.execute(table('article_relations'))
        db.execute('''INSERT INTO article_relations SELECT article_id,position,source_id,relation
                      FROM article_citations WHERE relation IN ('revision','response')''')
        # Use IDs as registered, not live targets. Two addresses on the same note
        # retain their association. A discussion had one unnumbered source pair.
        db.execute('''CREATE TEMP VIEW detached(event,number,kind,target,paragraph) AS
            SELECT article_id,position+1,'D',source_id,paragraph FROM article_citations
            UNION ALL SELECT article_id,position+1,'P',cite_post_id,NULL FROM article_citations WHERE cite_post_id IS NOT NULL
            UNION ALL SELECT post_id,0,'D',cite_article_id,NULL FROM discussion_posts WHERE cite_article_id IS NOT NULL
            UNION ALL SELECT post_id,0,'P',cite_post_id,NULL FROM discussion_posts WHERE cite_post_id IS NOT NULL''')
        db.execute('''INSERT INTO object_addresses(kind,node_id,guild_id,object_id)
                      SELECT kind,node_id,guild_id,target FROM detached CROSS JOIN genesis WHERE true
                      ON CONFLICT(kind,node_id,guild_id,object_id) DO NOTHING''')
        db.execute('''INSERT INTO original_references(event_id,note_number,address_id,paragraph)
                      SELECT event,number,id,paragraph FROM detached CROSS JOIN genesis
                      JOIN object_addresses USING(kind,node_id,guild_id) WHERE object_id=target''')
        if db.execute('SELECT count(*) FROM detached').fetchone() != db.execute(
                'SELECT count(*) FROM original_references WHERE offset IS NULL').fetchone():
            raise ValueError('incomplete detached references')
        db.execute('DROP VIEW detached')
        db.execute('DROP TABLE article_citations')
        db.execute('CREATE INDEX article_backlinks ON article_relations(source_id,article_id)')
        db.execute(table('discussion_posts').replace('CREATE TABLE discussion_posts', 'CREATE TABLE posts'))
        db.execute('''INSERT INTO posts SELECT post_id,discussion_id,reply_to_id,author,posted_at,body_bytes,
                      paragraph,withdrawn_id FROM discussion_posts''')
        db.execute('DROP TABLE discussion_posts')
        db.execute('ALTER TABLE posts RENAME TO discussion_posts')
        db.execute('PRAGMA user_version=120')
        store.check_database(db)
        db.commit()


if __name__ == '__main__':
    convert(Path(sys.argv[1]))
