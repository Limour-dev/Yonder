-- Only new roots enter this queue. No backfill from content, hashes or older events.
CREATE TABLE original_lives (
    root_id INTEGER PRIMARY KEY REFERENCES events(id),
    born INTEGER NOT NULL,
    state TEXT NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting','held','clearing','gone')),
    parcel_proof BLOB
) STRICT;
CREATE INDEX due_originals ON original_lives(born,root_id) WHERE state IN ('waiting','clearing');
CREATE TRIGGER original_birth BEFORE INSERT ON original_lives
WHEN NEW.born IS NOT (SELECT created_at FROM events WHERE id=NEW.root_id)
  OR EXISTS (SELECT 1 FROM original_uses WHERE event_id=NEW.root_id)
BEGIN SELECT RAISE(ABORT,'invalid birth'); END;
CREATE TRIGGER retain_birth BEFORE DELETE ON original_lives BEGIN SELECT RAISE(ABORT,'immutable birth'); END;
CREATE TRIGGER fixed_birth BEFORE UPDATE OF root_id,born,parcel_proof ON original_lives
BEGIN SELECT RAISE(ABORT,'immutable birth'); END;
CREATE TRIGGER fixed_loss BEFORE UPDATE OF state ON original_lives
WHEN OLD.state!='waiting' AND NOT (OLD.state='clearing' AND NEW.state='gone')
BEGIN SELECT RAISE(ABORT,'irreversible loss'); END;
-- The immediate source is private provenance. Resolve it once, not on every read.
CREATE TABLE original_uses (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    source_id INTEGER NOT NULL REFERENCES events(id) CHECK(source_id < event_id),
    root_id INTEGER NOT NULL REFERENCES events(id) CHECK(root_id <= source_id)
) STRICT;
CREATE INDEX uses_by_root ON original_uses(root_id,event_id);
CREATE TRIGGER new_use BEFORE INSERT ON original_uses WHEN EXISTS (
    SELECT 1 FROM events WHERE id=NEW.event_id
) OR NEW.root_id<>coalesce((SELECT root_id FROM original_uses WHERE event_id=NEW.source_id), NEW.source_id)
   OR NOT EXISTS (SELECT 1 FROM originals WHERE event_id=NEW.root_id AND offset=0)
   OR EXISTS (SELECT 1 FROM original_lives WHERE root_id=NEW.root_id AND state IN ('clearing','gone'))
BEGIN SELECT RAISE(ABORT,'invalid original use'); END;
CREATE TRIGGER fixed_use BEFORE UPDATE ON original_uses BEGIN SELECT RAISE(ABORT,'immutable original'); END;
CREATE TRIGGER retain_use BEFORE DELETE ON original_uses BEGIN SELECT RAISE(ABORT,'immutable original'); END;

-- Audience checks and download handles always see the new event, never its root.
CREATE VIEW text_blocks AS SELECT * FROM originals UNION ALL
    SELECT u.event_id,b.offset,b.content FROM original_uses u JOIN originals b ON b.event_id=u.root_id;
CREATE VIEW text_claims AS SELECT * FROM claims UNION ALL
    SELECT u.event_id,c.offset,c.relation_id,c.bindings FROM original_uses u JOIN claims c ON c.event_id=u.root_id;
DROP VIEW mentions;
CREATE VIEW mentions AS WITH positions AS (
    SELECT * FROM original_references UNION ALL
    SELECT u.event_id,r.offset,r.address_id,r.paragraph,r.selection,r.note_number
    FROM original_uses u JOIN original_references r ON r.event_id=u.root_id WHERE r.offset IS NOT NULL
) SELECT event_id,offset,kind,node_id,guild_id,object_id,paragraph,note_number,selection
    FROM positions JOIN object_addresses ON id=address_id;
-- The envelope remains a stable position for replies and offline readers.
DROP VIEW IF EXISTS letters;
CREATE VIEW letters AS SELECT * FROM messages m WHERE EXISTS (
    SELECT 1 FROM originals WHERE event_id=m.message_id AND offset=0
    UNION ALL SELECT 1 FROM original_uses WHERE event_id=m.message_id
    UNION ALL SELECT 1 FROM original_lives WHERE root_id=m.message_id
);
