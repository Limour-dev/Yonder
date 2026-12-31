-- Unix milliseconds. The host is a subject, not the SQLite writer.
CREATE TABLE world (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    node_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL CHECK (guild_id <> node_id),
    host_u INTEGER NOT NULL REFERENCES identities(id) DEFERRABLE INITIALLY DEFERRED,
    home_s INTEGER NOT NULL REFERENCES spaces(space_id) DEFERRABLE INITIALLY DEFERRED,
    entry_s INTEGER REFERENCES spaces(space_id) DEFERRABLE INITIALLY DEFERRED,
    high_water INTEGER NOT NULL CHECK(high_water>=0),
    currency INTEGER NOT NULL CHECK (currency=0), -- G
    policy INTEGER NOT NULL CHECK (policy=2),
    contract_rules INTEGER NOT NULL CHECK (contract_rules=1), -- settlement-v1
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
    kind TEXT NOT NULL CHECK(kind IN ('U','O','S','M','D','V','F','R','I','K','E')),
    birth_event INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX born ON entities(birth_event);
CREATE TABLE identities (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    name TEXT,
    dm_retention TEXT NOT NULL DEFAULT 'persistent' CHECK (dm_retention IN ('persistent','temporary'))
) STRICT;
CREATE VIEW participation AS SELECT member_id subject,membership_id grant_event
    FROM stays JOIN world ON space_id=home_s WHERE (residential OR member_id=host_u) AND left_event IS NULL;
CREATE VIEW members AS SELECT i.*,e.created_at joined_at FROM identities i
    JOIN participation p ON p.subject=i.id JOIN events e ON e.id=p.grant_event;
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
    CHECK(object_o IS NOT NULL OR (destination_s IS NULL AND description_hash IS NOT NULL)),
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
CREATE TABLE events (
    sequence INTEGER PRIMARY KEY AUTOINCREMENT,
    id INTEGER NOT NULL UNIQUE REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    actor INTEGER REFERENCES identities(id),
    credential_id INTEGER,
    action INTEGER NOT NULL CHECK ( -- codes.ACTIONS
        action IN (19,20,31,41,42,47,49,51,52,54,62,64,65,69,70,71,72,83,88,89,
                   91,92,93,94,95,99,100,109,110,111,114,115,116,
                   120,121,122,123,124,126,127,128,129,130,131,132,133,134,135,136,137,138,
                   139,141,142,143,144,145,146,147,148,151,150)
    ),
    receipt_id INTEGER,
    step INTEGER CHECK(step>=0),
    object_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    result TEXT NOT NULL CHECK(json_type(result)='object'),
    CHECK ((action IN (100,129,148,150)) = (actor IS NULL)),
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
        WHEN NEW.action IN (42,129,130,145) THEN 'S'
        WHEN NEW.action=150 THEN 'R'
        WHEN NEW.action=62 THEN 'D'
        WHEN NEW.action=93 THEN 'F'
        WHEN NEW.action IN (109,114) THEN 'V'
        WHEN NEW.action=72 AND (EXISTS(SELECT 1 FROM messages WHERE message_id=NEW.id)
            OR EXISTS(SELECT 1 FROM space_messages WHERE message_id=NEW.id)) THEN 'M'
        WHEN EXISTS(SELECT 1 FROM custody WHERE id=NEW.id) THEN 'O'
        ELSE 'E' END,NEW.id;
END;
CREATE INDEX actor_history ON events(actor,sequence);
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
    deposit INTEGER UNIQUE REFERENCES invitations(id),
    message_id INTEGER REFERENCES messages(message_id),
    space_id INTEGER REFERENCES spaces(space_id),
    attached_to INTEGER UNIQUE REFERENCES custody(id) CHECK (attached_to<>id),
    CHECK ((holder IS NOT NULL)+(deposit IS NOT NULL)+(message_id IS NOT NULL)+
           (space_id IS NOT NULL)+(attached_to IS NOT NULL)=1)
) STRICT;
CREATE INDEX possessions ON custody(holder,id);
CREATE INDEX contents ON custody(space_id,id);
CREATE VIEW objects AS SELECT * FROM custody;
CREATE TABLE fastenings (
    object_id INTEGER PRIMARY KEY REFERENCES custody(id),
    key_id INTEGER NOT NULL UNIQUE REFERENCES custody(id) CHECK(key_id<>object_id)
) STRICT;
CREATE VIEW fixed AS SELECT f.object_id FROM fastenings f JOIN custody k ON k.id=f.key_id
    WHERE k.attached_to IS NOT f.object_id;

-- Only live offers. The key never leaves its holder until the agreed delivery.
CREATE TABLE key_offers (
    release_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    key_id INTEGER NOT NULL REFERENCES fastenings(key_id),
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
CREATE UNIQUE INDEX key_outcome ON events(json_extract(result,'$.release_id')) WHERE action IN (134,139);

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
    permission TEXT NOT NULL CHECK(permission IN ('enter','display','read','continue','guest')),
    acquire INTEGER NOT NULL DEFAULT 0 CHECK(acquire IN (0,1) AND (acquire=0 OR permission='enter')),
    granted_event INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    revoked_event INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED CHECK(revoked_event>granted_event),
    CHECK((subject IS NULL)=(permission='guest'))
) STRICT;
CREATE UNIQUE INDEX live_right ON grants(resource,ifnull(subject,0),
    CASE WHEN permission='continue' THEN 'read' ELSE permission END) WHERE revoked_event IS NULL;
CREATE INDEX rights_by_subject ON grants(subject,resource) WHERE revoked_event IS NULL;
CREATE VIEW live_grants AS SELECT * FROM grants WHERE revoked_event IS NULL;
CREATE VIEW passages AS SELECT seq,resource space_id,subject bearer,acquire FROM live_grants WHERE permission='enter';
CREATE TRIGGER grant_scope BEFORE INSERT ON grants BEGIN
    SELECT RAISE(ABORT,'invalid grant') WHERE NOT CASE NEW.permission
        WHEN 'guest' THEN EXISTS(SELECT 1 FROM articles WHERE article_id=NEW.resource AND author=NEW.issuer_u)
        WHEN 'enter' THEN EXISTS(SELECT 1 FROM spaces WHERE space_id=NEW.resource)
        WHEN 'display' THEN EXISTS(SELECT 1 FROM spaces WHERE space_id=NEW.resource)
        ELSE EXISTS(SELECT 1 FROM drafts WHERE draft_id=NEW.resource) END
        OR (NEW.acquire AND NOT EXISTS(SELECT 1 FROM custody WHERE id=NEW.subject))
        OR (NEW.subject IS NOT NULL AND NOT EXISTS(SELECT 1 FROM identities WHERE id=NEW.subject
            UNION ALL SELECT 1 FROM custody WHERE id=NEW.subject UNION ALL SELECT 1 FROM spaces WHERE space_id=NEW.subject));
END;
CREATE TRIGGER stable_grant BEFORE UPDATE ON grants WHEN OLD.revoked_event IS NOT NULL
    OR OLD.issuer_u<>NEW.issuer_u OR OLD.resource<>NEW.resource OR OLD.subject IS NOT NEW.subject
    OR OLD.granted_event<>NEW.granted_event OR OLD.permission<>NEW.permission OR OLD.acquire<>NEW.acquire
    OR OLD.seq<>NEW.seq OR NEW.revoked_event IS NULL BEGIN SELECT RAISE(ABORT,'immutable grant'); END;


-- Publications survive the loss of their prose. Corrections are new works.
CREATE TABLE articles (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES identities(id),
    published_at INTEGER NOT NULL, -- seconds
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX articles_by_author ON articles(author,article_id);
CREATE TRIGGER fixed_article BEFORE UPDATE ON articles BEGIN SELECT RAISE(ABORT,'immutable publication'); END;
CREATE TRIGGER retain_article BEFORE DELETE ON articles BEGIN SELECT RAISE(ABORT,'immutable publication'); END;

CREATE TABLE questions (
    question_id INTEGER PRIMARY KEY CHECK(question_id>0),
    definition TEXT NOT NULL UNIQUE CHECK(json_valid(definition)),
    roles TEXT NOT NULL CHECK(json_valid(roles))
) STRICT;
CREATE TRIGGER fixed_question BEFORE UPDATE ON questions BEGIN SELECT RAISE(ABORT,'immutable question'); END;
CREATE TABLE article_paragraphs (
    article_id INTEGER NOT NULL REFERENCES articles(article_id),
    paragraph INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    PRIMARY KEY (article_id,paragraph)
) STRICT, WITHOUT ROWID;


-- A change names its subject, never a location or a holder. NULL size is a withdrawal.
CREATE TABLE description_changes (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    subject_id INTEGER NOT NULL,
    body_bytes INTEGER CHECK (body_bytes>=0),
    UNIQUE(subject_id,event_id)
) STRICT;
CREATE TRIGGER fixed_description BEFORE UPDATE ON description_changes BEGIN SELECT RAISE(ABORT,'immutable description'); END;
CREATE TRIGGER retain_description BEFORE DELETE ON description_changes BEGIN SELECT RAISE(ABORT,'immutable description'); END;

-- One current edition per subject; earlier editions retain their own visibility.
CREATE TABLE descriptions (
    subject_id INTEGER PRIMARY KEY,
    bio_id INTEGER NOT NULL UNIQUE,
    FOREIGN KEY(subject_id,bio_id) REFERENCES description_changes(subject_id,event_id)
) STRICT;
CREATE VIEW profiles AS SELECT descriptions.subject_id member_id,bio_id,body_bytes
    FROM descriptions JOIN description_changes ON event_id=bio_id JOIN members ON id=descriptions.subject_id;

CREATE TABLE rooms (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 2), -- public, dm, group
    dm_low_id INTEGER REFERENCES identities(id),
    dm_high_id INTEGER REFERENCES identities(id),
    title TEXT,
    round_floor INTEGER NOT NULL DEFAULT 0 CHECK (round_floor>=0),
    CHECK ((kind=0) = (id=3)),
    UNIQUE(dm_low_id,dm_high_id),
    CHECK ((kind=1) = (dm_low_id IS NOT NULL)),
    CHECK ((kind=1) = (dm_high_id IS NOT NULL)),
    CHECK (dm_low_id < dm_high_id),
    CHECK ((kind=2) = (title IS NOT NULL))
) STRICT;
CREATE TABLE participants (
    room_id INTEGER NOT NULL REFERENCES rooms(id) CHECK (room_id!=3),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    seq INTEGER NOT NULL,
    read_seq INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (room_id,member_id),
    UNIQUE (member_id,seq)
) STRICT, WITHOUT ROWID;
CREATE TABLE messages (
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    seq INTEGER NOT NULL,
    message_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    sender INTEGER NOT NULL REFERENCES identities(id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    sent_at INTEGER NOT NULL,
    PRIMARY KEY (room_id,seq)
) STRICT;

-- Live space access is separate from fixed room participation. Events retain receipts only.
CREATE TABLE spaces (
    space_id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    title TEXT NOT NULL,
    version INTEGER NOT NULL CHECK(version>0),
    interior_of INTEGER NOT NULL REFERENCES entities(id),
    authority_id INTEGER NOT NULL REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX grant_bearers ON spaces(authority_id,space_id);
CREATE INDEX interiors ON spaces(interior_of,space_id);
CREATE TRIGGER exterior BEFORE INSERT ON spaces WHEN NOT EXISTS(
    SELECT 1 FROM identities WHERE id=NEW.interior_of UNION ALL SELECT 1 FROM custody WHERE id=NEW.interior_of)
    BEGIN SELECT RAISE(ABORT,'invalid exterior'); END;
CREATE TRIGGER retain_exterior BEFORE UPDATE OF space_id,interior_of ON spaces
    BEGIN SELECT RAISE(ABORT,'immutable exterior'); END;
CREATE TABLE stays (
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    membership_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    joined_at INTEGER NOT NULL,
    joined_version INTEGER NOT NULL CHECK(joined_version>0),
    residential INTEGER NOT NULL DEFAULT 0 CHECK(residential IN (0,1)),
    left_event INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED CHECK(left_event>membership_id),
    PRIMARY KEY(space_id,membership_id)
) STRICT, WITHOUT ROWID;
CREATE UNIQUE INDEX uninterrupted ON stays(space_id,member_id) WHERE left_event IS NULL;
CREATE INDEX spaces_by_member ON stays(member_id,joined_at,membership_id) WHERE left_event IS NULL;
CREATE VIEW space_members AS SELECT * FROM stays WHERE left_event IS NULL AND space_id<>(SELECT home_s FROM world);
CREATE TRIGGER retain_stay BEFORE UPDATE ON stays WHEN OLD.left_event IS NOT NULL OR NEW.left_event IS NULL
    OR OLD.space_id<>NEW.space_id OR OLD.member_id<>NEW.member_id OR OLD.membership_id<>NEW.membership_id
    OR OLD.joined_version<>NEW.joined_version OR OLD.joined_at<>NEW.joined_at OR OLD.residential<>NEW.residential
    BEGIN SELECT RAISE(ABORT,'immutable stay'); END;

-- Roster versions, not wall time, bound each uninterrupted membership. Never expose seq.
CREATE TABLE space_messages (
    seq INTEGER PRIMARY KEY,
    message_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    version INTEGER NOT NULL CHECK (version>0),
    sender INTEGER NOT NULL REFERENCES identities(id),
    sent_at INTEGER NOT NULL, -- seconds
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX space_discussion ON space_messages(space_id,version);

-- Each draft is complete. Multiple continuations of the same page are equally valid.
CREATE TABLE drafts (
    draft_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    parent_draft_id INTEGER REFERENCES drafts(draft_id) CHECK (parent_draft_id < draft_id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX drafts_by_space ON drafts(space_id);
CREATE INDEX continuations ON drafts(parent_draft_id);
CREATE VIEW space_drafts AS SELECT g.resource draft_id,g.permission,g.granted_event grant_id
    FROM live_grants g JOIN drafts d ON d.draft_id=g.resource AND d.space_id=g.subject
    WHERE permission IN ('read','continue');
CREATE VIEW guild_drafts AS SELECT resource draft_id,granted_event grant_id FROM live_grants
    WHERE subject=(SELECT home_s FROM world) AND permission='continue';
CREATE VIEW draft_grants AS SELECT resource draft_id,subject member_id,permission,granted_event grant_id
    FROM live_grants JOIN identities ON subject=id WHERE permission IN ('read','continue');
CREATE TABLE draft_paragraphs (
    draft_id INTEGER NOT NULL REFERENCES drafts(draft_id),
    paragraph INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    PRIMARY KEY (draft_id,paragraph)
) STRICT, WITHOUT ROWID;
CREATE TABLE draft_citations (
    draft_id INTEGER NOT NULL REFERENCES drafts(draft_id),
    position INTEGER NOT NULL,
    source_id INTEGER NOT NULL CHECK (source_id < draft_id),
    paragraph INTEGER NOT NULL,
    PRIMARY KEY (draft_id,position),
    FOREIGN KEY (source_id,paragraph) REFERENCES draft_paragraphs(draft_id,paragraph)
) STRICT, WITHOUT ROWID;
CREATE INDEX draft_backlinks ON draft_citations(source_id,draft_id);

-- The invitation is a letter. Its receipt fixes the deadline, not a second clock.
CREATE TABLE response_audience (
    message_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    member_id INTEGER NOT NULL REFERENCES identities(id),
    PRIMARY KEY (message_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX invited_to_respond ON response_audience(member_id,message_id);
CREATE TABLE responses (
    message_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    PRIMARY KEY (message_id,member_id),
    FOREIGN KEY (message_id,member_id) REFERENCES response_audience(message_id,member_id)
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
    SELECT i.id seq,i.id invite_id,i.issuer,i.digest,i.description_hash,i.object_o IS NOT NULL admission,
           i.destination_s,c.actor recipient,e.created_at,
           CASE WHEN i.revoked_event IS NOT NULL THEN 'revoked'
                WHEN i.accepted_event IS NOT NULL THEN 'used' ELSE 'unused' END state
    FROM invitations i JOIN events e ON e.id=i.issued_event LEFT JOIN events c ON c.id=i.contact_event;

CREATE TABLE revision_watches (
    member_id INTEGER NOT NULL REFERENCES identities(id),
    article_id INTEGER NOT NULL REFERENCES articles(article_id),
    PRIMARY KEY(member_id,article_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX watched_sources ON revision_watches(article_id);

-- A revision connects two publications, independently of their originals' lifetimes.
CREATE TABLE article_relations (
    article_id INTEGER NOT NULL REFERENCES articles(article_id),
    position INTEGER NOT NULL,
    source_id INTEGER NOT NULL REFERENCES articles(article_id) CHECK (source_id<article_id),
    PRIMARY KEY (article_id,position)
) STRICT, WITHOUT ROWID;
CREATE INDEX article_backlinks ON article_relations(source_id,article_id);

-- Resolve grants before exposing even the existence of a draft source.
CREATE TABLE article_drafts (
    article_id INTEGER NOT NULL REFERENCES articles(article_id),
    position INTEGER NOT NULL,
    draft_id INTEGER NOT NULL REFERENCES drafts(draft_id) CHECK (draft_id < article_id),
    paragraph INTEGER,
    PRIMARY KEY (article_id,position),
    FOREIGN KEY (draft_id,paragraph) REFERENCES draft_paragraphs(draft_id,paragraph)
) STRICT, WITHOUT ROWID;
CREATE INDEX articles_from_draft ON article_drafts(draft_id,article_id);
CREATE TABLE revision_notices (
    member_id INTEGER NOT NULL REFERENCES identities(id),
    revision_id INTEGER NOT NULL REFERENCES articles(article_id),
    PRIMARY KEY (member_id,revision_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX notices_by_revision ON revision_notices(revision_id);

-- Revoking guest access removes the grant, never the publication.
CREATE VIEW guest_articles AS SELECT resource article_id,granted_event grant_id FROM live_grants WHERE permission='guest';

-- Only newly written text owns blocks. Later uses name that immutable root.
CREATE TABLE originals (
    event_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    offset INTEGER NOT NULL,
    content BLOB NOT NULL,
    PRIMARY KEY (event_id,offset)
) STRICT, WITHOUT ROWID;

CREATE TABLE chat_blocks (
    member_id INTEGER NOT NULL REFERENCES identities(id),
    sender INTEGER NOT NULL REFERENCES identities(id),
    PRIMARY KEY (member_id,sender)
) STRICT, WITHOUT ROWID;
-- Only read letters beyond a gap need a separate mark.
CREATE TABLE read_marks (
    message_id INTEGER NOT NULL REFERENCES messages(message_id) ON DELETE CASCADE,
    member_id INTEGER NOT NULL REFERENCES identities(id),
    PRIMARY KEY (message_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE VIEW unread_mail AS
    SELECT p.member_id,m.* FROM participants p JOIN letters m USING(room_id) JOIN rooms r ON r.id=p.room_id
    WHERE m.seq>p.read_seq AND m.sender<>p.member_id AND NOT EXISTS (
        SELECT 1 FROM read_marks a WHERE a.message_id=m.message_id AND a.member_id=p.member_id
    ) AND (r.kind=1 OR NOT EXISTS (
        SELECT 1 FROM chat_blocks b WHERE b.member_id=p.member_id AND b.sender=m.sender
    ));

-- Signed custody envelope for objects sent in persistent letters.
CREATE TABLE letter_details (
    message_id INTEGER PRIMARY KEY REFERENCES messages(message_id),
    header TEXT NOT NULL CHECK(json_type(header,'$.parcel') IS 'object')
) STRICT;
CREATE TABLE resolutions (
    resolution_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    after_seq INTEGER NOT NULL DEFAULT 0 CHECK (after_seq >= 0 AND after_seq < seq),
    FOREIGN KEY(room_id,seq) REFERENCES messages(room_id,seq),
    UNIQUE(room_id,seq)
) STRICT;

-- Bind the request fingerprint to the non-prose conditions while the original
-- exists. After reclamation, auditing a V requires no surviving letter.
CREATE TABLE signature_proofs (
    event_id INTEGER PRIMARY KEY REFERENCES events(id),
    proof BLOB NOT NULL CHECK(length(proof)=32)
) STRICT;
CREATE TABLE promises (
    promise_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    issuer INTEGER NOT NULL REFERENCES identities(id),
    space_id INTEGER REFERENCES spaces(space_id),
    subject_promise_id INTEGER REFERENCES promises(promise_id),
    statement_bytes INTEGER NOT NULL CHECK(statement_bytes>0),
    text_digest TEXT,
    inherited_space INTEGER NOT NULL CHECK(inherited_space IN (0,1)),
    completion_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    delivery_bytes INTEGER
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
    confirmation_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY(promise_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX pending_review ON consents(member_id,promise_id) WHERE confirmation_id IS NULL;
-- A nomination is not consent. V is the terms version. Only the signed event
-- naming that V and the precise delivery expresses assent.
CREATE TRIGGER single_consent BEFORE UPDATE ON consents WHEN OLD.confirmation_id IS NOT NULL
    OR NEW.promise_id<>OLD.promise_id OR NEW.member_id<>OLD.member_id
BEGIN SELECT RAISE(ABORT,'immutable consent'); END;

CREATE TRIGGER immutable_signature BEFORE UPDATE OF promise_id,issuer,space_id,
    subject_promise_id,statement_bytes,text_digest,inherited_space ON promises
BEGIN SELECT RAISE(ABORT,'immutable signature'); END;
CREATE TRIGGER retain_signature BEFORE DELETE ON promises
BEGIN SELECT RAISE(ABORT,'immutable signature'); END;

-- A new stay starts a new history even if the wall clock hasn't advanced.
CREATE VIEW discussion AS
    SELECT s.membership_id,s.member_id reader,m.* FROM space_messages m
    JOIN space_members s USING(space_id) WHERE m.version>=s.joined_version;
-- Only uninterrupted readers of the invitation keep their seat. Never filter
-- the authors of responses by current membership.
CREATE VIEW response_readers AS
    SELECT a.message_id,a.member_id reader,m.room_id,NULL space_id,e.result->>'respond_until' respond_until
    FROM response_audience a JOIN messages m USING(message_id) JOIN events e ON e.id=a.message_id
    JOIN participants p ON p.room_id=m.room_id AND p.member_id=a.member_id
    UNION ALL
    SELECT a.message_id,a.member_id,NULL,d.space_id,e.result->>'respond_until'
    FROM response_audience a JOIN discussion d ON d.message_id=a.message_id AND d.reader=a.member_id
    JOIN events e ON e.id=a.message_id;
