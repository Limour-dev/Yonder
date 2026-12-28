CREATE TABLE main.object_addresses (
    id INTEGER PRIMARY KEY,
    kind TEXT NOT NULL CHECK(length(kind)=1),
    node_id INTEGER NOT NULL CHECK(node_id>0),
    guild_id INTEGER NOT NULL CHECK(guild_id>0),
    object_id INTEGER NOT NULL CHECK(object_id>0),
    UNIQUE(kind,node_id,guild_id,object_id)
) STRICT;
CREATE TABLE main.original_references (
    event_id INTEGER NOT NULL,
    offset INTEGER CHECK(offset>=0),
    address_id INTEGER NOT NULL REFERENCES object_addresses(id),
    paragraph INTEGER CHECK(paragraph BETWEEN 1 AND 1000000000000000),
    selection TEXT CHECK(selection IS NULL OR paragraph IS NULL),
    -- Earlier editions also had detached notes. Never invent a byte position for one.
    note_number INTEGER CHECK(note_number>=0),
    CHECK ((offset IS NULL) != (note_number IS NULL)),
    UNIQUE(event_id,offset)
) STRICT;
CREATE INDEX main.by_target ON original_references(address_id,event_id);
-- Each role names a byte offset in the original's reference index, not a second copy of the address.
CREATE TABLE main.claims (
    event_id INTEGER NOT NULL,
    offset INTEGER NOT NULL,
    relation_id INTEGER NOT NULL,
    bindings TEXT NOT NULL CHECK(json_valid(bindings)),
    PRIMARY KEY(event_id,offset),
    FOREIGN KEY(event_id,offset) REFERENCES original_references(event_id,offset) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;
CREATE INDEX main.by_relation ON claims(relation_id,event_id,offset);
CREATE VIEW main.mentions AS SELECT event_id,offset,kind,node_id,guild_id,object_id,paragraph,note_number,selection
    FROM original_references JOIN object_addresses ON id=address_id;
CREATE TRIGGER main.remove_mentions AFTER DELETE ON originals WHEN OLD.offset=0 BEGIN
    DELETE FROM original_references WHERE event_id=OLD.event_id;
END;
CREATE TRIGGER main.release_address AFTER DELETE ON original_references BEGIN
    DELETE FROM object_addresses WHERE id=OLD.address_id AND NOT EXISTS (
        SELECT 1 FROM original_references WHERE address_id=OLD.address_id);
END;
CREATE TRIGGER main.fixed_address BEFORE UPDATE ON object_addresses BEGIN
    SELECT RAISE(ABORT,'immutable address');
END;
