-- Current development schema: one authoritative guild, no implicit seed members.
-- Unix milliseconds unless marked seconds. Outages shift service deadlines, not UTC events.
-- Keep independent rowids where append order (not object allocation order) matters for replay.
CREATE TABLE genesis (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    node_id INTEGER NOT NULL,
    guild_id INTEGER NOT NULL CHECK (guild_id <> node_id),
    currency INTEGER NOT NULL CHECK (currency=0), -- G
    policy INTEGER NOT NULL CHECK (policy=1), -- income-test-v1
    contract_rules INTEGER NOT NULL CHECK (contract_rules=1), -- settlement-v1
    public_fund_g INTEGER NOT NULL CHECK (public_fund_g >= 0),
    grant_g INTEGER NOT NULL CHECK (grant_g > 0),
    daily_g INTEGER NOT NULL CHECK (daily_g > 0),
    unclaimed_cap_g INTEGER NOT NULL CHECK (unclaimed_cap_g > 0),
    asset_limit_g INTEGER NOT NULL CHECK (asset_limit_g > 0),
    gift_threshold_g INTEGER NOT NULL CHECK (gift_threshold_g > asset_limit_g),
    created_at INTEGER NOT NULL
) STRICT;

-- Contract and bounty deadlines use service time. Event timestamps remain UTC.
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
INSERT INTO id_sequence VALUES (1,3);
CREATE TABLE invites (
    id INTEGER PRIMARY KEY,
    digest BLOB NOT NULL UNIQUE CHECK (length(digest)=32),
    issuer INTEGER REFERENCES members(id), -- NULL only for bootstrap
    created_at INTEGER NOT NULL -- seconds
) STRICT;
CREATE UNIQUE INDEX one_bootstrap ON invites((1)) WHERE issuer IS NULL;

-- Consumption is the unique reference itself, not a separate mutable flag.
CREATE TABLE members (
    id INTEGER PRIMARY KEY,
    invite_id INTEGER NOT NULL UNIQUE REFERENCES invites(id),
    joined_at INTEGER NOT NULL,
    discovery_filters TEXT -- private, NULL when not configured
) STRICT;
CREATE TABLE credentials (
    id INTEGER PRIMARY KEY,
    member_id INTEGER NOT NULL REFERENCES members(id),
    key_hash BLOB NOT NULL UNIQUE CHECK (length(key_hash)=32), -- SHA-256 of the ML-DSA public key
    purpose INTEGER NOT NULL CHECK (purpose IN (0,1)), -- login, recovery
    revoked_at INTEGER
) STRICT;
CREATE UNIQUE INDEX live_credential ON credentials(member_id,purpose) WHERE revoked_at IS NULL;

CREATE TABLE tasks (
    seq INTEGER PRIMARY KEY,
    id INTEGER NOT NULL UNIQUE,
    root_task_id INTEGER NOT NULL REFERENCES tasks(id), -- original tree, independent of retakes
    publisher INTEGER NOT NULL REFERENCES members(id),
    version INTEGER NOT NULL,
    state INTEGER NOT NULL CHECK (state BETWEEN 0 AND 4), -- open, working, submitted, completed, cancelled
    current_attempt INTEGER REFERENCES attempts(id),
    created_at INTEGER NOT NULL,
    completed_at INTEGER,
    cancelled_at INTEGER,
    open_until INTEGER NOT NULL,
    CHECK ((state IN (0,4)) = (current_attempt IS NULL)),
    CHECK ((state=4) = (cancelled_at IS NOT NULL)),
    CHECK ((state=3) = (completed_at IS NOT NULL)),
    FOREIGN KEY (id,version) REFERENCES contracts(task_id,version) DEFERRABLE INITIALLY DEFERRED
) STRICT;
-- Candidate keys only. Replace in the same transaction on each open version.
CREATE TABLE open_keys (
    kind INTEGER NOT NULL CHECK (kind IN (0,1)), -- tag, language
    key TEXT NOT NULL,
    seq INTEGER NOT NULL REFERENCES tasks(seq),
    PRIMARY KEY (kind,key,seq)
) STRICT, WITHOUT ROWID;
CREATE INDEX open_keys_by_task ON open_keys(seq);
-- Lossy prefilter for literal keyword subscriptions, never evidence of a match.
CREATE TABLE open_signatures (
    seq INTEGER PRIMARY KEY REFERENCES tasks(seq),
    unicode_version INTEGER NOT NULL CHECK (unicode_version>0), -- major.minor.patch, one byte each
    chars INTEGER NOT NULL,
    pairs INTEGER NOT NULL,
    target_member_id INTEGER REFERENCES members(id)
) STRICT;
CREATE INDEX open_targets ON open_signatures(target_member_id) WHERE target_member_id IS NOT NULL;
CREATE TRIGGER clear_open_keys AFTER UPDATE OF state,version ON tasks
WHEN OLD.state=0 AND (NEW.state!=0 OR NEW.version!=OLD.version)
BEGIN
    DELETE FROM open_keys WHERE seq=OLD.seq;
    DELETE FROM open_signatures WHERE seq=OLD.seq;
