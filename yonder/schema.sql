-- Unix milliseconds. The host is a subject, not the SQLite writer.
CREATE TABLE world (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    node_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL CHECK (guild_id <> node_id),
    host_u INTEGER NOT NULL REFERENCES identities(id) DEFERRABLE INITIALLY DEFERRED,
    high_water INTEGER NOT NULL CHECK(high_water>=0 AND high_water<4611686018427387904),
    currency INTEGER NOT NULL CHECK (currency=0), -- G
    policy INTEGER NOT NULL CHECK (policy=2),
    contract_rules INTEGER NOT NULL CHECK (contract_rules=2),
    opened_at INTEGER NOT NULL CHECK(opened_at>=created_at),
    daily_g INTEGER NOT NULL CHECK (daily_g > 0),
    unclaimed_cap_g INTEGER NOT NULL CHECK (unclaimed_cap_g > 0),
    created_at INTEGER NOT NULL
) STRICT;

-- Service deadlines pause for recorded outages. Event timestamps remain UTC.
CREATE TABLE outages (
    started_at INTEGER PRIMARY KEY,
    resumed_at INTEGER NOT NULL UNIQUE CHECK (resumed_at > started_at),
    cumulative_ms INTEGER NOT NULL CHECK (cumulative_ms > 0)
) STRICT;

