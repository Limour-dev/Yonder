"""One object, one place. An envelope also carries one right to collect.

A change describes facts, not authority. Resolve the actor and the live source
again under the writer lock; never accept a preview as a command.
"""
from typing import NamedTuple

from . import physics
from .codes import ACTION
from .store import FORBIDDEN, Problem


class At(NamedTuple):
    holder: int | None = None
    space: int | None = None
    attached: int | None = None
    letter: int | None = None
    deposit: int | None = None


class Move(NamedTuple):
    obj: int
    consume: At
    produce: At
    # A refusal can spend a claim without changing the object's coordinates.
    claim_event: int | None = None

    def apply(self, db, event, *, unlocking_by=None):
        # Consume the exact old position. A locked object can only be lifted
        # together with the release by its current key holder.
        moved = db.execute('''UPDATE custody SET holder=?,space_id=?,attached_to=?,message_id=?,deposit=?,changed_event=?
            WHERE id=? AND holder IS ? AND space_id IS ? AND attached_to IS ? AND message_id IS ? AND deposit IS ?
              AND (message_id IS NULL OR changed_event=?)
              AND (space_id IS NULL OR CASE WHEN ? IS NULL
                  THEN NOT EXISTS (SELECT 1 FROM fixed WHERE object_id=custody.id)
                  ELSE EXISTS (SELECT 1 FROM fastenings f JOIN custody k ON k.id=f.key_id
                               WHERE f.object_id=custody.id AND k.holder=?) END)''',
            (*self.produce, event, self.obj, *self.consume, self.claim_event, unlocking_by, unlocking_by))
        if not moved.rowcount:
            raise Problem(*FORBIDDEN)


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


def parcel(db, obj, letter):
    row = db.execute('''SELECT d.sender,d.recipient,e.id,e.action FROM custody o JOIN deliveries d USING(message_id)
        JOIN streams r ON r.id=d.stream JOIN events e ON e.id=o.changed_event
        WHERE o.id=? AND o.message_id=? AND r.kind=1 AND d.recipient IN (r.dm_low_id,r.dm_high_id)''',
        (obj, letter)).fetchone()
    if not row:
        raise Problem(*FORBIDDEN)
    sender, recipient, event, action = row
    return Parcel(obj, letter, sender, sender if action == ACTION['refuse-object'] else recipient, event)


def refusal(db, obj, letter, actor):
    """Declining changes the claim unconditionally. Return only if collection fits."""
    claim = parcel(db, obj, letter).refuse(actor)
    move = claim.collect(claim.sender)
    receipt = dict(recipient_id=claim.sender)
    if physics.contains(db, obj, claim.sender):
        move = move._replace(produce=move.consume)
        receipt['pending_return'] = True
    return move, receipt
