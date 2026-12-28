-- A private question has exactly the lifetime of its containing original.
CREATE TABLE enclosures (
    question_id INTEGER NOT NULL, message_id INTEGER NOT NULL, definition TEXT NOT NULL, roles TEXT NOT NULL,
    first_block INTEGER NOT NULL DEFAULT 0 CHECK(first_block=0), PRIMARY KEY(question_id,message_id),
    FOREIGN KEY(message_id,first_block) REFERENCES originals(event_id,offset) ON DELETE CASCADE
) STRICT, WITHOUT ROWID;
CREATE INDEX letter_enclosures ON enclosures(message_id);
