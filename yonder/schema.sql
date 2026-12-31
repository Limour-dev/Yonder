-- Current development schema: one authoritative guild, no implicit seed members.
-- Unix milliseconds unless marked seconds. Outages shift service deadlines, not UTC events.
-- Keep independent rowids where append order (not object allocation order) matters for replay.
CREATE TABLE genesis (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    node_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL CHECK (guild_id <> node_id),
    currency INTEGER NOT NULL CHECK (currency=0), -- G
    policy INTEGER NOT NULL CHECK (policy=2),
    contract_rules INTEGER NOT NULL CHECK (contract_rules=1), -- settlement-v1
    public_fund_g INTEGER NOT NULL CHECK (public_fund_g >= 0),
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

-- All server-issued objects share one namespace. 1/2 are system accounts, 3 is public chat.
CREATE TABLE id_sequence (
    singleton INTEGER PRIMARY KEY CHECK (singleton=1),
    last_id INTEGER NOT NULL CHECK (last_id>=3)
) STRICT;
INSERT INTO id_sequence VALUES (1,5); -- 4 records irreversible consumption; 5 is the first space
CREATE TABLE invites (
    id INTEGER PRIMARY KEY,
    digest BLOB NOT NULL UNIQUE CHECK (length(digest)=32),
    issuer INTEGER REFERENCES identities(id), -- NULL only for bootstrap
    created_at INTEGER NOT NULL -- seconds
) STRICT;
CREATE UNIQUE INDEX one_bootstrap ON invites((1)) WHERE issuer IS NULL;

-- Consumption is the unique reference itself, not a separate mutable flag.
CREATE TABLE identities (
    id INTEGER PRIMARY KEY,
    invite_id INTEGER UNIQUE REFERENCES invites(id),
    joined_at INTEGER CHECK ((invite_id IS NULL) = (joined_at IS NULL)),
    discovery_filters TEXT, -- private, NULL when not configured
    dm_retention TEXT NOT NULL DEFAULT 'persistent' CHECK (dm_retention IN ('persistent','temporary'))
) STRICT;
CREATE VIEW members AS SELECT * FROM identities WHERE invite_id IS NOT NULL;
CREATE TABLE letters_of_introduction (
    invitation INTEGER PRIMARY KEY REFERENCES invites(id),
    description_hash BLOB NOT NULL CHECK(length(description_hash)=32),
    admission INTEGER NOT NULL CHECK(admission IN (0,1)),
    recipient INTEGER REFERENCES identities(id),
    declined INTEGER NOT NULL DEFAULT 0 CHECK(declined IN (0,1))
) STRICT;
CREATE INDEX introductions_by_recipient ON letters_of_introduction(recipient);
CREATE VIEW contacts AS
    SELECT i.issuer actor,l.recipient peer FROM letters_of_introduction l JOIN invites i ON i.id=l.invitation
    WHERE l.recipient IS NOT NULL
    UNION ALL
    SELECT l.recipient,i.issuer FROM letters_of_introduction l JOIN invites i ON i.id=l.invitation
    WHERE l.recipient IS NOT NULL;
CREATE TABLE credentials (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES identities(id),
    key_hash BLOB NOT NULL UNIQUE CHECK (length(key_hash)=32), -- SHA-256 of the ML-DSA public key
    purpose INTEGER NOT NULL CHECK (purpose IN (0,1)), -- login, recovery
    revoked_at INTEGER
) STRICT;
CREATE UNIQUE INDEX live_credential ON credentials(member_id,purpose) WHERE revoked_at IS NULL;


-- Each committed mutation also serves as its idempotency receipt.
CREATE TABLE "events" (
    -- Nested settlements can append before the triggering vote. Keep rowid as append order.
    id INTEGER NOT NULL UNIQUE,
    actor INTEGER REFERENCES identities(id),
    credential_id INTEGER REFERENCES credentials(id),
    action INTEGER NOT NULL CHECK (action BETWEEN 0 AND 140 AND action NOT IN (29,50,57)), -- codes.ACTIONS
    request_key TEXT,
    request_hash BLOB CHECK (length(request_hash)=32),
    object_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    result TEXT NOT NULL,
    CHECK ((action<=6 OR action IN (100,129)) = (actor IS NULL)),
    CHECK ((actor IS NULL) = (credential_id IS NULL)),
    CHECK ((actor IS NULL) = (request_key IS NULL)),
    CHECK ((actor IS NULL) = (request_hash IS NULL)),
    UNIQUE (actor,action,request_key)
) STRICT;
-- Seek in append order rather than the request-key order of the receipt index.
CREATE INDEX duty_changes ON events(object_id) WHERE action=21;
CREATE UNIQUE INDEX invitation_events ON events(object_id) WHERE action=19;

-- A report is private evidence, not an automatic sanction. Decisions and lifts are final events.
CREATE TABLE reports (
    seq INTEGER PRIMARY KEY,
    report_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    reporter_id INTEGER NOT NULL REFERENCES identities(id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    CHECK (reporter_id <> member_id)
) STRICT;
CREATE INDEX reports_by_target ON reports(member_id);
CREATE INDEX reports_by_author ON reports(reporter_id);
CREATE TABLE rulings (
    report_id INTEGER NOT NULL UNIQUE REFERENCES reports(report_id),
    ruling_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    scope INTEGER NOT NULL CHECK (scope BETWEEN 0 AND 2), -- social, trade, dismissed
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    expires_at INTEGER,
    CHECK ((scope=2) = (expires_at IS NULL))
) STRICT;
CREATE UNIQUE INDEX one_restriction_action ON events(object_id,action)
    WHERE action IN (24,25);


-- A seal is the unique object with the same ID as a public account.
-- Only an immediate location is stored. Moving a vessel never rewrites its contents.
CREATE TABLE objects (
    id INTEGER PRIMARY KEY,
    holder INTEGER REFERENCES identities(id),
    deposit INTEGER UNIQUE REFERENCES invites(id),
    message_id INTEGER REFERENCES messages(message_id),
    space_id INTEGER REFERENCES interiors(space_id),
    attached_to INTEGER UNIQUE REFERENCES objects(id) CHECK (attached_to<>id),
    CHECK ((holder IS NOT NULL)+(deposit IS NOT NULL)+(message_id IS NOT NULL)+
           (space_id IS NOT NULL)+(attached_to IS NOT NULL)=1)
) STRICT;
CREATE INDEX possessions ON objects(holder,id);
CREATE INDEX contents ON objects(space_id,id);
CREATE TABLE fastenings (
    object_id INTEGER PRIMARY KEY REFERENCES objects(id),
    key_id INTEGER NOT NULL UNIQUE REFERENCES objects(id) CHECK(key_id<>object_id)
) STRICT;
CREATE VIEW fixed AS SELECT f.object_id FROM fastenings f JOIN objects k ON k.id=f.key_id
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
CREATE TRIGGER end_key_offers AFTER UPDATE OF holder ON objects
WHEN OLD.holder IS NOT NULL AND NEW.holder IS NOT OLD.holder
BEGIN
    DELETE FROM key_offers WHERE key_id=OLD.id;
END;
-- One terminal act per offer; a key that simply leaves custody has no such act.
CREATE UNIQUE INDEX key_outcome ON events(json_extract(result,'$.release_id')) WHERE action IN (134,139);

-- The first space has no enclosing object. A grant belongs to a bearer, never its maker.
CREATE TABLE interiors (
    space_id INTEGER PRIMARY KEY REFERENCES spaces(space_id),
    object_id INTEGER UNIQUE REFERENCES objects(id),
    authority_id INTEGER NOT NULL, -- held object, resident, or this space itself
    CHECK ((space_id=5)=(object_id IS NULL)),
    CHECK (space_id<>5 OR authority_id=space_id)
) STRICT;
CREATE INDEX grant_bearers ON interiors(authority_id,space_id);

-- Displays name originals. Removing one never changes an original or its custody.
CREATE TABLE displays (
    seq INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES interiors(space_id),
    reference TEXT NOT NULL,
    UNIQUE(space_id,reference)
) STRICT;
CREATE INDEX display_order ON displays(space_id,seq);
CREATE TABLE passages (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    space_id INTEGER NOT NULL REFERENCES interiors(space_id),
    bearer INTEGER NOT NULL, -- member or movable object in the common ID namespace
    acquire INTEGER NOT NULL CHECK (acquire IN (0,1)),
    UNIQUE(bearer,space_id)
) STRICT;
CREATE TABLE arrivals (
    invitation INTEGER PRIMARY KEY REFERENCES invites(id),
    space_id INTEGER NOT NULL REFERENCES interiors(space_id)
) STRICT;


-- Only actively shared articles. A citation keeps the publication ID, not a copy.
CREATE TABLE articles (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES identities(id),
    published_at INTEGER NOT NULL, -- seconds
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX articles_by_author ON articles(author,article_id);
CREATE TABLE relations (
    relation_id INTEGER PRIMARY KEY,
    creator INTEGER REFERENCES identities(id),
    title TEXT NOT NULL,
    roles TEXT NOT NULL CHECK(json_valid(roles)),
    CHECK((creator IS NULL) = (relation_id BETWEEN 1 AND 3))
) STRICT;
CREATE TRIGGER fixed_relation BEFORE UPDATE ON relations BEGIN SELECT RAISE(ABORT,'immutable relation'); END;
CREATE TRIGGER retain_relation BEFORE DELETE ON relations BEGIN SELECT RAISE(ABORT,'immutable relation'); END;

CREATE TABLE questions (
    question_id INTEGER PRIMARY KEY CHECK(question_id>0),
    definition TEXT NOT NULL UNIQUE CHECK(json_valid(definition)),
    roles TEXT NOT NULL CHECK(json_valid(roles))
) STRICT;
CREATE TRIGGER fixed_question BEFORE UPDATE ON questions BEGIN SELECT RAISE(ABORT,'immutable question'); END;
CREATE TABLE assertions (
    assertion_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    statement TEXT NOT NULL
) STRICT;
CREATE TABLE article_paragraphs (
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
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
    skills TEXT NOT NULL DEFAULT '[]',
    share_record INTEGER NOT NULL DEFAULT 0 CHECK (share_record IN (0,1)),
    response TEXT,
    UNIQUE(subject_id,event_id)
) STRICT;
CREATE TRIGGER fixed_description BEFORE UPDATE ON description_changes BEGIN SELECT RAISE(ABORT,'immutable description'); END;
CREATE TRIGGER retain_description BEFORE DELETE ON description_changes BEGIN SELECT RAISE(ABORT,'immutable description'); END;

-- Only current descriptions participate in discovery. Preserve directory position on edits.
CREATE TABLE descriptions (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    subject_id INTEGER NOT NULL UNIQUE,
    bio_id INTEGER NOT NULL UNIQUE,
    FOREIGN KEY(subject_id,bio_id) REFERENCES description_changes(subject_id,event_id)
) STRICT;
CREATE VIEW profiles AS SELECT seq,descriptions.subject_id member_id,bio_id,body_bytes,skills,share_record,response
    FROM descriptions JOIN description_changes ON event_id=bio_id JOIN members ON id=descriptions.subject_id;

CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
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
INSERT INTO rooms(id,kind) VALUES (3,0);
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
    space_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER REFERENCES rooms(id), -- historical source, not an access grant
    title TEXT NOT NULL,
    maintainer_id INTEGER,
    version INTEGER NOT NULL CHECK (version>0),
    FOREIGN KEY (space_id,maintainer_id) REFERENCES space_members(space_id,member_id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE TABLE space_members (
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    membership_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    joined_at INTEGER NOT NULL,
    joined_version INTEGER NOT NULL CHECK (joined_version>0),
    PRIMARY KEY (space_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX spaces_by_member ON space_members(member_id,joined_at,membership_id);
CREATE TABLE space_offers (
    offer_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 2), -- invite, maintain, backup
    offered_at INTEGER NOT NULL,
    invitee_id INTEGER REFERENCES identities(id),
    accepted_at INTEGER,
    expires_at INTEGER,
    -- A single derived invitation dies with its grant. Neither can outlive the original deadline.
    backup_id INTEGER UNIQUE REFERENCES space_offers(offer_id) ON DELETE CASCADE,
    CHECK ((kind=2) = (invitee_id IS NOT NULL)),
    CHECK (accepted_at IS NULL OR kind=2),
    CHECK (backup_id IS NULL OR kind=0),
    CHECK ((kind=2 OR backup_id IS NOT NULL) = (expires_at IS NOT NULL)),
    UNIQUE (space_id,member_id,kind)
) STRICT;
CREATE UNIQUE INDEX one_successor ON space_offers(space_id) WHERE kind=1;
CREATE UNIQUE INDEX one_backup ON space_offers(space_id) WHERE kind=2;
CREATE INDEX offers_by_member ON space_offers(member_id,offered_at,offer_id);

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
-- No row: joining alone confers no rights to this version.
CREATE TABLE space_drafts (
    draft_id INTEGER PRIMARY KEY REFERENCES drafts(draft_id),
    permission TEXT NOT NULL CHECK (permission IN ('read','continue')),
    grant_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE TABLE guild_drafts (
    draft_id INTEGER PRIMARY KEY REFERENCES drafts(draft_id),
    grant_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE TABLE draft_grants (
    draft_id INTEGER NOT NULL REFERENCES drafts(draft_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    permission TEXT NOT NULL CHECK (permission IN ('read','continue')),
    grant_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY (draft_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX drafts_for_member ON draft_grants(member_id,draft_id);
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

-- One electorate per proposal, independent of chat cursors and contract arbitration.
CREATE TABLE polls (
    poll_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER REFERENCES rooms(id),
    space_id INTEGER REFERENCES spaces(space_id),
    space_version INTEGER,
    seq INTEGER NOT NULL,
    proposer_id INTEGER NOT NULL REFERENCES identities(id),
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    rule INTEGER NOT NULL CHECK (rule IN (0,1)), -- survey, majority
    quorum INTEGER CHECK (quorum > 0),
    opened_at INTEGER NOT NULL,
    closes_at INTEGER NOT NULL CHECK (closes_at > opened_at),
    previous_poll_id INTEGER REFERENCES polls(poll_id),
    CHECK ((rule=1) = (quorum IS NOT NULL)),
    CHECK ((room_id IS NULL) != (space_id IS NULL)),
    CHECK ((space_version IS NULL) = (space_id IS NULL)),
    UNIQUE (space_id,seq),
    UNIQUE (room_id,seq)
) STRICT;
CREATE TABLE poll_voters (
    poll_id INTEGER NOT NULL REFERENCES polls(poll_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    PRIMARY KEY (poll_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX member_polls ON poll_voters(member_id,poll_id);
CREATE INDEX space_poll_deadlines ON polls(space_id,closes_at);
CREATE TABLE poll_cancellations (
    poll_id INTEGER PRIMARY KEY REFERENCES polls(poll_id),
    leave_event_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    cancelled_at INTEGER NOT NULL
) STRICT;
CREATE TABLE poll_votes (
    poll_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    choice INTEGER NOT NULL CHECK (choice BETWEEN 0 AND 2), -- yes, no, abstain
    body_bytes INTEGER CHECK (body_bytes>0),
    PRIMARY KEY (poll_id,member_id),
    FOREIGN KEY (poll_id,member_id) REFERENCES poll_voters(poll_id,member_id)
) STRICT, WITHOUT ROWID;
-- Current projection only. Events retain the original leases.
CREATE TABLE name_leases (
    name_key TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    member_id INTEGER NOT NULL UNIQUE REFERENCES identities(id),
    lease_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    renew_from INTEGER NOT NULL,
    expires_at INTEGER NOT NULL CHECK (expires_at > renew_from)
) STRICT;
CREATE INDEX lease_expiry ON name_leases(expires_at);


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

CREATE TABLE accounts (
    id INTEGER PRIMARY KEY,
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 8), -- codes.ACCOUNT
    owner INTEGER REFERENCES identities(id),
    CHECK (kind=8 OR ((kind BETWEEN 4 AND 7) = (owner IS NULL)))
) STRICT;
-- Visit one member's escrows in account ID order without fetching account rows.
CREATE INDEX accounts_by_owner ON accounts(owner,id,kind);

-- One positive amount and two endpoints enforce paired entries by construction.
CREATE TABLE transfers (
    seq INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    kind INTEGER NOT NULL CHECK (kind IN (7,15,16,17,18,19,20,21)), -- codes.TRANSFER
    reference INTEGER NOT NULL,
    source INTEGER NOT NULL REFERENCES accounts(id),
    destination INTEGER NOT NULL REFERENCES accounts(id),
    amount_g INTEGER NOT NULL CHECK (amount_g > 0),
    CHECK (source <> destination),
    UNIQUE (kind,reference)
) STRICT;
-- Cover both sides of every balance; history cursors can still seek by seq.
CREATE INDEX by_source ON transfers(source,seq,amount_g);
CREATE INDEX by_destination ON transfers(destination,seq,amount_g);
-- Within one receipt, rowid (= seq) already orders the transfers.
CREATE INDEX transfers_by_event ON transfers(event_id);


-- A revocation is its own immutable receipt. Keep the original digest reserved.
CREATE UNIQUE INDEX revoke_invite_once ON events(object_id) WHERE action=20;
CREATE VIEW invite_status AS
    SELECT i.rowid seq,i.id invite_id,i.issuer,i.digest,i.created_at,
           CASE WHEN e.id IS NOT NULL OR l.declined THEN 'revoked'
                WHEN m.id IS NOT NULL OR (l.admission=0 AND l.recipient IS NOT NULL) THEN 'used'
                ELSE 'unused' END state
    FROM invites i
    LEFT JOIN letters_of_introduction l ON l.invitation=i.id
    LEFT JOIN members m ON m.invite_id=i.id
    LEFT JOIN events e ON e.object_id=i.id AND e.action=20;

CREATE TABLE revision_watches (
    member_id INTEGER NOT NULL REFERENCES identities(id),
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    PRIMARY KEY(member_id,article_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX watched_sources ON revision_watches(article_id);

-- Formal declarations belong to the later work. A target event survives withdrawal.
CREATE TABLE article_relations (
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    source_id INTEGER NOT NULL REFERENCES events(id) CHECK (source_id<article_id),
    relation TEXT NOT NULL CHECK (relation='revision'),
    PRIMARY KEY (article_id,position)
) STRICT, WITHOUT ROWID;
CREATE INDEX article_backlinks ON article_relations(source_id,article_id);

-- Resolve grants before exposing even the existence of a draft source.
CREATE TABLE article_drafts (
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    draft_id INTEGER NOT NULL REFERENCES drafts(draft_id) CHECK (draft_id < article_id),
    paragraph INTEGER,
    PRIMARY KEY (article_id,position),
    FOREIGN KEY (draft_id,paragraph) REFERENCES draft_paragraphs(draft_id,paragraph)
) STRICT, WITHOUT ROWID;
CREATE INDEX articles_from_draft ON article_drafts(draft_id,article_id);
CREATE TABLE revision_notices (
    member_id INTEGER NOT NULL REFERENCES identities(id),
    revision_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    PRIMARY KEY (member_id,revision_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX notices_by_revision ON revision_notices(revision_id);

-- Current opt-ins only. Withdrawal also ends guest access.
CREATE TABLE guest_articles (
    article_id INTEGER PRIMARY KEY REFERENCES articles(article_id) ON DELETE CASCADE,
    grant_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;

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

-- Optional envelope metadata; the original body stays in originals.
CREATE TABLE letter_details (
    message_id INTEGER PRIMARY KEY REFERENCES messages(message_id),
    header TEXT NOT NULL
) STRICT;
CREATE TABLE resolutions (
    resolution_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER NOT NULL,
    seq INTEGER NOT NULL,
    after_seq INTEGER NOT NULL DEFAULT 0 CHECK (after_seq >= 0 AND after_seq < seq),
    FOREIGN KEY(room_id,seq) REFERENCES messages(room_id,seq),
    UNIQUE(room_id,seq)
) STRICT;
CREATE TABLE collaborations (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    record_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    resolution_id INTEGER NOT NULL UNIQUE REFERENCES resolutions(resolution_id),
    proposer INTEGER NOT NULL REFERENCES identities(id),
    peer_id INTEGER NOT NULL REFERENCES identities(id),
    summary TEXT NOT NULL,
    skills TEXT NOT NULL,
    review TEXT,
    published INTEGER NOT NULL DEFAULT 0 CHECK (published IN (0,1))
) STRICT;
CREATE INDEX collaborations_by_author ON collaborations(proposer, published, seq);
CREATE INDEX collaborations_by_peer ON collaborations(peer_id, published, seq);

-- Notices and promises share visibility, not a lifecycle. IDs are publication events.
CREATE TABLE issues (
    issue_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES identities(id),
    space_id INTEGER REFERENCES spaces(space_id),
    title TEXT NOT NULL,
    revision_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body_bytes INTEGER NOT NULL,
    closed_at INTEGER
) STRICT;
CREATE INDEX issues_board ON issues(space_id,closed_at IS NULL,issue_id);
CREATE TABLE clauses (
    clause_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    revision_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES identities(id),
    title TEXT NOT NULL,
    template TEXT NOT NULL,
    derived_from INTEGER REFERENCES events(id)
) STRICT;
CREATE TABLE promises (
    promise_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    issuer INTEGER NOT NULL REFERENCES identities(id),
    space_id INTEGER REFERENCES spaces(space_id),
    subject_issue_id INTEGER REFERENCES issues(issue_id),
    subject_promise_id INTEGER REFERENCES promises(promise_id),
    clause_revision_id INTEGER REFERENCES events(id),
    statement_bytes INTEGER NOT NULL CHECK(statement_bytes>0),
    form_input TEXT NOT NULL,
    completion_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    delivery_bytes INTEGER,
    CHECK(subject_issue_id IS NULL OR subject_promise_id IS NULL)
) STRICT;
CREATE INDEX by_issuer ON promises(issuer,promise_id);
CREATE INDEX by_subject ON promises(subject_promise_id,promise_id);
CREATE INDEX by_audience ON promises(space_id,promise_id);
CREATE TABLE promise_links (
    issue_id INTEGER NOT NULL REFERENCES issues(issue_id),
    promise_id INTEGER NOT NULL REFERENCES promises(promise_id),
    PRIMARY KEY(issue_id,promise_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE reservations (
    promise_id INTEGER PRIMARY KEY REFERENCES promises(promise_id),
    work_id INTEGER NOT NULL REFERENCES promises(promise_id),
    amount_g INTEGER NOT NULL CHECK(amount_g>0),
    deadline_at INTEGER NOT NULL,
    last_at INTEGER NOT NULL
) STRICT;
CREATE INDEX reservations_due ON reservations(deadline_at);
CREATE INDEX reserved_for ON reservations(work_id);
CREATE TABLE reviewers (
    promise_id INTEGER NOT NULL REFERENCES promises(promise_id),
    member_id INTEGER NOT NULL REFERENCES identities(id),
    confirmation_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY(promise_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX pending_review ON reviewers(member_id,promise_id) WHERE confirmation_id IS NULL;
