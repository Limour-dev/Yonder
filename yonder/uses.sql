-- A birth owns the bytes, not the people who can read a particular expression.
CREATE TABLE original_lives (
    root_id INTEGER PRIMARY KEY REFERENCES events(id),
    born INTEGER NOT NULL,
    size_bytes INTEGER NOT NULL CHECK(size_bytes>0),
    state TEXT NOT NULL DEFAULT 'waiting' CHECK(state IN ('waiting','held','clearing','gone')),
    release_at INTEGER NOT NULL CHECK(release_at>=born)
) STRICT;
CREATE INDEX due_originals ON original_lives(release_at,root_id) WHERE state IN ('waiting','clearing');
CREATE TRIGGER original_birth BEFORE INSERT ON original_lives
WHEN NEW.born IS NOT (SELECT created_at FROM events WHERE id=NEW.root_id)
  OR NEW.size_bytes IS NOT (SELECT length(content) FROM originals WHERE event_id=NEW.root_id)
BEGIN SELECT RAISE(ABORT,'invalid birth'); END;
CREATE TRIGGER retain_birth BEFORE DELETE ON original_lives BEGIN SELECT RAISE(ABORT,'immutable birth'); END;
CREATE TRIGGER fixed_birth BEFORE UPDATE OF root_id,born,size_bytes ON original_lives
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
    audience TEXT NOT NULL CHECK(CASE kind WHEN 'D' THEN audience IN ('work','grant','method')
        WHEN 'V' THEN audience='terms' ELSE audience IN ('channel','response','selected') END),
    title TEXT,
    roles TEXT CHECK(roles IS NULL OR (json_type(roles)='array' AND json_array_length(roles)>0)),
    proof BLOB CHECK(proof IS NULL OR length(proof)=32),
    CHECK((source_id IS NULL)=(root_id=event_id)),
    CHECK((kind='V')=(proof IS NOT NULL)),
    UNIQUE(event_id,root_id,author),
    FOREIGN KEY(source_id,root_id,author) REFERENCES expressions(event_id,root_id,author)
) STRICT;
CREATE INDEX expressions_by_root ON expressions(root_id,event_id);
CREATE INDEX expressions_by_author ON expressions(audience,author,event_id);
CREATE INDEX expressions_by_destination ON expressions(destination,audience,event_id);
CREATE TRIGGER new_expression BEFORE INSERT ON expressions WHEN NEW.source_id IS NOT NULL AND
    NOT EXISTS(SELECT 1 FROM original_lives WHERE root_id=NEW.root_id AND state IN ('waiting','held'))
BEGIN SELECT RAISE(ABORT,'invalid original use'); END;
-- Only reclamation may erase the per-expression prose. Keep the signature
-- binding non-prose terms to the receipt even after the last byte has faded.
CREATE TRIGGER stable_expression BEFORE UPDATE ON expressions WHEN
    NEW.event_id<>OLD.event_id OR NEW.author<>OLD.author OR NEW.root_id<>OLD.root_id OR
    NEW.source_id IS NOT OLD.source_id OR NEW.kind<>OLD.kind OR NEW.destination<>OLD.destination OR
    NEW.audience<>OLD.audience OR NEW.proof IS NOT OLD.proof OR NEW.title IS NOT NULL OR NEW.roles IS NOT NULL OR
    NOT EXISTS(SELECT 1 FROM original_lives WHERE root_id=OLD.root_id AND state='clearing')
BEGIN SELECT RAISE(ABORT,'immutable expression'); END;
CREATE TRIGGER retain_expression BEFORE DELETE ON expressions BEGIN SELECT RAISE(ABORT,'immutable expression'); END;
CREATE INDEX fading_metadata ON expressions(root_id,event_id) WHERE title IS NOT NULL OR roles IS NOT NULL;
CREATE VIEW role_signatures AS SELECT event_id,root_id,roles FROM expressions WHERE roles IS NOT NULL;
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
    coalesce(x.title,'') title,l.size_bytes body_bytes,x.root_id FROM expressions x JOIN events e ON e.id=x.event_id
    JOIN original_lives l USING(root_id) WHERE x.audience='work' AND e.action=62;