-- A birth may create several things. A primary product takes the number of
-- its birth fact (E); secondary products get independent numbers. Q/C names
-- are canonical definitions, never allocated by this registry.
CREATE TABLE entities (
    id INTEGER PRIMARY KEY CHECK(id>0),
    kind TEXT NOT NULL CHECK(kind IN ('U','O','M','D','V','F','A','I','K','E')),
    birth_event INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX born ON entities(birth_event);
CREATE TABLE identities (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    admitted INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    name TEXT
) STRICT;
-- Dense, permanent subject ordinals allow a symmetric pair to fit in one
-- wire identifier without allocating anything on a card or history read.
CREATE TABLE subjects (
    ordinal INTEGER PRIMARY KEY CHECK(ordinal BETWEEN 1 AND 2147483647),
    u INTEGER UNIQUE NOT NULL REFERENCES identities
) STRICT;
CREATE TRIGGER subject_number AFTER INSERT ON identities BEGIN
    INSERT INTO subjects(u) VALUES (NEW.id);
END;
CREATE TRIGGER single_admission BEFORE UPDATE OF admitted ON identities WHEN OLD.admitted IS NOT NULL
BEGIN SELECT RAISE(ABORT,'immutable admission'); END;
CREATE VIEW members AS SELECT i.*,e.created_at joined_at FROM identities i JOIN events e ON e.id=i.admitted;
CREATE TABLE invitations (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    issuer INTEGER NOT NULL REFERENCES identities(id),
    digest BLOB NOT NULL UNIQUE CHECK(length(digest)=32),
    description_hash BLOB CHECK(length(description_hash)=32),
    object_o INTEGER REFERENCES custody(id) DEFERRABLE INITIALLY DEFERRED,
    destination_s INTEGER REFERENCES spaces(space_id),
    issued_event INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    contact_event INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    accepted_event INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    revoked_event INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    CHECK(description_hash IS NOT NULL OR contact_event IS NULL),
    CHECK(accepted_event IS NULL OR revoked_event IS NULL)
) STRICT;
CREATE INDEX issued_by ON invitations(issuer,id);
CREATE TRIGGER immutable_issue BEFORE UPDATE OF id,issuer,digest,description_hash,object_o,destination_s,issued_event ON invitations
BEGIN SELECT RAISE(ABORT,'immutable issue'); END;
CREATE TRIGGER terminal_invitation BEFORE UPDATE ON invitations WHEN
    OLD.accepted_event IS NOT NULL OR OLD.revoked_event IS NOT NULL OR
    (OLD.contact_event IS NOT NULL AND OLD.contact_event IS NOT NEW.contact_event)
BEGIN SELECT RAISE(ABORT,'closed invitation'); END;
CREATE TRIGGER retain_invitation BEFORE DELETE ON invitations BEGIN SELECT RAISE(ABORT,'immutable issue'); END;
CREATE VIEW contacts AS
    SELECT issuer actor,e.actor peer FROM invitations i JOIN events e ON e.id=i.contact_event
    UNION ALL SELECT e.actor,issuer FROM invitations i JOIN events e ON e.id=i.contact_event;
CREATE TABLE credentials (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    member_id INTEGER NOT NULL REFERENCES identities(id),
    key_hash BLOB NOT NULL UNIQUE CHECK (length(key_hash)=32), -- SHA-256 of the ML-DSA public key
    purpose INTEGER NOT NULL CHECK (purpose IN (0,1)), -- login, recovery
    created_at INTEGER NOT NULL,
    revoked_at INTEGER
) STRICT;
CREATE UNIQUE INDEX live_credential ON credentials(member_id,purpose) WHERE revoked_at IS NULL;
CREATE UNIQUE INDEX credential_owner ON credentials(id,member_id);


CREATE TABLE receipts (
    id INTEGER PRIMARY KEY,
    actor INTEGER NOT NULL REFERENCES identities(id),
    action INTEGER NOT NULL,
    request_key TEXT NOT NULL,
    request_hash BLOB NOT NULL CHECK(length(request_hash)=32),
    created_at INTEGER NOT NULL,
    result TEXT NOT NULL CHECK(json_valid(result)),
    UNIQUE(actor,request_key), UNIQUE(id,actor)
) STRICT;
-- A pending intent reserves the sender's key without creating a letter.
-- A failed condition keeps only the replay proof, never the envelope.
CREATE TABLE outbox (
    id INTEGER PRIMARY KEY,
    actor INTEGER NOT NULL,
    credential INTEGER NOT NULL,
    request_key TEXT NOT NULL,
    request_hash BLOB NOT NULL CHECK(length(request_hash)=32),
    result TEXT NOT NULL CHECK(json_valid(result)),
    payload TEXT, due INTEGER, sender INTEGER, cancel INTEGER, article INTEGER, body BLOB,
    UNIQUE(actor,request_key),
    FOREIGN KEY(credential,actor) REFERENCES credentials(id,member_id)
) STRICT;
CREATE INDEX due_mail ON outbox(due) WHERE due IS NOT NULL;
CREATE INDEX awaiting_sender ON outbox(actor,sender) WHERE sender IS NOT NULL;
CREATE INDEX awaiting_revision ON outbox(article) WHERE article IS NOT NULL;
CREATE INDEX awaiting_veto ON outbox(actor,cancel) WHERE cancel IS NOT NULL;
CREATE INDEX pending_sends ON outbox(actor,id) WHERE payload IS NOT NULL;
CREATE TRIGGER invalidate_sends AFTER UPDATE OF revoked_at ON credentials WHEN NEW.revoked_at IS NOT NULL BEGIN
    UPDATE outbox SET due=NULL,sender=NULL,article=NULL,cancel=NULL,payload=NULL,body=NULL,
        result=json_set(json_remove(result,'$.queued'),'$.undelivered','cancelled')
        WHERE credential=NEW.id AND payload IS NOT NULL;
END;
CREATE TABLE events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id INTEGER NOT NULL UNIQUE REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    actor INTEGER REFERENCES identities(id),
    credential_id INTEGER,
    action INTEGER NOT NULL CHECK ( -- codes.ACTIONS
        action IN (19,31,41,42,47,49,54,62,64,65,70,71,72,83,88,89,
                   91,92,93,94,95,100,109,111,114,115,116,
                   120,121,122,123,124,128,129,130,131,132,133,134,135,136,137,138,
                   141,142,143,144,146,147,148,151,152,154)
    ),
    receipt_id INTEGER,
    step INTEGER CHECK(step>=0),
    object_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    result TEXT NOT NULL CHECK(json_type(result)='object'),
    CHECK ((action IN (100,148)) = (actor IS NULL)),
    CHECK ((actor IS NULL) = (credential_id IS NULL)),
    CHECK ((actor IS NULL) = (receipt_id IS NULL)),
    CHECK ((actor IS NULL) = (step IS NULL)),
    FOREIGN KEY (credential_id,actor) REFERENCES credentials(id,member_id),
    FOREIGN KEY (receipt_id,actor) REFERENCES receipts(id,actor) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE (receipt_id,step)
) STRICT;
-- The product and its birth fact commit together, including signed originals.
CREATE TRIGGER primary_birth AFTER INSERT ON events WHEN NEW.action<>148 BEGIN
    INSERT INTO entities SELECT NEW.id,CASE
        WHEN NEW.action=19 THEN 'U'
        WHEN NEW.action=152 THEN 'A'
        WHEN NEW.action=62 THEN 'D'
        WHEN NEW.action=93 THEN 'F'
        WHEN NEW.action IN (109,114) THEN 'V'
        WHEN NEW.action=72 AND EXISTS(SELECT 1 FROM deliveries WHERE message_id=NEW.id) THEN 'M'
        WHEN EXISTS(SELECT 1 FROM custody WHERE id=NEW.id) THEN 'O'
        ELSE 'E' END,NEW.id;
