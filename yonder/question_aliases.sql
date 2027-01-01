-- Only a proved Q equivalence can retire an address. No private or expired
-- spelling is retained here. Exact source is resolved separately at read time.
CREATE TABLE question_aliases (
    alias_id INTEGER PRIMARY KEY REFERENCES definition_addresses CHECK(alias_id<>question_id),
    question_id INTEGER NOT NULL REFERENCES definition_addresses
) STRICT;
CREATE INDEX by_question ON question_aliases(question_id);
CREATE TRIGGER fixed_alias BEFORE UPDATE OF alias_id ON question_aliases
BEGIN SELECT RAISE(ABORT,'immutable question address'); END;
CREATE TRIGGER retain_alias BEFORE DELETE ON question_aliases
BEGIN SELECT RAISE(ABORT,'immutable question address'); END;
CREATE VIEW questions AS SELECT question_id,definition,roles FROM definitions d
    WHERE NOT EXISTS(SELECT 1 FROM question_aliases WHERE alias_id=d.question_id) GROUP BY question_id;