-- Keep the doorway on the grant. An unqualified subject is either a U or
-- a portable O, never both. Do not join paths directly into search results.
CREATE VIEW work_paths AS SELECT resource article_id,member_id reader,subject,
    CASE WHEN via THEN 'S' WHEN subject=member_id THEN 'U' ELSE 'O' END doorway
    FROM effective_rights JOIN published ON article_id=resource WHERE permission='read';
CREATE VIEW readable_works AS SELECT article_id,author reader FROM published
    UNION SELECT article_id,reader FROM work_paths;
CREATE VIEW restricted AS SELECT x.event_id draft_id,nullif(x.destination,x.author) space_id,l.size_bytes body_bytes,x.root_id,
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
    AND EXISTS(SELECT 1 FROM readable_works WHERE reader=w.actor AND article_id=r.target)
    AND EXISTS(SELECT 1 FROM readable_works WHERE reader=w.actor AND article_id=r.expression)
    AND NOT EXISTS(SELECT 1 FROM events n WHERE action=88 AND n.actor=w.actor AND n.object_id=x.event_id);

-- Keep the envelope identity for permission checks, pagination and stream handles.
CREATE VIEW text_claims AS SELECT * FROM claims UNION ALL
    SELECT u.event_id,c.offset,c.definition_id,c.bindings FROM expressions u JOIN claims c ON c.event_id=u.root_id WHERE u.source_id IS NOT NULL;
CREATE VIEW mentions AS WITH positions AS (
    SELECT * FROM original_references UNION ALL
    SELECT u.event_id,r.offset,r.address_id,r.paragraph,r.selection
    FROM expressions u JOIN original_references r ON r.event_id=u.root_id WHERE u.source_id IS NOT NULL
) SELECT event_id,offset,kind,node_id,guild_id,object_id,paragraph,selection
    FROM positions JOIN object_addresses ON id=address_id;
CREATE VIEW streams AS SELECT a.id,a.first_u dm_low_id,a.second_u dm_high_id,i.title,
    CASE WHEN a.first_u IS NOT NULL THEN 1 ELSE 2 END kind
    FROM audiences a LEFT JOIN inlets i ON i.audience_id=a.id;
CREATE VIEW readers AS
    SELECT id room_id,first_u member_id FROM audiences WHERE first_u IS NOT NULL
    UNION ALL SELECT id,second_u FROM audiences WHERE second_u IS NOT NULL
    UNION ALL
    SELECT a.id room_id,m.u member_id FROM audiences a JOIN audience_members m ON m.audience_id=a.id
    WHERE (history_policy='fixed' OR (history_policy='granted' AND EXISTS(
        SELECT 1 FROM live_grants WHERE resource=a.id AND subject=m.u AND permission='read')))
        AND NOT EXISTS(SELECT 1 FROM reading WHERE reader_u=m.u AND stream=a.id AND state='left')
    UNION ALL SELECT a.id,m.id FROM audiences a JOIN members m WHERE history_policy='public'
    UNION ALL SELECT a.id,s.member_id FROM audiences a JOIN accessible s ON a.scope=s.space_id;
CREATE VIEW reader_progress AS SELECT p.*,p.room_id seq,coalesce(r.position,0) read_seq
    FROM readers p LEFT JOIN reading r ON r.stream=p.room_id AND r.reader_u=p.member_id AND r.state='cursor';
CREATE VIEW letters AS SELECT stream room_id,seq,message_id,sender,body_bytes,sent_at
    FROM deliveries JOIN audiences ON id=stream;
CREATE VIEW readable_letters AS
    SELECT member_id reader,m.* FROM readers JOIN letters m USING(room_id)
    UNION ALL SELECT reader_u,m.* FROM reading JOIN letters m ON stream=room_id
        WHERE state='left' AND m.message_id<position;
