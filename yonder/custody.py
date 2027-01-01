"""One object, one place. A physical message carries one claim per object.

A change describes facts, not authority. Resolve the actor and the live source
again under the writer lock; never accept a preview as a command.
"""
from typing import NamedTuple

from .store import FORBIDDEN, Problem
from .transaction import Source


class At(NamedTuple):
    holder: int | None = None
    space: int | None = None
    attached: int | None = None
    letter: int | None = None

    @classmethod
    def inside(cls, db, space):
        # U and its interior are one destination. Direct containment is holding.
        if db.execute('SELECT 1 FROM identities WHERE id=?', (space,)).fetchone():
            return cls(holder=space)
        return cls(space=space)


class Move(NamedTuple):
    obj: int
    consume: At
    produce: At
    # A refusal can spend a claim without changing the object's coordinates.
    claim_event: int | None = None

    def apply(self, db, event):
        # Consume the exact old position. A locked object can only be lifted
        # together with the release by its current key holder.
        moved = db.execute('''UPDATE custody SET holder=?,space_id=?,attached_to=?,message_id=?,changed_event=?
            WHERE id=? AND holder IS ? AND space_id IS ? AND attached_to IS ? AND message_id IS ?
              AND (message_id IS NULL OR changed_event=?)
              AND NOT EXISTS (SELECT 1 FROM fixed WHERE object_id=custody.id)''',
            (*self.produce, event, self.obj, *self.consume, self.claim_event))
        if not moved.rowcount:
            raise Problem(*FORBIDDEN)

        if (self.consume.holder != self.produce.holder and db.execute(
                "SELECT 1 FROM passages WHERE bearer=? AND NOT acquire", (self.obj,)).fetchone()):
            db.changed(Source.ACCESS, None)

class Parcel(NamedTuple):
    obj: int
    letter: int
    sender: int
    claimant: int
    event: int

    def refuse(self, actor):
        if actor != self.claimant or actor == self.sender:
            raise Problem(*FORBIDDEN)
        return self._replace(claimant=self.sender)

    def collect(self, actor):
        if actor != self.claimant:
            raise Problem(*FORBIDDEN)
        return Move(self.obj, At(letter=self.letter), At(holder=actor), self.event)


def parcel(db, obj, letter, actor):
    # The writer's copy is readable too. Check the current audience, not a
    # snapshot of who held the destination or visited it when the M arrived.
    row = db.execute('''SELECT d.sender,o.changed_event FROM custody o JOIN deliveries d USING(message_id)
        WHERE o.id=?1 AND o.message_id=?2 AND ((d.sender=?3 AND o.changed_event<>d.message_id) OR
          (o.changed_event=d.message_id AND (d.recipient=?3 AND d.sender<>d.recipient OR
          EXISTS(SELECT 1 FROM readable_space_letters WHERE reader=?3 AND message_id=?2) OR
          EXISTS(SELECT 1 FROM object_letters WHERE reader=?3 AND message_id=?2))))''', (obj, letter, actor)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    return Parcel(obj, letter, row[0], actor, row[1])


def refusal(db, obj, letter, actor):
    claim = parcel(db, obj, letter, actor).refuse(actor)
    at = At(letter=letter)
    return Move(obj, at, at, claim.event), dict(recipient_id=claim.sender, pending_return=True)
