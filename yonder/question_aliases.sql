-- Retired spellings keep their exact preimages for collision checks. Only questions
-- are executable. Every alias points directly to a live question, never another alias.
CREATE TABLE question_aliases (
    alias_id INTEGER PRIMARY KEY CHECK(alias_id>0 AND alias_id<>question_id),
    question_id INTEGER NOT NULL REFERENCES questions(question_id),
    definition TEXT NOT NULL CHECK(json_valid(definition))
) STRICT;
CREATE INDEX by_question ON question_aliases(question_id);
CREATE TRIGGER retain_question BEFORE DELETE ON questions WHEN NOT EXISTS (
    SELECT 1 FROM question_aliases WHERE alias_id=OLD.question_id AND definition=OLD.definition
) BEGIN SELECT RAISE(ABORT,'immutable question'); END;
CREATE TRIGGER reserved_question BEFORE INSERT ON questions WHEN EXISTS (
    SELECT 1 FROM question_aliases WHERE alias_id=NEW.question_id
) BEGIN SELECT RAISE(ABORT,'reserved question address'); END;
CREATE TRIGGER fixed_alias BEFORE UPDATE OF alias_id,definition ON question_aliases
BEGIN SELECT RAISE(ABORT,'immutable question address'); END;
CREATE TRIGGER retain_alias BEFORE DELETE ON question_aliases
BEGIN SELECT RAISE(ABORT,'immutable question address'); END;