END;
CREATE INDEX actor_history ON events(actor,sequence);
CREATE UNIQUE INDEX returned_parcel ON events(object_id,json_extract(result,'$.message_id')) WHERE action=129;
-- Bind resolved subrequests without retaining the private prose of a group.
CREATE TABLE joint_inputs (
    event_id INTEGER PRIMARY KEY REFERENCES events(id),
    fingerprint BLOB NOT NULL CHECK(length(fingerprint)=32),
    bindings TEXT NOT NULL CHECK(json_valid(bindings)),
    proof BLOB NOT NULL CHECK(length(proof)=32)
) STRICT;
CREATE TRIGGER joint_immutable BEFORE UPDATE ON joint_inputs BEGIN SELECT RAISE(ABORT,'immutable step'); END;
CREATE TRIGGER joint_retain BEFORE DELETE ON joint_inputs BEGIN SELECT RAISE(ABORT,'immutable step'); END;
CREATE INDEX authority_changes ON events(object_id,id) WHERE action=135;
CREATE INDEX authority_signatures ON events(object_id,actor,id) WHERE action=135;
CREATE UNIQUE INDEX invitation_events ON events(object_id) WHERE action=19;
-- One seek to the current round; one more to the speaker's latest net within it.
CREATE INDEX accusation_round ON events(object_id,sequence) WHERE action IN (141,142,143);
CREATE INDEX accusation_stance ON events(object_id,actor,sequence) WHERE action IN (141,142);
-- This internal index names the root; the posting names only the edition read.
CREATE UNIQUE INDEX eternal_originals ON events(object_id) WHERE action=144;

-- Only an immediate location is stored. Moving a vessel never rewrites its contents.
CREATE TABLE custody (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    changed_event INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    holder INTEGER REFERENCES identities(id),
    message_id INTEGER REFERENCES deliveries(message_id),
    space_id INTEGER REFERENCES spaces(space_id),
    attached_to INTEGER UNIQUE REFERENCES custody(id) CHECK (attached_to<>id),
    CHECK ((holder IS NOT NULL)+(message_id IS NOT NULL)+
           (space_id IS NOT NULL)+(attached_to IS NOT NULL)=1)
) STRICT;
CREATE INDEX possessions ON custody(holder,id);
CREATE INDEX contents ON custody(space_id,id);
-- The original key is docked when released. Other keys are ordinary unfix grants.
CREATE TABLE locks (
    object_id INTEGER PRIMARY KEY REFERENCES custody(id),
    dock_key INTEGER NOT NULL UNIQUE REFERENCES custody(id) CHECK(dock_key<>object_id),
    locked INTEGER NOT NULL CHECK(locked IN (0,1))
) STRICT;
CREATE VIEW fastenings AS SELECT resource object_id,subject key_id FROM live_grants
    WHERE permission='unfix' AND NOT via AND NOT acquire AND subject IN (SELECT id FROM custody);
