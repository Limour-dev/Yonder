-- An address survives its last spelling. A proved equivalence may redirect
-- a class to a different representative, never release or rename the address.
CREATE INDEX by_question ON definition_addresses(canonical) WHERE canonical IS NOT NULL;
CREATE TRIGGER fixed_alias BEFORE UPDATE ON definition_addresses WHEN
    NEW.question_id<>OLD.question_id OR NEW.digest<>OLD.digest OR NEW.canonical IS NULL OR
    NOT EXISTS(SELECT 1 FROM definition_addresses WHERE question_id=NEW.canonical AND canonical IS NULL)
BEGIN SELECT RAISE(ABORT,'immutable question address'); END;
CREATE TRIGGER retain_alias BEFORE DELETE ON definition_addresses
BEGIN SELECT RAISE(ABORT,'immutable question address'); END;
CREATE VIEW question_aliases AS SELECT question_id alias_id,canonical question_id
    FROM definition_addresses WHERE canonical IS NOT NULL;
-- Definition coordinates are UTF-8 byte ranges in the authored module.
CREATE VIEW spellings AS SELECT question_id,root_id,roles,
    CASE WHEN start IS NULL THEN (SELECT definition FROM enclosures e
         WHERE e.message_id=d.root_id AND e.question_id=d.question_id)
    ELSE (SELECT CAST(substr(content,d.start+1,d.end-d.start) AS TEXT)
          FROM originals WHERE event_id=d.root_id)
    END definition FROM definitions d;
CREATE VIEW questions AS SELECT question_id,definition,roles FROM spellings d
    WHERE NOT EXISTS(SELECT 1 FROM question_aliases WHERE alias_id=d.question_id) GROUP BY question_id;
