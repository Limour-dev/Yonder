"""Project live locations through the same snapshot as the viewer's credential."""
from dataclasses import dataclass, replace

from . import correspondence, manuscripts, mentions, names, promises, references, rooms, spaces
from .codes import ACTION
from .store import Problem


@dataclass(frozen=True, slots=True)
class Location:
    """A visit has one address and one expiry, never two independent visits."""
    field: str
    ref: int | str
    around: str | None = None

    @classmethod
    def of(cls, place):
        # Snapshots precede wire ID decoding; authorized rows already use integers.
        field, = place.keys() - {'around'}
        ref = place[field]
        if field == 'mark':
            return cls(field, ref)
        return cls(field, int(ref, 16) if isinstance(ref, str) else ref, place.get('around'))

    def fields(self):
        result = {self.field: self.ref}
        if self.around is not None:
            result['around'] = self.around
        return result

    def require(self, call):
        if self.field == 'mark':
            mark = mentions.parse(self.ref, source=True)
            if mark.kind != 'Z' or mark.locator:
                raise Problem(*references.INVALID)
            participant = spaces.enter(call, 'G', call.guild['guild_id'])
        elif self.field not in spaces.PLACES:
            participant = require_original(call, self.field, self.ref)
        else:
            participant = spaces.enter(call, spaces.PLACES[self.field], self.ref)
            if self.around is not None:
                self.require_focus(call)
        return Visit(self, participant)

    def require_focus(self, call):
        address = mentions.parse(self.around, source=True).address
        kind, node, guild, ref = address
        if kind in 'Zz':  # A shared mark does not grant access to an original.
            return
        if (node, guild) != (call.guild['node_id'], call.guild['guild_id']):
            raise Problem(*references.INVALID)
        # Both readers must be entitled to this original. A draft or
        # promise can have a narrower audience than the surrounding place.
        if kind in ORIGINALS:
            return require_original(call, ORIGINALS[kind], ref)
        spaces.enter(call, 'G', guild)
        if kind == 'M':
            # Check the reader's own history, not the audience of today's conversation.
            mentions.native(call, address)
        elif kind in references.PUBLIC:
            references.check(call, self.around)
        else:
            raise Problem(*references.INVALID)


@dataclass(frozen=True, slots=True)
class Visit:
    location: Location
    participant: spaces.Participation

    @classmethod
    def dm(cls, actor, room):
        # A direct call or a wait has already checked this fixed correspondence.
        return cls(Location('room_id', room), spaces.Correspondent(actor, room, 'dm'))

    def current(self, call):
        return self == self.location.require(call)

    def visible(self, call, owner):
        try:
            if owner != call.actor:
                self.location.require(call)
            return self.current(replace(call, actor=owner))
        except Problem:
            return False


ORIGINALS = {'F': 'draft_id', 'V': 'promise_id', 'D': 'article_id'}


def require_original(call, field, ref):
    db, actor = call.db, call.actor
    member = spaces.enter(call, 'G', call.guild['guild_id'])
    if field == 'message_id':
        from .rights import visible
        origin = call.guild['node_id'], call.guild['guild_id']
        if not visible(db, actor, references.Reference(('M', *origin, ref), None), origin):
            raise Problem('not_found', 'choose a readable message', 404)
        return member
    if field == 'event_id':
        from . import witness
        witness.query(replace(call, data={'event_id': ref}))
        return member
    if field == 'object_id':
        if not db.execute('SELECT 1 FROM custody WHERE id=?', (ref,)).fetchone():
            raise Problem('not_found', 'choose an object', 404)
        return member
    if field == 'draft_id':
        manuscripts.require(db, actor, ref)
    elif field == 'promise_id':
        spaces.board(call, promises.visible(call, ref)['space_id'])
    elif field != 'article_id' or not db.execute('SELECT 1 FROM events WHERE id=? AND action=?',
                                                (ref, ACTION['publish-article'])).fetchone():
        raise Problem('not_found', 'choose a visible place', 404)
    return member


def find(call, snapshot):
    db, actor = call.db, call.actor
    for turn, (owner, places) in snapshot.items():
        if not rooms.reachable(db, actor, owner) or correspondence.blocked(db, actor, owner):
            continue
        locations = [visit for visit in places if visit.visible(call, owner)]
        if locations or 'presence_id' in call.data:
            yield dict(presence_id=turn, member_id=owner, name=names.display(db, owner), places=locations)


@dataclass(frozen=True, slots=True)
class Encounter:
    speaker: Visit
    listener: Visit

    def permitted(self, call):
        if self.speaker.location != self.listener.location:
            return False
        sender = self.speaker.participant.member_id
        try:
            return (not correspondence.blocked(call.db, call.actor, sender) and self.listener.current(call)
                    and self.speaker.current(replace(call, actor=sender)))
        except Problem:
            return False


def accepts(call, speech):
    if isinstance(speech, Encounter):
        return speech.permitted(call)
    sender = speech['sender']
    if correspondence.blocked(call.db, call.actor, sender):
        return False
    if room := speech.get('room_id'):
        return (rooms.membership(call.db, call.actor, room)['kind'] == 'dm' and
                rooms.dm_peer(call.db, room, call.actor) == sender)
    return rooms.reachable(call.db, call.actor, sender)