CREATE VIEW fixed AS SELECT object_id FROM locks WHERE locked;

-- Only live offers. The key never leaves its holder until the agreed delivery.
CREATE TABLE key_offers (
    release_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    key_id INTEGER NOT NULL REFERENCES custody(id),
    peer_id INTEGER NOT NULL REFERENCES identities(id),
    recipient_id INTEGER NOT NULL REFERENCES identities(id),
    UNIQUE(key_id,peer_id,recipient_id)
) STRICT;
CREATE INDEX offered_to ON key_offers(peer_id,release_id);
CREATE TRIGGER end_key_offers AFTER UPDATE OF holder ON custody
WHEN OLD.holder IS NOT NULL AND NEW.holder IS NOT OLD.holder
BEGIN
    DELETE FROM key_offers WHERE key_id=OLD.id;
END;
-- One terminal act per offer; a key that simply leaves custody has no such act.
CREATE UNIQUE INDEX key_outcome ON events(json_extract(result,'$.release_id')) WHERE action=134;

-- Displays name originals. Removing one never changes an original or its custody.
CREATE TABLE placements (
    seq INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    reference TEXT NOT NULL,
    UNIQUE(space_id,reference)
) STRICT;
CREATE INDEX display_order ON placements(space_id,seq);
CREATE TABLE grants (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    issuer_u INTEGER NOT NULL REFERENCES identities(id),
    subject INTEGER REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    resource INTEGER NOT NULL REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    permission TEXT NOT NULL CHECK(permission IN ('enter','grant','display','invite','read','continue','cite','guest','spend','unfix')),
    acquire INTEGER NOT NULL DEFAULT 0 CHECK(acquire IN (0,1)),
    via INTEGER NOT NULL DEFAULT 0 CHECK(via IN (0,1) AND NOT (via AND acquire)),
    granted_event INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    redeemed_event INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED CHECK(redeemed_event IS NULL OR redeemed_event>granted_event),
    CHECK(CASE WHEN subject IS NULL THEN permission IN ('enter','guest','read','continue','cite') ELSE permission<>'guest' END)
) STRICT;
CREATE UNIQUE INDEX live_right ON grants(resource,ifnull(subject,0),permission,via) WHERE redeemed_event IS NULL;
CREATE INDEX rights_by_subject ON grants(subject,resource) WHERE redeemed_event IS NULL;
CREATE VIEW live_grants AS SELECT * FROM grants WHERE redeemed_event IS NULL;
CREATE VIEW setting AS SELECT * FROM world;
CREATE VIEW passages AS SELECT seq,resource space_id,subject bearer,acquire FROM live_grants WHERE NOT via AND permission='enter';
CREATE TRIGGER grant_scope BEFORE INSERT ON grants BEGIN
    SELECT RAISE(ABORT,'invalid grant') WHERE NOT CASE NEW.permission
        WHEN 'guest' THEN EXISTS(SELECT 1 FROM published WHERE article_id=NEW.resource AND author=NEW.issuer_u)
        WHEN 'enter' THEN EXISTS(SELECT 1 FROM spaces WHERE space_id=NEW.resource)
        WHEN 'grant' THEN EXISTS(SELECT 1 FROM spaces WHERE space_id=NEW.resource)
        WHEN 'display' THEN EXISTS(SELECT 1 FROM spaces WHERE space_id=NEW.resource)
        WHEN 'invite' THEN EXISTS(SELECT 1 FROM spaces WHERE space_id=NEW.resource)
        WHEN 'spend' THEN EXISTS(SELECT 1 FROM custody WHERE id=NEW.resource)
        WHEN 'unfix' THEN EXISTS(SELECT 1 FROM locks WHERE object_id=NEW.resource)
        WHEN 'read' THEN EXISTS(SELECT 1 FROM expressions WHERE event_id=NEW.resource AND author=NEW.issuer_u AND audience IN ('grant','work')
            UNION ALL SELECT 1 FROM inlets JOIN audience_members USING(audience_id) WHERE audience_id=NEW.resource AND owner_u=NEW.issuer_u AND u=NEW.subject)
        ELSE EXISTS(SELECT 1 FROM expressions WHERE event_id=NEW.resource AND author=NEW.issuer_u AND audience='grant') END
        OR (NEW.acquire AND NOT EXISTS(SELECT 1 FROM custody WHERE id=NEW.subject))
        OR (NEW.subject IS NOT NULL AND NOT EXISTS(SELECT 1 FROM identities WHERE id=NEW.subject
            UNION ALL SELECT 1 FROM custody WHERE id=NEW.subject UNION ALL SELECT 1 FROM spaces WHERE space_id=NEW.subject));
