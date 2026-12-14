-- Append a new interval without modifying the original attempt or its locks.
CREATE TABLE extensions (
    attempt_id TEXT NOT NULL REFERENCES attempts(id),
    starts_at TEXT NOT NULL,
    deadline_at TEXT NOT NULL CHECK (deadline_at > starts_at),
    lock_seq INTEGER NOT NULL UNIQUE REFERENCES transfers(seq),
    PRIMARY KEY (attempt_id,starts_at)
) STRICT;

-- The same effective deadline is used for reads, writes and timer scans.
CREATE VIEW effective_attempts AS
    SELECT a.id,a.task_id,a.version,a.worker,a.taken_at,a.deadline_at initial_deadline_at,
           coalesce((SELECT x.deadline_at FROM extensions x WHERE x.attempt_id=a.id
                     ORDER BY x.starts_at DESC LIMIT 1),a.deadline_at) deadline_at
    FROM attempts a;

PRAGMA user_version = 4;
