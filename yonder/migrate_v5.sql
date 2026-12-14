-- A dispute is a substate of submitted, not another execution interval.
CREATE TABLE disputes (
    attempt_id TEXT PRIMARY KEY REFERENCES submissions(attempt_id),
    event_id TEXT NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    body TEXT NOT NULL CHECK (length(body) BETWEEN 1 AND 8192)
) STRICT;
CREATE VIEW effective_tasks AS
    SELECT t.seq,t.id,t.publisher,t.version,t.current_attempt,t.created_at,t.completed_at,
           t.state base_state,
           CASE WHEN t.state='submitted' AND d.attempt_id IS NOT NULL THEN 'disputed'
                ELSE t.state END state
    FROM tasks t LEFT JOIN disputes d ON d.attempt_id=t.current_attempt;

-- One successor per dispute/offer. Never order competing proposals by wall time.
CREATE TABLE offers (
    seq INTEGER PRIMARY KEY,
    attempt_id TEXT NOT NULL REFERENCES disputes(attempt_id),
    event_id TEXT NOT NULL UNIQUE REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    after_id TEXT NOT NULL UNIQUE REFERENCES events(id),
    publisher_refund_g INTEGER NOT NULL CHECK (publisher_refund_g >= 0)
) STRICT;
CREATE INDEX offers_by_attempt ON offers(attempt_id,seq);
CREATE UNIQUE INDEX release_once ON events(object_id) WHERE action IN ('accept','settle');

PRAGMA user_version = 5;
