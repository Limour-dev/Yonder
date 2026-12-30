-- The immediate source is private provenance. Resolve it once, not on every read.
CREATE TABLE original_uses (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    source_id INTEGER NOT NULL REFERENCES events(id) CHECK(source_id < event_id),
    root_id INTEGER NOT NULL CHECK(root_id <= source_id),
    first_block INTEGER NOT NULL DEFAULT 0 CHECK(first_block=0),
    FOREIGN KEY(root_id,first_block) REFERENCES originals(event_id,offset)
) STRICT;
CREATE INDEX uses_by_root ON original_uses(root_id,event_id);
CREATE TRIGGER new_use BEFORE INSERT ON original_uses WHEN EXISTS (
    SELECT 1 FROM events WHERE id=NEW.event_id
) OR NEW.root_id<>coalesce((SELECT root_id FROM original_uses WHERE event_id=NEW.source_id), NEW.source_id)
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
    SELECT 1 FROM text_blocks WHERE event_id=m.message_id AND offset=0
);
