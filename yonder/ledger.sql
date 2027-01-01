-- Boundaries have no address. All other endpoints are world entities.
CREATE TABLE transfers (
    seq INTEGER PRIMARY KEY,
    event_id INTEGER NOT NULL REFERENCES events(id) DEFERRABLE INITIALLY DEFERRED,
    actor_u INTEGER REFERENCES identities(id),
    kind INTEGER NOT NULL CHECK(kind IN (7,17,18,19,20,21,22,23,24,25,26,27)),
    reference INTEGER NOT NULL,
    source_kind TEXT NOT NULL,
    source INTEGER REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    destination_kind TEXT NOT NULL,
    destination INTEGER REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    amount_g INTEGER NOT NULL CHECK(amount_g BETWEEN 1 AND 3000000000000000),
    CHECK (actor_u IS NOT NULL OR kind=19),
    CHECK ((source IS NULL) = (source_kind='TIME')),
    CHECK ((destination IS NULL) = (destination_kind='USED')),
    CHECK (source IS NOT destination),
    CHECK (source_kind<>'U' OR source IS actor_u),
    CHECK ((kind=7 AND source_kind='TIME' AND destination_kind='U' AND destination IS actor_u) OR
           (kind=26 AND source_kind IN ('U','O') AND destination_kind='O') OR
           (kind IN (20,27) AND source_kind='U' AND destination_kind='USED' AND amount_g=1) OR
           (kind IN (22,23,24) AND source_kind='U' AND destination_kind='USED') OR
           (kind IN (21,25) AND source_kind IN ('U','O') AND destination_kind='USED') OR
           (kind=17 AND source_kind IN ('U','O') AND destination_kind='V' AND destination IS reference) OR
           (kind IN (18,19) AND source_kind='V' AND source IS reference AND
              (destination_kind='U' OR (kind=19 AND destination_kind='O')))),
    UNIQUE(kind,reference)
) STRICT;
CREATE UNIQUE INDEX one_settlement ON transfers(source) WHERE source_kind='V';
CREATE INDEX by_source ON transfers(source,seq);
CREATE INDEX by_destination ON transfers(destination,seq);
CREATE INDEX transfers_by_event ON transfers(event_id);
CREATE INDEX spending ON transfers(actor_u,seq);
CREATE INDEX income_claims ON transfers(destination,seq) WHERE kind=7;

-- Last unclaimed fraction, in G·ms. Reconciled independently at startup.
CREATE TABLE accrual (
    subject INTEGER PRIMARY KEY REFERENCES identities(id),
    at INTEGER NOT NULL,
    units TEXT NOT NULL CHECK(units NOT LIKE '-%')
) STRICT;

-- Decimal text avoids an artificial lifetime wealth ceiling. No row means zero.
CREATE TABLE balances (
    id INTEGER PRIMARY KEY REFERENCES entities(id) DEFERRABLE INITIALLY DEFERRED,
    available TEXT NOT NULL CHECK(available NOT LIKE '-%')
) STRICT;
CREATE TRIGGER posting BEFORE INSERT ON transfers BEGIN
    SELECT RAISE(ABORT,'closed event') WHERE EXISTS (SELECT 1 FROM events WHERE id=NEW.event_id);
    SELECT RAISE(ABORT,'unauthorized source') WHERE NEW.source_kind='O' AND NOT EXISTS
        (SELECT 1 FROM payers WHERE resource=NEW.source AND member_id=NEW.actor_u);
    SELECT RAISE(ABORT,'unauthorized destination') WHERE NEW.kind=26 AND NOT EXISTS
        (SELECT 1 FROM custody WHERE id=NEW.destination AND holder=NEW.actor_u);
    SELECT RAISE(ABORT,'settlement mismatch') WHERE NEW.source_kind='V' AND NOT EXISTS
        (SELECT 1 FROM commitments c WHERE c.promise_id=NEW.source AND c.amount_g=NEW.amount_g AND
         ((NEW.kind=18 AND c.recipient=NEW.destination) OR (NEW.kind=19 AND c.origin=NEW.destination AND
          (NEW.actor_u IS NULL OR (NEW.actor_u=c.recipient AND NOT EXISTS
              (SELECT 1 FROM submissions WHERE promise_id=c.work_id))))));
END;
CREATE TRIGGER project AFTER INSERT ON transfers BEGIN
    INSERT INTO balances SELECT NEW.source, '0' WHERE NEW.source IS NOT NULL ON CONFLICT DO NOTHING;
    UPDATE balances SET available=add_g(available,-NEW.amount_g) WHERE id=NEW.source;
    INSERT INTO balances SELECT NEW.destination, '0' WHERE NEW.destination IS NOT NULL ON CONFLICT DO NOTHING;
    UPDATE balances SET available=add_g(available,NEW.amount_g) WHERE id=NEW.destination;
END;
CREATE TRIGGER authorize_postings AFTER INSERT ON events BEGIN
    SELECT RAISE(ABORT,'posting authority') FROM transfers WHERE event_id=NEW.id AND
        (actor_u IS NOT NEW.actor OR NOT CASE kind
         WHEN 7 THEN NEW.action=41 WHEN 17 THEN NEW.action=114 WHEN 18 THEN NEW.action=115
         WHEN 19 THEN NEW.action=100 WHEN 20 THEN NEW.action IN (42,124,133) WHEN 27 THEN NEW.action IN (42,130)
         WHEN 21 THEN NEW.action=19 WHEN 22 THEN NEW.action=141 WHEN 23 THEN NEW.action=142
         WHEN 24 THEN NEW.action=143 WHEN 25 THEN NEW.action IN (72,114,144) WHEN 26 THEN NEW.action=151 END);
END;
CREATE TRIGGER paid_birth BEFORE INSERT ON custody BEGIN
    SELECT RAISE(ABORT,'unpaid birth') WHERE NOT EXISTS
        (SELECT 1 FROM transfers WHERE kind=20 AND reference=NEW.id);
END;
