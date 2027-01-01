-- A birth owns the bytes, not the people who can read a particular expression.
CREATE TABLE original_lives (
    root_id INTEGER PRIMARY KEY REFERENCES events(id),
    born INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes>0),
    state TEXT NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting','held','clearing','gone')),
    parcel_proof BLOB
) STRICT;
CREATE INDEX due_originals ON original_lives(born,root_id) WHERE state IN ('waiting','clearing');
CREATE TRIGGER original_birth BEFORE INSERT ON original_lives
WHEN NEW.born IS NOT (SELECT created_at FROM events WHERE id=NEW.root_id)
  OR NOT EXISTS (SELECT 1 FROM originals WHERE event_id=NEW.root_id AND offset=0)
BEGIN SELECT RAISE(ABORT,'invalid birth'); END;
CREATE TRIGGER retain_birth BEFORE DELETE ON original_lives BEGIN SELECT RAISE(ABORT,'immutable birth'); END;
CREATE TRIGGER fixed_birth BEFORE UPDATE OF root_id,born,size_bytes,parcel_proof ON original_lives
BEGIN SELECT RAISE(ABORT,'immutable birth'); END;
CREATE TRIGGER fixed_loss BEFORE UPDATE OF state ON original_lives
WHEN OLD.state!='waiting' AND NOT (OLD.state='clearing' AND NEW.state='gone')
BEGIN SELECT RAISE(ABORT,'irreversible loss'); END;

CREATE TABLE expressions (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES identities(id),
    root_id INTEGER NOT NULL REFERENCES original_lives(root_id) DEFERRABLE INITIALLY DEFERRED,
    source_id INTEGER REFERENCES expressions(event_id) CHECK(source_id<event_id),
    kind TEXT NOT NULL CHECK(kind IN ('M','D','V')),
    destination INTEGER NOT NULL,
    audience TEXT NOT NULL CHECK(CASE kind WHEN 'D' THEN audience IN ('public','grant','selected','method')
        WHEN 'V' THEN audience='terms' ELSE audience IN ('channel','response') END),
    CHECK((source_id IS NULL)=(root_id=event_id)),
    UNIQUE(event_id,root_id,author),
    FOREIGN KEY(source_id,root_id,author) REFERENCES expressions(event_id,root_id,author)
) STRICT;
CREATE INDEX expressions_by_root ON expressions(root_id,event_id);
CREATE INDEX expressions_by_author ON expressions(audience,author,event_id);
CREATE INDEX expressions_by_destination ON expressions(destination,audience,event_id);
CREATE TRIGGER new_expression BEFORE INSERT ON expressions WHEN NEW.source_id IS NOT NULL AND
    NOT EXISTS(SELECT 1 FROM original_lives WHERE root_id=NEW.root_id AND state IN ('waiting','held'))
BEGIN SELECT RAISE(ABORT,'invalid original use'); END;
CREATE TABLE headings (
    event_id INTEGER PRIMARY KEY REFERENCES expressions(event_id),
    title TEXT NOT NULL
) STRICT;
-- A signature is attached to an expression, never inherited on reuse.
CREATE TABLE role_signatures (
    event_id INTEGER PRIMARY KEY REFERENCES expressions(event_id),
    root_id INTEGER NOT NULL REFERENCES original_lives,
    roles TEXT NOT NULL CHECK(json_type(roles)='array' AND json_array_length(roles)>0)
) STRICT;
CREATE INDEX signatures_by_birth ON role_signatures(root_id,event_id);
CREATE TABLE paragraphs (
    root_id INTEGER NOT NULL REFERENCES original_lives(root_id),
    paragraph INTEGER NOT NULL CHECK(paragraph>0),
    start INTEGER NOT NULL CHECK(start>=0),
    end INTEGER NOT NULL CHECK(end>start),
    PRIMARY KEY(root_id,paragraph)
) STRICT, WITHOUT ROWID;
CREATE INDEX paragraph_position ON paragraphs(root_id,start);