CREATE VIEW unread_mail AS SELECT p.member_id,m.* FROM reader_progress p JOIN letters m USING(room_id)
    LEFT JOIN inlets i ON i.audience_id=m.room_id
    JOIN audiences c ON c.id=m.room_id
    WHERE m.seq>p.read_seq AND m.sender<>p.member_id AND NOT EXISTS (
        SELECT 1 FROM reading a WHERE a.expression=m.message_id AND a.reader_u=p.member_id AND a.state='seen'
    ) AND (c.first_u IS NOT NULL OR ((i.id IS NULL OR i.notification_policy='readers' OR
        (i.notification_policy='owner' AND i.owner_u=p.member_id))
        AND NOT EXISTS (SELECT 1 FROM blocked b WHERE b.member_id=p.member_id AND b.sender=m.sender)));
CREATE VIEW notifications AS SELECT m.* FROM unread_mail m WHERE NOT EXISTS (
    SELECT 1 FROM reading WHERE state='muted' AND reader_u=m.member_id AND stream=m.room_id);
-- The address is the place. Only the reader's current access matters.
CREATE VIEW space_letters AS SELECT space_id,message_id,sender,sent_at,body_bytes
    FROM deliveries JOIN spaces ON space_id=stream WHERE to_right IS NULL;
-- A capability is an audience, not a broadcast to a snapshot of its bearers.
-- The writer keeps a copy. No stream membership, roster, presence or unread state.
CREATE VIEW right_letters AS SELECT stream space_id,to_right,message_id,sender,sent_at,body_bytes
    FROM deliveries WHERE to_right IS NOT NULL;
CREATE VIEW readable_right_letters AS
    SELECT sender reader,m.* FROM right_letters m
    UNION ALL SELECT DISTINCT r.member_id,m.* FROM right_letters m JOIN effective_rights r
        ON r.resource=m.space_id AND r.permission=m.to_right
    WHERE r.member_id<>m.sender AND NOT EXISTS (SELECT 1 FROM blocked b WHERE
        (b.member_id=r.member_id AND b.sender=m.sender) OR (b.member_id=m.sender AND b.sender=r.member_id));
CREATE VIEW floor AS SELECT id,space_id FROM custody WHERE space_id IS NOT NULL
    UNION ALL SELECT id,holder FROM custody WHERE holder IS NOT NULL
    UNION ALL SELECT o.id,m.space_id FROM custody o JOIN space_letters m USING(message_id) WHERE o.changed_event=o.message_id;
CREATE VIEW readable_space_letters AS SELECT member_id reader,m.* FROM space_letters m JOIN accessible USING(space_id);
CREATE VIEW object_letters AS SELECT subject_id object_id,c.event_id message_id,e.actor sender,e.created_at sent_at,body_bytes
    FROM selection_history c JOIN events e ON e.id=c.event_id WHERE c.expression IS NOT NULL;
CREATE UNIQUE INDEX one_answer ON expressions(destination,author) WHERE audience='response';
CREATE VIEW answers_given AS SELECT destination message_id,author member_id,event_id,size_bytes body_bytes
    FROM expressions JOIN original_lives USING(root_id) WHERE audience='response';
CREATE VIEW invited AS SELECT d.message_id,m.u member_id FROM deliveries d JOIN audience_members m ON d.stream=m.audience_id
    WHERE NOT EXISTS(SELECT 1 FROM reading WHERE state='left' AND reader_u=m.u AND stream=d.stream AND position<d.message_id)
    UNION ALL SELECT message_id,member_id FROM opening_readers;
CREATE VIEW response_readers AS
    SELECT m.message_id,m.member_id reader,m.room_id,NULL space_id,e.result->>'respond_until' respond_until
    FROM (SELECT * FROM readers JOIN letters USING(room_id)) m JOIN events e ON e.id=m.message_id WHERE respond_until IS NOT NULL
    UNION ALL SELECT d.message_id,d.reader,NULL,d.space_id,e.result->>'respond_until' respond_until
    FROM readable_space_letters d JOIN events e ON e.id=d.message_id WHERE respond_until IS NOT NULL
    AND EXISTS (SELECT 1 FROM invited i WHERE i.message_id=d.message_id AND i.member_id=d.reader);
