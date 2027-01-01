-- A new letter can carry its own definitions even when it reuses the text.
CREATE TABLE enclosures (
    question_id INTEGER NOT NULL, message_id INTEGER NOT NULL REFERENCES deliveries(message_id),
    definition TEXT NOT NULL, roles TEXT NOT NULL, PRIMARY KEY(question_id,message_id)
) STRICT, WITHOUT ROWID;
CREATE INDEX letter_enclosures ON enclosures(message_id);