-- Ordered signed attachments, not inferred from mentions or from shared bytes.
CREATE TABLE expression_links (
    expression INTEGER NOT NULL REFERENCES expressions(event_id),
    predicate TEXT NOT NULL,
    position INTEGER NOT NULL CHECK(position>=0),
    target INTEGER NOT NULL REFERENCES expressions(event_id) CHECK(target<expression),
    paragraph INTEGER CHECK(paragraph>0),
    PRIMARY KEY(expression,predicate,position)
) STRICT, WITHOUT ROWID;
CREATE INDEX incoming ON expression_links(target,predicate,expression);
CREATE TABLE selections (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    subject_id INTEGER NOT NULL REFERENCES entities(id),
    expression INTEGER REFERENCES expressions(event_id) CHECK(expression=event_id),
    archived INTEGER NOT NULL CHECK(archived IN (0,1))
) STRICT;
CREATE INDEX selected_by ON selections(subject_id,event_id);
CREATE VIEW current_selection AS SELECT subject_id,expression bio_id FROM selections s
    WHERE expression IS NOT NULL AND NOT EXISTS(SELECT 1 FROM selections n WHERE n.subject_id=s.subject_id AND n.event_id>s.event_id);
CREATE VIEW selection_history AS SELECT s.*,l.size_bytes body_bytes FROM selections s
    LEFT JOIN expressions x ON x.event_id=s.expression LEFT JOIN original_lives l USING(root_id);
CREATE VIEW profiles AS SELECT subject_id member_id,bio_id,size_bytes body_bytes FROM current_selection
    JOIN expressions ON event_id=bio_id JOIN original_lives USING(root_id) JOIN members ON id=subject_id;
CREATE VIEW published AS SELECT x.event_id article_id,e.sequence seq,x.author,e.created_at/1000 published_at,
    coalesce(h.title,'') title,l.size_bytes body_bytes,x.root_id FROM expressions x JOIN events e ON e.id=x.event_id
    JOIN original_lives l USING(root_id) LEFT JOIN headings h USING(event_id) WHERE x.audience='public' AND e.action=62;
CREATE VIEW restricted AS SELECT x.event_id draft_id,x.destination space_id,l.size_bytes body_bytes,x.root_id,
    (SELECT target FROM expression_links WHERE expression=x.event_id AND predicate='续写' AND position=0) parent_draft_id
    FROM expressions x JOIN original_lives l USING(root_id) WHERE audience='grant';
CREATE VIEW guest_shelf AS SELECT resource article_id FROM live_grants JOIN published ON resource=article_id AND issuer_u=author
    WHERE permission='guest';

-- Watch and acknowledgement are events. Evaluate the subscription at the instant of the link.
CREATE INDEX following ON events(object_id,actor,id) WHERE action IN (83,116);
CREATE INDEX acknowledgements ON events(actor,object_id) WHERE action=88;
CREATE VIEW subscriptions AS SELECT actor member_id,object_id article_id FROM events w WHERE action=83 AND NOT EXISTS(
    SELECT 1 FROM events n WHERE action IN (83,116) AND n.actor=w.actor AND n.object_id=w.object_id AND n.id>w.id);
CREATE VIEW unread_links AS SELECT DISTINCT w.actor member_id,x.event_id revision_id FROM events w
    JOIN expression_links r ON r.target=w.object_id AND r.predicate='修订' AND r.expression>w.id
    JOIN expressions x ON x.event_id=r.expression AND x.author<>w.actor WHERE w.action=83 AND NOT EXISTS(
    SELECT 1 FROM events n WHERE action IN (83,116) AND n.actor=w.actor AND n.object_id=w.object_id AND n.id>w.id AND n.id<x.event_id)
    AND NOT EXISTS(SELECT 1 FROM events n WHERE action=88 AND n.actor=w.actor AND n.object_id=x.event_id);

-- Keep the envelope identity for permission checks, pagination and stream handles.
CREATE VIEW text_blocks AS SELECT * FROM originals UNION ALL
    SELECT u.event_id,b.offset,b.content FROM expressions u JOIN originals b ON b.event_id=u.root_id WHERE u.source_id IS NOT NULL;
CREATE VIEW text_claims AS SELECT * FROM claims UNION ALL
    SELECT u.event_id,c.offset,c.definition_id,c.bindings FROM expressions u JOIN claims c ON c.event_id=u.root_id WHERE u.source_id IS NOT NULL;
DROP VIEW mentions;
CREATE VIEW mentions AS WITH positions AS (
    SELECT * FROM original_references UNION ALL
    SELECT u.event_id,r.offset,r.address_id,r.paragraph,r.selection
    FROM expressions u JOIN original_references r ON r.event_id=u.root_id WHERE u.source_id IS NOT NULL
) SELECT event_id,offset,kind,node_id,guild_id,object_id,paragraph,selection
    FROM positions JOIN object_addresses ON id=address_id;
CREATE VIEW letters AS SELECT * FROM messages;
