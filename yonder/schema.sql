-- Migration 1: one authoritative guild on this node. No implicit seed members.
CREATE TABLE genesis (
    singleton INTEGER PRIMARY KEY CHECK (singleton = 1),
    id TEXT NOT NULL UNIQUE,
    node_id TEXT NOT NULL UNIQUE,
    guild_id TEXT NOT NULL UNIQUE,
    currency TEXT NOT NULL CHECK (currency = 'G'),
    policy TEXT NOT NULL,
    grant_g INTEGER NOT NULL CHECK (grant_g > 0),
    created_at TEXT NOT NULL
) STRICT;

CREATE TABLE invites (
    id TEXT PRIMARY KEY,
    digest TEXT NOT NULL UNIQUE,
    issuer TEXT REFERENCES members(id), -- NULL only for bootstrap
    created_at TEXT NOT NULL
) STRICT;
CREATE UNIQUE INDEX one_bootstrap ON invites((1)) WHERE issuer IS NULL;

-- Consumption is the unique reference itself, not a separate mutable flag.
CREATE TABLE members (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    invite_id TEXT NOT NULL UNIQUE REFERENCES invites(id),
    joined_at TEXT NOT NULL
) STRICT;
CREATE TABLE credentials (
    id TEXT PRIMARY KEY,
    member_id TEXT NOT NULL REFERENCES members(id),
    digest TEXT NOT NULL UNIQUE,
    revoked_at TEXT
) STRICT;

CREATE TABLE tasks (
    seq INTEGER PRIMARY KEY,
    id TEXT NOT NULL UNIQUE,
    guild_id TEXT NOT NULL REFERENCES genesis(guild_id),
    publisher TEXT NOT NULL REFERENCES members(id),
    version INTEGER NOT NULL,
    state TEXT NOT NULL CHECK (state IN ('open','working','submitted','completed')),
    current_attempt TEXT REFERENCES attempts(id),
    created_at TEXT NOT NULL,
    completed_at TEXT,
    CHECK ((state = 'open') = (current_attempt IS NULL)),
    CHECK ((state = 'completed') = (completed_at IS NOT NULL)),
    FOREIGN KEY (id,version) REFERENCES contracts(task_id,version) DEFERRABLE INITIALLY DEFERRED
) STRICT;
CREATE TABLE contracts (
    task_id TEXT NOT NULL REFERENCES tasks(id),
    version INTEGER NOT NULL,
    title TEXT NOT NULL,
    criteria TEXT NOT NULL,
    reward_g INTEGER NOT NULL CHECK (reward_g > 0),
    deposit_g INTEGER NOT NULL CHECK (deposit_g > 0),
    terms TEXT NOT NULL,
    PRIMARY KEY (task_id,version)
) STRICT;
CREATE TABLE attempts (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL UNIQUE, -- one attempt only in M1
    version INTEGER NOT NULL,
    worker TEXT NOT NULL REFERENCES members(id),
    taken_at TEXT NOT NULL,
    FOREIGN KEY (task_id,version) REFERENCES contracts(task_id,version)
) STRICT;
CREATE TABLE submissions (
    attempt_id TEXT PRIMARY KEY REFERENCES attempts(id),
    body TEXT NOT NULL,
    submitted_at TEXT NOT NULL
) STRICT;

-- Each committed mutation also serves as its idempotency receipt.
CREATE TABLE events (
    id TEXT PRIMARY KEY,
    actor TEXT NOT NULL REFERENCES members(id),
    credential_id TEXT NOT NULL REFERENCES credentials(id),
    action TEXT NOT NULL,
    request_key TEXT NOT NULL,
    request_hash TEXT NOT NULL,
    object_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    result TEXT NOT NULL,
    UNIQUE (actor,action,request_key)
) STRICT;
CREATE TABLE accounts (
    id TEXT PRIMARY KEY,
    kind TEXT NOT NULL CHECK (kind IN ('issuance','wallet','reward','deposit')),
    owner TEXT REFERENCES members(id),
    CHECK ((kind = 'issuance') = (owner IS NULL))
) STRICT;
CREATE INDEX accounts_by_owner ON accounts(owner);

-- One positive amount and two endpoints enforce paired entries by construction.
CREATE TABLE transfers (
    seq INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    kind TEXT NOT NULL CHECK (kind IN ('grant','fund','lock','pay','return')),
    reference TEXT NOT NULL,
    source TEXT NOT NULL REFERENCES accounts(id),
    destination TEXT NOT NULL REFERENCES accounts(id),
    amount_g INTEGER NOT NULL CHECK (amount_g > 0),
    CHECK (source <> destination),
    UNIQUE (kind,reference)
) STRICT;
CREATE INDEX by_source ON transfers(source);
CREATE INDEX by_destination ON transfers(destination);
CREATE VIEW entries AS
    SELECT seq,source AS account,-amount_g AS delta_g FROM transfers
    UNION ALL SELECT seq,destination,amount_g FROM transfers;

PRAGMA user_version = 1;
