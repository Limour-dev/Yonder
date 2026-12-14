-- A timeout and a voluntary abandonment are mutually exclusive for one attempt.
DROP INDEX timeout_once;
CREATE UNIQUE INDEX failure_once ON events(object_id) WHERE action IN ('timeout','abandon');

-- Keep private text separate from public contract versions and settlement receipts.
CREATE TABLE failure_notes (
    attempt_id TEXT PRIMARY KEY REFERENCES attempts(id),
    event_id TEXT NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 8192)
) STRICT;

PRAGMA user_version = 3;