END;
CREATE TRIGGER stable_grant BEFORE UPDATE ON grants WHEN OLD.redeemed_event IS NOT NULL
    OR OLD.issuer_u<>NEW.issuer_u OR OLD.resource<>NEW.resource OR OLD.subject IS NOT NEW.subject
    OR OLD.via<>NEW.via OR OLD.granted_event<>NEW.granted_event OR OLD.permission<>NEW.permission OR OLD.acquire<>NEW.acquire
    OR OLD.seq<>NEW.seq OR NEW.redeemed_event IS NULL BEGIN SELECT RAISE(ABORT,'immutable grant'); END;



-- A short public address stays reserved after its last readable spelling fades.
CREATE TABLE definition_addresses (
    question_id INTEGER PRIMARY KEY CHECK(question_id>0),
    canonical INTEGER REFERENCES definition_addresses CHECK(canonical<>question_id),
    digest BLOB NOT NULL CHECK(length(digest)=32)
) STRICT;
CREATE TABLE definitions (
    question_id INTEGER NOT NULL REFERENCES definition_addresses,
    root_id INTEGER NOT NULL REFERENCES original_lives DEFERRABLE INITIALLY DEFERRED,
    -- A slice of the published module, or a deliberately published enclosure.
    start INTEGER,
    end INTEGER,
    roles TEXT NOT NULL CHECK(json_type(roles)='array'),
    CHECK((start IS NULL AND end IS NULL) OR (start IS NOT NULL AND start>=0 AND end IS NOT NULL AND end>start)),
    PRIMARY KEY(question_id,root_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX definitions_by_birth ON definitions(root_id,question_id);
CREATE TRIGGER attached_definition BEFORE INSERT ON definitions WHEN NEW.start IS NULL AND NOT EXISTS (
    SELECT 1 FROM enclosures WHERE message_id=NEW.root_id AND question_id=NEW.question_id)
BEGIN SELECT RAISE(ABORT,'missing enclosed spelling'); END;
CREATE TRIGGER fixed_definition BEFORE UPDATE ON definitions BEGIN SELECT RAISE(ABORT,'immutable definition'); END;
CREATE TRIGGER retain_definition BEFORE DELETE ON definitions WHEN NOT EXISTS(
    SELECT 1 FROM original_lives WHERE root_id=OLD.root_id AND state='clearing')
BEGIN SELECT RAISE(ABORT,'immutable definition'); END;

-- A stream is an immutable audience edition, never a mutable access list.
CREATE TABLE audiences (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    history_policy TEXT NOT NULL CHECK(history_policy IN ('fixed','public','dynamic','granted')),
    scope INTEGER REFERENCES spaces(space_id),
    first_u INTEGER REFERENCES identities,
    second_u INTEGER REFERENCES identities,
    CHECK((first_u IS NULL AND second_u IS NULL) OR
          (first_u IS NOT NULL AND second_u IS NOT NULL AND first_u<second_u AND history_policy='fixed')),
    CHECK((scope IS NOT NULL)=(history_policy='dynamic'))
) STRICT;
CREATE UNIQUE INDEX bilateral ON audiences(first_u,second_u) WHERE first_u IS NOT NULL;
CREATE INDEX other_side ON audiences(second_u) WHERE second_u IS NOT NULL;
CREATE INDEX audience_scope ON audiences(history_policy,scope);
CREATE TABLE audience_members (
    audience_id INTEGER NOT NULL REFERENCES audiences,
    u INTEGER NOT NULL REFERENCES identities,
    PRIMARY KEY(audience_id,u)
) STRICT, WITHOUT ROWID;
CREATE INDEX seats ON audience_members(u,audience_id);
-- One native fixed destination per original set. Never intern an inlet by roster.
CREATE TABLE circles (
    participants TEXT PRIMARY KEY,
    audience_id INTEGER UNIQUE NOT NULL REFERENCES audiences
) STRICT;
CREATE TRIGGER named_seats BEFORE INSERT ON audience_members WHEN NOT EXISTS (
    SELECT 1 FROM audiences WHERE id=NEW.audience_id AND first_u IS NULL AND history_policy IN ('fixed','granted'))
BEGIN SELECT RAISE(ABORT,'closed audience'); END;
CREATE TABLE inlets (
    id INTEGER NOT NULL REFERENCES audiences,
    version INTEGER NOT NULL CHECK(version>0),
    owner_u INTEGER NOT NULL REFERENCES identities,
    title TEXT NOT NULL,
    sender_policy TEXT NOT NULL CHECK(sender_policy IN ('resident','reader','owner')),
    audience_id INTEGER NOT NULL UNIQUE REFERENCES audiences,
    notification_policy TEXT NOT NULL CHECK(notification_policy IN ('none','owner','readers')),
    created_event INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY(id,version)
) STRICT, WITHOUT ROWID;
CREATE INDEX owned_inlets ON inlets(owner_u,id);
-- A delivery fixes the recipient and stream edition at send time.
CREATE TABLE deliveries (
    message_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    stream INTEGER NOT NULL REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    seq INTEGER NOT NULL,
    recipient INTEGER NOT NULL REFERENCES identities,
    sender INTEGER NOT NULL REFERENCES identities,
    body_bytes INTEGER NOT NULL CHECK(body_bytes>0),
    sent_at INTEGER NOT NULL,
    to_right TEXT CHECK(to_right='grant'),
    UNIQUE(stream,seq)
) STRICT;
CREATE INDEX addressed_by_sender ON deliveries(sender,sent_at) WHERE to_right IS NOT NULL;
CREATE TABLE spaces (
    space_id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    title TEXT NOT NULL,
    created_by INTEGER NOT NULL REFERENCES identities(id)
) STRICT;
CREATE TRIGGER interior BEFORE INSERT ON spaces WHEN NOT EXISTS(SELECT 1 FROM custody WHERE id=NEW.space_id)
    AND NOT EXISTS(SELECT 1 FROM identities WHERE id=NEW.space_id AND id=NEW.created_by)
    BEGIN SELECT RAISE(ABORT,'not an object'); END;
CREATE TRIGGER retain_interior BEFORE UPDATE OF space_id,created_by ON spaces
    BEGIN SELECT RAISE(ABORT,'immutable interior'); END;
-- Subject birth and the subject's only interior are the same fact.
CREATE TRIGGER irreversible_birth BEFORE UPDATE OF revoked_event ON invitations
WHEN NEW.revoked_event IS NOT NULL AND EXISTS(SELECT 1 FROM identities WHERE id=NEW.issued_event)
BEGIN SELECT RAISE(ABORT,'irreversible birth'); END;
-- Least fixed point: a cycle of doors cannot open itself. No visit is persisted.
CREATE VIEW public_spaces AS WITH RECURSIVE reachable(space_id) AS (
    SELECT resource FROM live_grants WHERE permission='enter' AND subject IS NULL
    UNION SELECT resource FROM reachable r JOIN live_grants g ON g.subject=r.space_id
          WHERE g.via AND permission='enter'
) SELECT * FROM reachable;
CREATE VIEW world_interior AS SELECT host_u space_id FROM world;
CREATE VIEW accessible AS WITH RECURSIVE reachable(member_id,space_id) AS (
    SELECT subject,resource FROM live_grants JOIN identities ON id=subject
        WHERE NOT via AND NOT acquire AND permission='enter'
    UNION SELECT holder,resource FROM live_grants JOIN custody ON id=subject
        WHERE NOT via AND NOT acquire AND permission='enter' AND holder IS NOT NULL
    UNION SELECT id,space_id FROM identities CROSS JOIN public_spaces
    UNION SELECT r.member_id,g.resource FROM reachable r JOIN live_grants g ON g.subject=r.space_id
        WHERE g.via AND permission='enter'
) SELECT * FROM reachable;
CREATE VIEW effective_rights AS
    SELECT g.*,i.id member_id FROM live_grants g JOIN identities i ON i.id=g.subject OR g.subject IS NULL
        WHERE NOT via AND NOT acquire
    UNION ALL SELECT g.*,o.holder FROM live_grants g JOIN custody o ON o.id=g.subject
        WHERE NOT via AND NOT acquire AND o.holder IS NOT NULL
    UNION ALL SELECT g.*,a.member_id FROM live_grants g JOIN accessible a ON a.space_id=g.subject WHERE via;
CREATE VIEW payers AS SELECT id resource,holder member_id FROM custody WHERE holder IS NOT NULL
    UNION ALL SELECT resource,member_id FROM effective_rights WHERE permission='spend';
-- Freeze only the audience of an actual invitation, never a resident's location.
CREATE TABLE opening_readers (
    message_id INTEGER NOT NULL REFERENCES deliveries(message_id),
    member_id INTEGER NOT NULL REFERENCES identities(id), PRIMARY KEY(message_id,member_id)
) STRICT, WITHOUT ROWID;



-- Only active ciphertext lives here. Receipts never retain the payload.
CREATE TABLE memories (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    owner INTEGER NOT NULL REFERENCES identities(id),
    memory_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL, -- seconds
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    iv BLOB NOT NULL CHECK (length(iv)=12),
    size_bytes INTEGER NOT NULL CHECK (size_bytes>=29),
    UNIQUE (owner,memory_id)
) STRICT;
CREATE INDEX memories_by_owner ON memories(owner);
CREATE INDEX memory_usage ON memories(owner,size_bytes);



CREATE VIEW invite_status AS
    SELECT i.id seq,i.id invite_id,i.issuer,i.digest,i.description_hash,e.action=19 admission,i.issued_event,i.object_o,
           i.destination_s,c.actor recipient,e.created_at,
           CASE WHEN i.revoked_event IS NOT NULL THEN 'revoked'
                WHEN i.accepted_event IS NOT NULL THEN 'used' ELSE 'unused' END state
    FROM invitations i JOIN events e ON e.id=i.issued_event LEFT JOIN events c ON c.id=i.contact_event;


-- One immutable UTF-8 value. The event is also the rowid for incremental I/O.
CREATE TABLE originals (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    content BLOB NOT NULL CHECK(length(content)>0)
) STRICT;

CREATE TABLE reading (
    reader_u INTEGER NOT NULL REFERENCES identities,
    stream INTEGER NOT NULL REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    position INTEGER NOT NULL DEFAULT 0,
    expression INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL CHECK(state IN ('cursor','seen','closed','blocked','muted','left')),
    boundary INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY(reader_u,stream,state,expression)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX single_closure ON reading(stream,position) WHERE state='closed';
CREATE INDEX read_item ON reading(reader_u,expression) WHERE state='seen';
CREATE VIEW blocked AS SELECT reader_u member_id,stream sender FROM reading WHERE state='blocked';
CREATE VIEW closures AS SELECT expression resolution_id,stream room_id,position seq,boundary after_seq FROM reading WHERE state='closed';
CREATE VIEW seen AS SELECT expression message_id,reader_u member_id FROM reading WHERE state='seen';

CREATE TABLE promises (
    promise_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    issuer INTEGER NOT NULL REFERENCES identities(id),
    space_id INTEGER REFERENCES spaces(space_id),
    subject_promise_id INTEGER REFERENCES promises(promise_id),
    statement_bytes INTEGER NOT NULL CHECK(statement_bytes>0),
    text_digest TEXT,
    inherited_space INTEGER NOT NULL CHECK(inherited_space IN (0,1)),
    completion_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX by_issuer ON promises(issuer,promise_id);
CREATE INDEX by_subject ON promises(subject_promise_id,promise_id);
CREATE INDEX by_audience ON promises(space_id,promise_id);
-- Live funding projection. Signed terms and outcomes remain in immutable events.
CREATE TABLE commitments (
    promise_id INTEGER PRIMARY KEY REFERENCES promises(promise_id),
    work_id INTEGER NOT NULL REFERENCES promises(promise_id),
    amount_g INTEGER NOT NULL CHECK(amount_g>0),
    deadline_at INTEGER NOT NULL,
    last_at INTEGER NOT NULL,
    origin INTEGER NOT NULL REFERENCES entities(id),
    recipient INTEGER NOT NULL REFERENCES identities(id)
) STRICT;
CREATE INDEX commitments_due ON commitments(deadline_at);
CREATE INDEX reserved_for ON commitments(work_id);
CREATE INDEX locked ON commitments(origin,amount_g);
CREATE TABLE consents (
    promise_id INTEGER NOT NULL REFERENCES promises(promise_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    PRIMARY KEY(promise_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX pending_review ON consents(member_id,promise_id);
-- A party can see exactly these signatures. No transitive rights through citations.
CREATE VIEW parties AS
    SELECT promise_id,issuer member_id FROM promises
    UNION ALL SELECT promise_id,member_id FROM consents
    UNION ALL SELECT p.promise_id,w.issuer FROM promises p JOIN promises w ON w.promise_id=p.subject_promise_id
        WHERE EXISTS (SELECT 1 FROM consents WHERE promise_id=p.promise_id)
    UNION ALL SELECT p.subject_promise_id,p.issuer FROM promises p
        WHERE EXISTS (SELECT 1 FROM consents WHERE promise_id=p.promise_id)
    UNION ALL SELECT p.subject_promise_id,r.member_id FROM promises p JOIN consents r USING(promise_id);
CREATE TABLE submissions (
    delivery_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    promise_id INTEGER NOT NULL REFERENCES promises(promise_id),
    delivery_bytes INTEGER NOT NULL CHECK(delivery_bytes>0)
) STRICT;
CREATE INDEX versions ON submissions(promise_id,delivery_id);
CREATE TABLE approvals (
    promise_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    delivery_id INTEGER NOT NULL REFERENCES submissions(delivery_id),
    confirmation_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY(promise_id,member_id) REFERENCES consents(promise_id,member_id),
    PRIMARY KEY(promise_id,delivery_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE TRIGGER single_consent BEFORE UPDATE ON consents BEGIN SELECT RAISE(ABORT,'immutable nomination'); END;
CREATE TRIGGER retain_nomination BEFORE DELETE ON consents BEGIN SELECT RAISE(ABORT,'immutable nomination'); END;
CREATE TRIGGER immutable_vote BEFORE UPDATE ON approvals BEGIN SELECT RAISE(ABORT,'immutable consent'); END;
CREATE TRIGGER retain_vote BEFORE DELETE ON approvals BEGIN SELECT RAISE(ABORT,'immutable consent'); END;
CREATE TRIGGER immutable_version BEFORE UPDATE ON submissions BEGIN SELECT RAISE(ABORT,'immutable delivery'); END;
CREATE TRIGGER retain_version BEFORE DELETE ON submissions BEGIN SELECT RAISE(ABORT,'immutable delivery'); END;

CREATE TRIGGER immutable_signature BEFORE UPDATE OF promise_id,issuer,space_id,
    subject_promise_id,statement_bytes,text_digest,inherited_space ON promises
BEGIN SELECT RAISE(ABORT,'immutable signature'); END;
CREATE TRIGGER retain_signature BEFORE DELETE ON promises
BEGIN SELECT RAISE(ABORT,'immutable signature'); END;