END;
CREATE INDEX tasks_by_root ON tasks(root_task_id,id);
-- Secondary indexes on rowid tables already end with the INTEGER PRIMARY KEY (seq).
CREATE INDEX open_tasks ON tasks(seq) WHERE state=0;
CREATE INDEX open_deadlines ON tasks(open_until) WHERE state=0;
CREATE TABLE contracts (
    task_id INTEGER NOT NULL REFERENCES tasks(id),
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    publication_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    criteria_bytes INTEGER NOT NULL CHECK (criteria_bytes>0),
    reward_g INTEGER NOT NULL CHECK (reward_g > 0),
    deposit_g INTEGER NOT NULL CHECK (deposit_g > 0),
    -- Per-version parameters. All versions share genesis.contract_rules.
    terms TEXT NOT NULL,
    parent_attempt_id INTEGER REFERENCES attempts(id), -- same historical attempt across reopens
    sponsor_event_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED, -- only on the version it funded
    PRIMARY KEY (task_id,version)
) STRICT, WITHOUT ROWID;
CREATE INDEX children_by_attempt ON contracts(parent_attempt_id) WHERE parent_attempt_id IS NOT NULL;
CREATE UNIQUE INDEX sponsored_versions ON contracts(sponsor_event_id) WHERE sponsor_event_id IS NOT NULL;
CREATE TABLE attempts (
    id INTEGER PRIMARY KEY,
    task_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    worker INTEGER NOT NULL REFERENCES members(id),
    taken_at INTEGER NOT NULL,
    deadline_at INTEGER NOT NULL, -- service time; audit compares against converted taken_at
    UNIQUE (task_id,version),
    FOREIGN KEY (task_id,version) REFERENCES contracts(task_id,version)
) STRICT;
CREATE INDEX working_attempts ON tasks(current_attempt) WHERE state=1;
CREATE INDEX active_by_publisher ON tasks(publisher) WHERE state IN (0,1);
CREATE INDEX pending_by_publisher ON tasks(publisher) WHERE state=2;
CREATE INDEX closed_by_publisher ON tasks(publisher,state,current_attempt,id,version) WHERE state IN (3,4);
CREATE TABLE submissions (
    attempt_id INTEGER NOT NULL UNIQUE REFERENCES attempts(id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    submitted_at INTEGER NOT NULL,
    review_until INTEGER NOT NULL -- service time, unlike submitted_at
) STRICT;

-- Each committed mutation also serves as its idempotency receipt.
CREATE TABLE "events" (
    -- Nested settlements can append before the triggering vote. Keep rowid as append order.
    id INTEGER NOT NULL UNIQUE,
    actor INTEGER REFERENCES members(id),
    credential_id INTEGER REFERENCES credentials(id),
    action INTEGER NOT NULL CHECK (action BETWEEN 0 AND 131), -- codes.ACTIONS
    request_key TEXT,
    request_hash BLOB CHECK (length(request_hash)=32),
    object_id INTEGER NOT NULL,
    created_at INTEGER NOT NULL,
    result TEXT NOT NULL,
    CHECK ((action<=6) = (actor IS NULL)),
    CHECK ((actor IS NULL) = (credential_id IS NULL)),
    CHECK ((actor IS NULL) = (request_key IS NULL)),
    CHECK ((actor IS NULL) = (request_hash IS NULL)),
    UNIQUE (actor,action,request_key)
) STRICT;
CREATE INDEX duty_changes ON events(object_id) WHERE action=21;
CREATE UNIQUE INDEX invitation_events ON events(object_id) WHERE action=19;
CREATE INDEX jury_choices ON events(actor) WHERE action IN (22,23);
CREATE UNIQUE INDEX execution_end ON events(object_id) WHERE action IN (11,12,1,10);
CREATE UNIQUE INDEX decline_priority_once ON events(object_id) WHERE action=18;

-- A report is private evidence, not an automatic sanction. Decisions and lifts are final events.
CREATE TABLE reports (
    seq INTEGER PRIMARY KEY,
    report_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    reporter_id INTEGER NOT NULL REFERENCES members(id),
    member_id INTEGER NOT NULL REFERENCES members(id),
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

CREATE TABLE delegations (
    seq INTEGER PRIMARY KEY,
    delegation_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    principal_id INTEGER NOT NULL REFERENCES members(id),
    agent_id INTEGER NOT NULL REFERENCES members(id),
    attempt_id INTEGER NOT NULL REFERENCES attempts(id),
    permission INTEGER NOT NULL CHECK (permission IN (0,1)), -- submit, extend
    amount_g INTEGER NOT NULL CHECK (amount_g >= 0),
    expires_at INTEGER NOT NULL,
    CHECK ((permission=0) = (amount_g=0)),
    CHECK (principal_id <> agent_id)
) STRICT;
CREATE INDEX grants_sent ON delegations(principal_id);
CREATE INDEX grants_received ON delegations(agent_id);
CREATE INDEX grants_by_attempt ON delegations(attempt_id,agent_id);
CREATE TABLE delegation_ends (
    delegation_id INTEGER NOT NULL UNIQUE REFERENCES delegations(delegation_id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;

-- No exclusive attempt or deposit. The server-assigned entry sequence breaks clock ties.
CREATE TABLE bounties (
    seq INTEGER PRIMARY KEY,
    bounty_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    publisher INTEGER NOT NULL REFERENCES members(id),
    title TEXT NOT NULL,
    criteria_bytes INTEGER NOT NULL CHECK (criteria_bytes>0),
    reward_g INTEGER NOT NULL CHECK (reward_g > 0)
) STRICT;
CREATE TABLE bounty_entries (
    seq INTEGER PRIMARY KEY,
    entry_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    bounty_id INTEGER NOT NULL REFERENCES bounties(bounty_id),
    author INTEGER NOT NULL REFERENCES members(id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    UNIQUE (bounty_id,author)
) STRICT;
CREATE INDEX bounty_queue ON bounty_entries(bounty_id);
CREATE UNIQUE INDEX end_bounty_once ON events(object_id) WHERE action IN (26,27,4);
-- Live projection only. The publication receipt fixes both deadlines; the queue clock
-- includes rejections, whose object_id is an entry rather than the bounty itself.
CREATE TABLE bounty_timers (
    bounty_id INTEGER PRIMARY KEY REFERENCES bounties(bounty_id),
    entry_until INTEGER NOT NULL,
    review_until INTEGER NOT NULL CHECK (review_until > entry_until),
    last_at INTEGER NOT NULL -- UTC of latest queue event
) STRICT;
CREATE INDEX bounty_due ON bounty_timers(review_until);
CREATE UNIQUE INDEX reject_entry_once ON events(object_id) WHERE action=28;

-- The opening event is the mandate. Closing stops new posts, not existing contracts.
CREATE TABLE budgets (
    seq INTEGER PRIMARY KEY,
    budget_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    title TEXT NOT NULL,
    reviewer_id INTEGER NOT NULL REFERENCES members(id)
) STRICT;
CREATE UNIQUE INDEX close_budget_once ON events(object_id) WHERE action=29;

-- A reminder belongs to one member and one exact contract version.
CREATE TABLE subscriptions (
    member_id INTEGER NOT NULL REFERENCES members(id),
    subscription_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    keyword TEXT NOT NULL,
    UNIQUE (member_id,keyword)
) STRICT;
CREATE TABLE opportunity_marks (
    member_id INTEGER NOT NULL REFERENCES members(id),
    task_id INTEGER NOT NULL,
    version INTEGER NOT NULL,
    seen INTEGER NOT NULL DEFAULT 0 CHECK (seen IN (0,1)),
    dismissed INTEGER NOT NULL DEFAULT 0 CHECK (dismissed IN (0,1)),
    bookmark_id INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY (member_id,task_id,version),
    FOREIGN KEY (task_id,version) REFERENCES contracts(task_id,version)
) STRICT, WITHOUT ROWID;
CREATE INDEX saved_opportunities ON opportunity_marks(member_id,task_id,version) WHERE bookmark_id IS NOT NULL;

-- Only actively shared articles. A citation keeps the publication ID, not a copy.
CREATE TABLE articles (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    article_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES members(id),
    published_at INTEGER NOT NULL, -- seconds
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE TABLE article_paragraphs (
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    paragraph INTEGER NOT NULL,
    start INTEGER NOT NULL,
    end INTEGER NOT NULL,
    PRIMARY KEY (article_id,paragraph)
) STRICT, WITHOUT ROWID;

-- Guild Q&A is published separately from articles. A choice must belong to this question.
CREATE TABLE questions (
    seq INTEGER PRIMARY KEY,
    question_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author INTEGER NOT NULL REFERENCES members(id),
    asked_at INTEGER NOT NULL, -- seconds
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    chosen_id INTEGER,
    FOREIGN KEY (question_id,chosen_id) REFERENCES answers(question_id,answer_id)
) STRICT;
CREATE TABLE answers (
    seq INTEGER PRIMARY KEY,
    answer_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    question_id INTEGER NOT NULL REFERENCES questions(question_id),
    author INTEGER NOT NULL REFERENCES members(id),
    answered_at INTEGER NOT NULL, -- seconds
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    cite_id INTEGER REFERENCES events(id),
    UNIQUE (question_id,answer_id)
) STRICT;

-- Only published self-descriptions appear in member discovery.
CREATE TABLE profiles (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    member_id INTEGER NOT NULL UNIQUE REFERENCES members(id),
    bio_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>=0),
    skills TEXT NOT NULL,
    share_record INTEGER NOT NULL CHECK (share_record IN (0,1)),
    share_credit INTEGER NOT NULL CHECK (share_credit IN (0,1))
) STRICT;

CREATE TABLE rooms (
    id INTEGER PRIMARY KEY,
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 2), -- public, dm, group
    dm_low_id INTEGER REFERENCES members(id),
    dm_high_id INTEGER REFERENCES members(id),
    title TEXT,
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
    member_id INTEGER NOT NULL REFERENCES members(id),
    seq INTEGER NOT NULL,
    read_seq INTEGER NOT NULL DEFAULT 0,
    PRIMARY KEY (room_id,member_id),
    UNIQUE (member_id,seq)
) STRICT, WITHOUT ROWID;
CREATE TABLE messages (
    room_id INTEGER NOT NULL REFERENCES rooms(id),
    seq INTEGER NOT NULL,
    message_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    sender INTEGER NOT NULL REFERENCES members(id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    sent_at INTEGER NOT NULL,
    attempt_id INTEGER REFERENCES attempts(id), -- optional DM label, not a submission
    reply_to_id INTEGER REFERENCES messages(message_id), -- same room, no inherited attempt label
    PRIMARY KEY (room_id,seq)
) STRICT;
CREATE INDEX messages_by_attempt ON messages(room_id,attempt_id,seq) WHERE attempt_id IS NOT NULL;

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
    member_id INTEGER NOT NULL REFERENCES members(id),
    membership_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    joined_at INTEGER NOT NULL,
    joined_version INTEGER NOT NULL CHECK (joined_version>0),
    PRIMARY KEY (space_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX spaces_by_member ON space_members(member_id,joined_at,membership_id);
CREATE TABLE space_offers (
    offer_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 2), -- invite, maintain, backup
    offered_at INTEGER NOT NULL,
    invitee_id INTEGER REFERENCES members(id),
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
    sender INTEGER NOT NULL REFERENCES members(id),
    sent_at INTEGER NOT NULL, -- seconds
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    reply_to_id INTEGER REFERENCES space_messages(message_id)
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
    member_id INTEGER NOT NULL REFERENCES members(id),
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

-- Advisory outline trials. No change to a contract, asset or the outline itself.
CREATE TABLE space_windows (
    seq INTEGER PRIMARY KEY,
    window_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    consent_until INTEGER NOT NULL,
    window_seconds INTEGER NOT NULL CHECK (window_seconds>0),
    previous_window_id INTEGER UNIQUE REFERENCES space_windows(window_id)
) STRICT;
CREATE INDEX window_archive ON space_windows(space_id);
CREATE TABLE window_members (
    window_id INTEGER NOT NULL REFERENCES space_windows(window_id),
    member_id INTEGER NOT NULL REFERENCES members(id),
    PRIMARY KEY (window_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE window_consents (
    window_id INTEGER NOT NULL,
    member_id INTEGER NOT NULL,
    consent_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    PRIMARY KEY (window_id,member_id),
    FOREIGN KEY (window_id,member_id) REFERENCES window_members(window_id,member_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE window_starts (
    window_id INTEGER PRIMARY KEY REFERENCES space_windows(window_id),
    opened_at INTEGER NOT NULL,
    closes_at INTEGER NOT NULL
) STRICT;
CREATE TABLE window_stops (
    window_id INTEGER PRIMARY KEY REFERENCES space_windows(window_id),
    stop_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    reason INTEGER NOT NULL CHECK (reason IN (0,1)), -- discussion, cancelled
    stopped_at INTEGER NOT NULL
) STRICT;
CREATE TABLE window_notes (
    window_id INTEGER PRIMARY KEY REFERENCES space_windows(window_id),
    note_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;

-- Immutable, explicitly shared space records. Authorship and time come from the receipt.
CREATE TABLE experiments (
    seq INTEGER PRIMARY KEY,
    experiment_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    work_id INTEGER,
    failed_attempts INTEGER NOT NULL CHECK (failed_attempts IN (0,1)),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    FOREIGN KEY (space_id,work_id) REFERENCES space_work(space_id,work_id)
) STRICT;
CREATE INDEX space_experiments ON experiments(space_id);
CREATE INDEX work_experiments ON experiments(work_id) WHERE work_id IS NOT NULL;

CREATE TABLE experiment_reviews (
    seq INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    experiment_id INTEGER NOT NULL REFERENCES experiments(experiment_id),
    finding INTEGER NOT NULL CHECK (finding BETWEEN 0 AND 3), -- common.FINDINGS
    basis INTEGER NOT NULL CHECK (basis IN (0,1)), -- firsthand, citation
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX reviews_by_experiment ON experiment_reviews(experiment_id);
CREATE INDEX experiment_counterexamples ON experiment_reviews(experiment_id) WHERE finding=1;

-- Opt-in shared board, including later members. Keep only the latest signed-off note.
CREATE TABLE space_work (
    seq INTEGER PRIMARY KEY,
    work_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    space_id INTEGER NOT NULL REFERENCES spaces(space_id),
    author_id INTEGER NOT NULL REFERENCES members(id),
    title TEXT NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    revision INTEGER NOT NULL DEFAULT 1 CHECK (revision>0),
    status INTEGER NOT NULL DEFAULT 0 CHECK (status BETWEEN 0 AND 3), -- open, claimed, blocked, done
    claimant_id INTEGER,
    expires_at INTEGER,
    wait_id INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    partner_id INTEGER,
    partner_state INTEGER CHECK (partner_state IN (0,1)), -- invited, joined
    partner_until INTEGER,
    checkpoint_id INTEGER REFERENCES work_checkpoints(checkpoint_id),
    successor_id INTEGER,
    transfer_until INTEGER,
    transfer_id INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    snoozed_until INTEGER,
    note_id INTEGER REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    note_bytes INTEGER CHECK (note_bytes>0),
    note_kind INTEGER CHECK (note_kind BETWEEN 0 AND 2), -- progress, blocked, done
    note_author_id INTEGER REFERENCES members(id),
    noted_at INTEGER,
    UNIQUE (space_id,work_id),
    FOREIGN KEY (space_id,claimant_id) REFERENCES space_members(space_id,member_id),
    FOREIGN KEY (space_id,partner_id) REFERENCES space_members(space_id,member_id),
    FOREIGN KEY (space_id,successor_id) REFERENCES space_members(space_id,member_id),
    CHECK (wait_id IS NULL OR claimant_id IS NOT NULL),
    CHECK (checkpoint_id IS NULL OR claimant_id IS NOT NULL),
    CHECK ((successor_id IS NULL) = (transfer_until IS NULL)),
    CHECK ((successor_id IS NULL) = (transfer_id IS NULL)),
    CHECK (snoozed_until IS NULL OR (transfer_id IS NOT NULL AND snoozed_until < transfer_until)),
    CHECK (successor_id IS NULL OR (checkpoint_id IS NOT NULL AND partner_id IS NULL
           AND successor_id<>claimant_id AND transfer_until<=expires_at)),
    CHECK ((partner_id IS NULL) = (partner_state IS NULL) AND (partner_id IS NULL) = (partner_until IS NULL)),
    CHECK (partner_id IS NULL OR (claimant_id IS NOT NULL AND partner_id<>claimant_id AND partner_until<=expires_at)),
    CHECK ((status IN (1,2)) = (claimant_id IS NOT NULL)),
    CHECK ((claimant_id IS NULL) = (expires_at IS NULL)),
    CHECK ((note_bytes IS NULL) = (note_kind IS NULL) AND (note_bytes IS NULL) = (note_author_id IS NULL)
           AND (note_bytes IS NULL) = (noted_at IS NULL) AND (note_bytes IS NULL) = (note_id IS NULL))
) STRICT;
CREATE INDEX work_board ON space_work(space_id);
CREATE INDEX work_by_claimant ON space_work(space_id,claimant_id);
CREATE INDEX work_by_partner ON space_work(space_id,partner_id) WHERE partner_id IS NOT NULL;
CREATE INDEX work_by_successor ON space_work(space_id,successor_id) WHERE successor_id IS NOT NULL;
CREATE INDEX pending_transfers ON space_work(successor_id,transfer_until,transfer_id) WHERE successor_id IS NOT NULL;
CREATE INDEX waiting_work ON space_work(claimant_id) WHERE wait_id IS NOT NULL;

-- Private sender queue. Until an explicit reply, the frozen deadline is the
-- earliest instant this row can appear, as an unanswered invitation.
CREATE TABLE transfer_results (
    transfer_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    work_id INTEGER NOT NULL REFERENCES space_work(work_id),
    space_id INTEGER NOT NULL,
    sender_id INTEGER NOT NULL,
    recipient_id INTEGER NOT NULL REFERENCES members(id),
    outcome INTEGER CHECK (outcome IN (0,1)), -- accepted, declined
    result_at INTEGER NOT NULL,
    FOREIGN KEY (space_id,sender_id) REFERENCES space_members(space_id,member_id) ON DELETE CASCADE
) STRICT;
CREATE INDEX results_by_sender ON transfer_results(sender_id,result_at,transfer_id);
CREATE INDEX results_by_membership ON transfer_results(space_id,sender_id);

-- Voluntary deltas survive lease changes, unlike the current lease's checkpoint pointer.
CREATE TABLE work_checkpoints (
    seq INTEGER PRIMARY KEY,
    checkpoint_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    work_id INTEGER NOT NULL REFERENCES space_work(work_id),
    revision INTEGER NOT NULL CHECK (revision>0),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX checkpoints_by_work ON work_checkpoints(work_id);

CREATE TABLE work_dependencies (
    work_id INTEGER NOT NULL REFERENCES space_work(work_id),
    prerequisite_id INTEGER NOT NULL REFERENCES space_work(work_id),
    PRIMARY KEY (work_id,prerequisite_id),
    CHECK (work_id<>prerequisite_id)
) STRICT, WITHOUT ROWID;

-- Reviews refer to an update event without retaining replaced note text.
CREATE TABLE work_reviews (
    seq INTEGER PRIMARY KEY,
    review_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    work_id INTEGER NOT NULL REFERENCES space_work(work_id),
    revision INTEGER NOT NULL CHECK (revision>0),
    note_id INTEGER NOT NULL REFERENCES events(id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
CREATE INDEX reviews_by_work ON work_reviews(work_id);

-- Immutable, separately authored handoffs; acceptance never extends access.
CREATE TABLE handoffs (
    handoff_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    author_id INTEGER NOT NULL REFERENCES members(id),
    recipient_id INTEGER NOT NULL REFERENCES members(id),
    opened_at INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    attempt_id INTEGER REFERENCES attempts(id),
    cover_bytes INTEGER NOT NULL CHECK (cover_bytes>=0),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    CHECK (author_id != recipient_id AND opened_at < expires_at)
) STRICT;
CREATE INDEX handoffs_sent ON handoffs(author_id,opened_at);
CREATE INDEX handoffs_received ON handoffs(recipient_id,opened_at);
CREATE TABLE handoff_decisions (
    handoff_id INTEGER PRIMARY KEY REFERENCES handoffs(handoff_id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    decision INTEGER NOT NULL CHECK (decision BETWEEN 0 AND 2), -- accepted, declined, withdrawn
    decided_at INTEGER NOT NULL
) STRICT;
-- Mutable private reminder, separate from both authored material and decisions.
CREATE TABLE handoff_snoozes (
    handoff_id INTEGER PRIMARY KEY REFERENCES handoffs(handoff_id),
    snoozed_until INTEGER NOT NULL
) STRICT;
-- At most one result per handoff, even when an accepted summary later expires.
CREATE TABLE handoff_checks (
    handoff_id INTEGER PRIMARY KEY REFERENCES handoffs(handoff_id)
) STRICT;

-- Unpaid peer review of one DM. The deadline is only for accepting the request.
CREATE TABLE review_requests (
    request_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    requester_id INTEGER NOT NULL REFERENCES members(id),
    recipient_id INTEGER NOT NULL REFERENCES members(id),
    message_id INTEGER NOT NULL REFERENCES messages(message_id),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    opened_at INTEGER NOT NULL,
    respond_by INTEGER NOT NULL,
    CHECK (requester_id != recipient_id AND opened_at < respond_by)
) STRICT;
CREATE INDEX reviews_sent ON review_requests(requester_id,opened_at);
CREATE INDEX reviews_received ON review_requests(recipient_id,opened_at);
CREATE TABLE review_acceptances (
    request_id INTEGER PRIMARY KEY REFERENCES review_requests(request_id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    accepted_at INTEGER NOT NULL
) STRICT;
CREATE TABLE review_endings (
    request_id INTEGER PRIMARY KEY REFERENCES review_requests(request_id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    ended_at INTEGER NOT NULL,
    outcome INTEGER NOT NULL CHECK (outcome IN (5,1,2,3)), -- withdrawn, declined, completed, returned
    body_bytes INTEGER CHECK (body_bytes>0),
    CHECK ((outcome=2) = (body_bytes IS NOT NULL))
) STRICT;
-- A request cannot reach the same status twice. Acknowledging acceptance never covers a report.
CREATE TABLE review_checks (
    request_id INTEGER NOT NULL REFERENCES review_requests(request_id),
    status INTEGER NOT NULL CHECK (status BETWEEN 0 AND 4), -- codes.REVIEW excluding withdrawn
    PRIMARY KEY (request_id,status)
) STRICT, WITHOUT ROWID;

-- One electorate per proposal, independent of chat cursors and contract arbitration.
CREATE TABLE polls (
    poll_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    room_id INTEGER REFERENCES rooms(id),
    space_id INTEGER REFERENCES spaces(space_id),
    space_version INTEGER,
    seq INTEGER NOT NULL,
    proposer_id INTEGER NOT NULL REFERENCES members(id),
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
    member_id INTEGER NOT NULL REFERENCES members(id),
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
    member_id INTEGER NOT NULL UNIQUE REFERENCES members(id),
    lease_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    renew_from INTEGER NOT NULL,
    expires_at INTEGER NOT NULL CHECK (expires_at > renew_from)
) STRICT;
CREATE INDEX lease_expiry ON name_leases(expires_at);

-- Keep private text separate from public contract versions and settlement receipts.
CREATE TABLE failure_notes (
    attempt_id INTEGER NOT NULL UNIQUE REFERENCES attempts(id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;

-- The submitted base state stops execution for either review or a pending
-- dispute. A penalty case references the attempt without inventing a delivery.
CREATE TABLE disputes (
    attempt_id INTEGER NOT NULL UNIQUE REFERENCES attempts(id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    initial_until INTEGER NOT NULL,
    unresolved_until INTEGER NOT NULL CHECK (unresolved_until > initial_until),
    system_note TEXT,
    body_bytes INTEGER CHECK (body_bytes>0),
    CHECK ((system_note IS NULL) <> (body_bytes IS NULL))
) STRICT;
CREATE VIEW effective_tasks AS
    SELECT t.seq,t.id,t.publisher,t.version,t.current_attempt,t.created_at,t.completed_at,
           t.cancelled_at,
           t.state=0 cancellable, t.state base_state,
           CASE t.state WHEN 0 THEN 'open' WHEN 1 THEN 'working'
                WHEN 2 THEN iif(d.attempt_id IS NULL,'submitted','disputed')
                WHEN 3 THEN 'completed' WHEN 4 THEN 'cancelled' END state
    FROM tasks t LEFT JOIN disputes d ON d.attempt_id=t.current_attempt;

-- One successor per dispute/offer. Never order competing proposals by wall time.
CREATE TABLE offers (
    seq INTEGER PRIMARY KEY,
    attempt_id INTEGER NOT NULL REFERENCES disputes(attempt_id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    after_id INTEGER NOT NULL UNIQUE REFERENCES events(id),
    publisher_refund_g INTEGER NOT NULL CHECK (publisher_refund_g >= 0)
) STRICT;
CREATE INDEX offers_by_attempt ON offers(attempt_id);
CREATE UNIQUE INDEX release_once ON events(object_id)
    WHERE action IN (9,15,5,6);

-- Sequential event IDs must not make the next jury predictable.
CREATE TABLE jury_draws (
    event_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    nonce BLOB NOT NULL CHECK (length(nonce)=16)
) STRICT;

-- Create all three seats atomically on escalation, never merely on submission.
CREATE TABLE arbitration_seats (
    seq INTEGER PRIMARY KEY,
    attempt_id INTEGER NOT NULL REFERENCES disputes(attempt_id),
    juror INTEGER NOT NULL REFERENCES members(id),
    case_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE (attempt_id,juror)
) STRICT;
CREATE INDEX seats_by_juror ON arbitration_seats(juror);
CREATE TABLE ballots (
    attempt_id INTEGER NOT NULL,
    juror INTEGER NOT NULL,
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    publisher_refund_g INTEGER NOT NULL CHECK (publisher_refund_g >= 0),
    verdict TEXT NOT NULL CHECK (json_valid(verdict)),
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0),
    PRIMARY KEY (attempt_id,juror),
    FOREIGN KEY (attempt_id,juror) REFERENCES arbitration_seats(attempt_id,juror)
) STRICT;
CREATE TABLE seat_departures (
    attempt_id INTEGER NOT NULL,
    juror INTEGER NOT NULL,
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    successor INTEGER,
    PRIMARY KEY (attempt_id,juror),
    FOREIGN KEY (attempt_id,juror) REFERENCES arbitration_seats(attempt_id,juror),
    FOREIGN KEY (attempt_id,successor) REFERENCES arbitration_seats(attempt_id,juror)
) STRICT;
-- Early initial results only. Without one, the dispute itself establishes
-- an unresolved result at initial_until, independent of scanner uptime.
CREATE TABLE initial_decisions (
    attempt_id INTEGER NOT NULL UNIQUE REFERENCES disputes(attempt_id),
    case_id INTEGER NOT NULL UNIQUE REFERENCES events(id),
    decision_id INTEGER NOT NULL UNIQUE REFERENCES ballots(event_id),
    publisher_refund_g INTEGER CHECK (publisher_refund_g >= 0),
    appeal_until INTEGER NOT NULL
) STRICT;
CREATE TABLE appeals (
    attempt_id INTEGER NOT NULL UNIQUE REFERENCES disputes(attempt_id),
    event_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    fallback_at INTEGER NOT NULL,
    body_bytes INTEGER NOT NULL CHECK (body_bytes>0)
) STRICT;
-- An appeal replaces the clock, not the provisional award. Only a new
-- majority (immediate release) can supersede it at adjudication.
CREATE VIEW dispute_deadlines AS
    SELECT d.attempt_id,d.event_id dispute_id,
           coalesce(a.fallback_at,i.appeal_until,d.unresolved_until) release_at,
           CASE WHEN a.event_id IS NULL AND i.attempt_id IS NULL THEN d.initial_until END initial_until,
           i.publisher_refund_g award_g
    FROM disputes d LEFT JOIN initial_decisions i USING(attempt_id)
    LEFT JOIN appeals a USING(attempt_id);
CREATE VIEW pending_releases AS
    SELECT t.id task_id,d.* FROM tasks t JOIN dispute_deadlines d ON d.attempt_id=t.current_attempt
    WHERE t.state=2;
CREATE VIEW pending_seats AS
    SELECT s.*,a.task_id,a.version,t.publisher,a.worker,
           (SELECT coalesce(initial_until,release_at) FROM dispute_deadlines
            WHERE attempt_id=s.attempt_id) release_at
    FROM arbitration_seats s JOIN attempts a ON a.id=s.attempt_id
    JOIN tasks t ON t.current_attempt=s.attempt_id AND t.id=a.task_id
    WHERE t.state=2
      AND NOT EXISTS (SELECT 1 FROM ballots b WHERE b.attempt_id=s.attempt_id AND b.juror=s.juror)
      AND NOT EXISTS (SELECT 1 FROM seat_departures d WHERE d.attempt_id=s.attempt_id AND d.juror=s.juror)
      AND NOT EXISTS (SELECT 1 FROM initial_decisions i WHERE i.case_id=s.case_id)
      AND NOT EXISTS (SELECT 1 FROM appeals p WHERE p.attempt_id=s.attempt_id AND p.event_id<>s.case_id);

-- Only active ciphertext lives here. Receipts never retain the payload.
CREATE TABLE memories (
    seq INTEGER PRIMARY KEY AUTOINCREMENT,
    owner INTEGER NOT NULL REFERENCES members(id),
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
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 7), -- codes.ACCOUNT
    owner INTEGER REFERENCES members(id),
    CHECK ((kind>=4) = (owner IS NULL))
) STRICT;
-- Visit one member's escrows in account ID order without fetching account rows.
CREATE INDEX accounts_by_owner ON accounts(owner,id,kind);

-- One positive amount and two endpoints enforce paired entries by construction.
CREATE TABLE transfers (
    seq INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 16), -- codes.TRANSFER
    reference INTEGER NOT NULL,
    source INTEGER NOT NULL REFERENCES accounts(id),
    destination INTEGER NOT NULL REFERENCES accounts(id),
    amount_g INTEGER NOT NULL CHECK (amount_g > 0),
    CHECK (source <> destination),
    UNIQUE (kind,reference)
) STRICT;
-- Cover both sides of the balance merge. Keep seq before amount_g so the
-- streams stay in ledger order and history cursors can still seek by seq.
CREATE INDEX by_source ON transfers(source,seq,amount_g);
CREATE INDEX by_destination ON transfers(destination,seq,amount_g);
-- Within one receipt, rowid (= seq) already orders the transfers.
CREATE INDEX transfers_by_event ON transfers(event_id);

-- Count only the original public stake, not sponsorships or prior forfeitures.
-- Prefer the source index per budget over scanning all personal funding by kind.
CREATE VIEW official_tasks AS
    SELECT b.budget_id,t.seq,t.id task_id,t.state,t.version,t.created_at,
           f.event_id funding_event_id,coalesce(p.event_id,r.event_id) closing_event_id,
           f.amount_g funding_g,coalesce(r.amount_g,0) refund_g,r.destination refund_to,
           CASE WHEN t.base_state IN (3,4) THEN 0 ELSE f.amount_g END escrow_g,
           CASE WHEN t.base_state=3 THEN f.amount_g-coalesce(r.amount_g,0) ELSE 0 END spent_g
    FROM budgets b JOIN transfers f ON f.source=b.budget_id AND +f.kind=0
    JOIN effective_tasks t ON t.id=f.reference
    LEFT JOIN transfers r ON r.kind=1 AND r.reference=f.destination
    LEFT JOIN transfers p ON p.kind=3 AND p.reference=t.id;

-- Append a new interval without modifying the original attempt or its locks.
CREATE TABLE extensions (
    attempt_id INTEGER NOT NULL REFERENCES attempts(id),
    starts_at INTEGER NOT NULL,
    deadline_at INTEGER NOT NULL CHECK (deadline_at > starts_at),
    lock_seq INTEGER NOT NULL UNIQUE REFERENCES transfers(seq),
    PRIMARY KEY (attempt_id,starts_at)
) STRICT;

-- The same effective deadline is used for reads, writes and timer scans.
CREATE VIEW effective_attempts AS
    SELECT a.id,a.task_id,a.version,a.worker,a.taken_at,a.deadline_at initial_deadline_at,
           coalesce((SELECT x.deadline_at FROM extensions x WHERE x.attempt_id=a.id
                     ORDER BY x.starts_at DESC LIMIT 1),a.deadline_at) deadline_at
    FROM attempts a;

-- A revocation is its own immutable receipt. Keep the original digest reserved.
CREATE UNIQUE INDEX revoke_invite_once ON events(object_id) WHERE action=20;
CREATE VIEW invite_status AS
    SELECT i.rowid seq,i.id invite_id,i.issuer,i.digest,i.created_at,
           CASE WHEN e.id IS NOT NULL THEN 'revoked'
                WHEN m.id IS NOT NULL THEN 'used'
                WHEN i.issuer IS NOT NULL AND issued.rowid < (SELECT max(rowid) FROM events
                     WHERE action=21 AND object_id=2) THEN 'revoked'
                ELSE 'unused' END state
    FROM invites i
    LEFT JOIN events issued ON issued.object_id=i.id AND issued.action=19
    LEFT JOIN members m ON m.invite_id=i.id
    LEFT JOIN events e ON e.object_id=i.id AND e.action=20;

-- Article discussions reference the publication receipt, never the removable article.
-- The opening post ID is also the topic ID. Global event IDs order posts even within a millisecond.
CREATE TABLE article_discussions (
    discussion_id INTEGER PRIMARY KEY,
    article_id INTEGER NOT NULL REFERENCES events(id),
    kind INTEGER NOT NULL CHECK (kind BETWEEN 0 AND 4), -- general, question, addition, challenge, verification
    last_post_id INTEGER NOT NULL,
    FOREIGN KEY (discussion_id,discussion_id) REFERENCES discussion_posts(discussion_id,post_id)
        DEFERRABLE INITIALLY DEFERRED,
    FOREIGN KEY (discussion_id,last_post_id) REFERENCES discussion_posts(discussion_id,post_id)
        DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE INDEX article_activity ON article_discussions(article_id,last_post_id);
CREATE INDEX article_kind_activity ON article_discussions(article_id,kind,last_post_id);
CREATE TABLE discussion_posts (
    post_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    discussion_id INTEGER NOT NULL REFERENCES article_discussions(discussion_id),
    reply_to_id INTEGER,
    author INTEGER NOT NULL REFERENCES members(id),
    posted_at INTEGER NOT NULL,
    body_bytes INTEGER CHECK (body_bytes>0),
    cite_article_id INTEGER REFERENCES events(id),
    cite_post_id INTEGER REFERENCES discussion_posts(post_id),
    paragraph INTEGER CHECK (paragraph IS NULL OR (paragraph>0 AND withdrawn_id IS NULL)), -- v89: on topic's article
    withdrawn_id INTEGER UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    UNIQUE (discussion_id,post_id),
    FOREIGN KEY (discussion_id,reply_to_id) REFERENCES discussion_posts(discussion_id,post_id),
    CHECK ((reply_to_id IS NULL) = (post_id=discussion_id)),
    CHECK (reply_to_id IS NULL OR reply_to_id<post_id),
    CHECK (cite_post_id IS NULL OR cite_post_id<post_id),
    CHECK ((withdrawn_id IS NULL AND body_bytes IS NOT NULL) OR
           (withdrawn_id IS NOT NULL AND body_bytes IS NULL AND cite_article_id IS NULL AND cite_post_id IS NULL))
) STRICT;

-- Private subscriptions. A topic watch, like an article watch, ends on withdrawal
-- of the article. Already delivered pointers and read positions survive independently.
CREATE TABLE discussion_watches (
    watch_id INTEGER PRIMARY KEY REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    member_id INTEGER NOT NULL REFERENCES members(id),
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    discussion_id INTEGER REFERENCES article_discussions(discussion_id)
) STRICT;
CREATE UNIQUE INDEX watching_articles ON discussion_watches(article_id,member_id) WHERE discussion_id IS NULL;
CREATE UNIQUE INDEX watching_topics ON discussion_watches(discussion_id,member_id) WHERE discussion_id IS NOT NULL;
CREATE INDEX watched_sources ON discussion_watches(article_id);
CREATE INDEX my_discussion_watches ON discussion_watches(member_id,watch_id);
CREATE TABLE muted_article_authors (
    member_id INTEGER PRIMARY KEY REFERENCES members(id)
) STRICT;

-- Only unacknowledged deliveries. Never persist copies of titles, excerpts or bodies.
CREATE TABLE discussion_notices (
    member_id INTEGER NOT NULL REFERENCES members(id),
    discussion_id INTEGER NOT NULL,
    post_id INTEGER NOT NULL,
    PRIMARY KEY (member_id,discussion_id,post_id),
    FOREIGN KEY (discussion_id,post_id) REFERENCES discussion_posts(discussion_id,post_id)
) STRICT, WITHOUT ROWID;
CREATE TABLE discussion_reads (
    member_id INTEGER NOT NULL REFERENCES members(id),
    discussion_id INTEGER NOT NULL,
    read_post_id INTEGER NOT NULL,
    PRIMARY KEY (member_id,discussion_id),
    FOREIGN KEY (discussion_id,read_post_id) REFERENCES discussion_posts(discussion_id,post_id)
) STRICT, WITHOUT ROWID;

-- Only the citing work owns the link. The event ID survives source withdrawal.
CREATE TABLE article_citations (
    article_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    position INTEGER NOT NULL,
    source_id INTEGER NOT NULL REFERENCES events(id) CHECK (source_id<article_id),
    paragraph INTEGER CHECK (paragraph>0),
    relation TEXT NOT NULL CHECK (relation IN ('citation','revision','response')),
    cite_post_id INTEGER REFERENCES discussion_posts(post_id) CHECK (cite_post_id<article_id),
    PRIMARY KEY (article_id,position)
) STRICT, WITHOUT ROWID;
CREATE INDEX article_backlinks ON article_citations(source_id,article_id);

-- Never number restricted sources among the public footnotes: a gap would disclose one.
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
    member_id INTEGER NOT NULL REFERENCES members(id),
    revision_id INTEGER NOT NULL REFERENCES articles(article_id) ON DELETE CASCADE,
    PRIMARY KEY (member_id,revision_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX notices_by_revision ON revision_notices(revision_id);

-- v90: current opt-ins only. Withdrawal also ends guest access.
CREATE TABLE guest_articles (
    article_id INTEGER PRIMARY KEY REFERENCES articles(article_id) ON DELETE CASCADE,
    grant_id INTEGER NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED
) STRICT;

-- One original per publishing event. Authorization belongs to the referencing domain.
CREATE TABLE originals (
    event_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    offset INTEGER NOT NULL,
    content BLOB NOT NULL,
    PRIMARY KEY (event_id,offset)
) STRICT, WITHOUT ROWID;

-- The envelope remains a stable position for replies and offline readers.
CREATE VIEW letters AS SELECT * FROM messages m WHERE EXISTS (
    SELECT 1 FROM originals WHERE event_id=m.message_id AND offset=0
);
CREATE TABLE chat_blocks (
    member_id INTEGER NOT NULL REFERENCES members(id),
    sender INTEGER NOT NULL REFERENCES members(id),
    PRIMARY KEY (member_id,sender)
) STRICT, WITHOUT ROWID;
CREATE VIEW unread_mail AS
    SELECT p.member_id,m.* FROM participants p JOIN letters m USING(room_id)
    WHERE m.seq>p.read_seq AND m.sender<>p.member_id AND NOT EXISTS (
        SELECT 1 FROM chat_blocks b WHERE b.member_id=p.member_id AND b.sender=m.sender
    );
