-- Rebuild only the tables whose constraints change. The caller disables FK
-- enforcement for the swaps, reinstalls immutability triggers and checks FKs.
CREATE TABLE attempts_v2 (
    id TEXT PRIMARY KEY,
    task_id TEXT NOT NULL,
    version INTEGER NOT NULL,
    worker TEXT NOT NULL REFERENCES members(id),
    taken_at TEXT NOT NULL,
    deadline_at TEXT CHECK (deadline_at > taken_at), -- NULL for all M1 attempts
    UNIQUE (task_id,version),
    FOREIGN KEY (task_id,version) REFERENCES contracts(task_id,version)
) STRICT;
INSERT INTO attempts_v2 SELECT *,NULL FROM attempts;
DROP TABLE attempts;
ALTER TABLE attempts_v2 RENAME TO attempts;
CREATE INDEX working_attempts ON tasks(current_attempt) WHERE state='working';

CREATE TABLE events_v2 (
    id TEXT PRIMARY KEY,
    actor TEXT REFERENCES members(id),
    credential_id TEXT REFERENCES credentials(id),
    action TEXT NOT NULL,
    request_key TEXT,
    request_hash TEXT,
    object_id TEXT NOT NULL,
    created_at TEXT NOT NULL,
    result TEXT NOT NULL,
    CHECK ((action='timeout') = (actor IS NULL)),
    CHECK ((actor IS NULL) = (credential_id IS NULL)),
    CHECK ((actor IS NULL) = (request_key IS NULL)),
    CHECK ((actor IS NULL) = (request_hash IS NULL)),
    UNIQUE (actor,action,request_key)
) STRICT;
INSERT INTO events_v2 SELECT * FROM events;
DROP TABLE events;
ALTER TABLE events_v2 RENAME TO events;
CREATE UNIQUE INDEX timeout_once ON events(object_id) WHERE action='timeout';

DROP VIEW entries;
CREATE TABLE transfers_v2 (
    seq INTEGER PRIMARY KEY,
    event_id TEXT NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    kind TEXT NOT NULL CHECK (kind IN ('grant','fund','lock','pay','return','forfeit')),
    reference TEXT NOT NULL,
    source TEXT NOT NULL REFERENCES accounts(id),
    destination TEXT NOT NULL REFERENCES accounts(id),
    amount_g INTEGER NOT NULL CHECK (amount_g > 0),
    CHECK (source <> destination),
    UNIQUE (kind,reference)
) STRICT;
INSERT INTO transfers_v2 SELECT * FROM transfers;
DROP TABLE transfers;
ALTER TABLE transfers_v2 RENAME TO transfers;
CREATE INDEX by_source ON transfers(source);
CREATE INDEX by_destination ON transfers(destination);
CREATE VIEW entries AS
    SELECT seq,source AS account,-amount_g AS delta_g FROM transfers
    UNION ALL SELECT seq,destination,amount_g FROM transfers;

PRAGMA user_version = 2;
