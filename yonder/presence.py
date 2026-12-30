"""Project live locations through the same snapshot as the viewer's credential."""
from dataclasses import dataclass, replace

from . import correspondence, manuscripts, mentions, names, notices, promises, references, rooms, spaces
from .codes import ACTION
from .store import Problem


@dataclass(frozen=True, slots=True)
class Location:
    """A visit has one address and one expiry, never two independent visits."""
    field: str
    ref: int
    around: str | None = None

    @classmethod
    def of(cls, place):
        # Snapshots precede wire ID decoding; authorized rows already use integers.
        field, = place.keys() - {'around'}
        ref = place[field]
        return cls(field, int(ref, 16) if isinstance(ref, str) else ref, place.get('around'))

    def fields(self):
        result = {self.field: self.ref}
        if self.around is not None:
            result['around'] = self.around
        return result

    def require(self, call):
        if self.field not in spaces.PLACES:
            return require_original(call, self.field, self.ref)
        stay = spaces.enter(call, spaces.PLACES[self.field], self.ref)
        if self.around is not None:
            self.require_focus(call)
        return stay

    def require_focus(self, call):
        address = mentions.parse(self.around, source=True).address
        kind, node, guild, ref = address
        if kind == 'Z':  # The mark is the entire address; there is no issuing guild.
            return
        if (node, guild) != (call.guild['node_id'], call.guild['guild_id']):
            raise Problem(*references.INVALID)
        # Both readers must be entitled to this original. A draft, issue or
        # promise can have a narrower audience than the surrounding place.
        if kind in ORIGINALS:
            return require_original(call, ORIGINALS[kind], ref)
        spaces.enter(call, 'G', guild)
        if kind in ('M', 'L'):
            # Check the reader's own history, not the audience of today's conversation.
            mentions.native(call, address)
        elif kind in references.PUBLIC:
            references.check(call, self.around)
        else:
            raise Problem(*references.INVALID)

    def visible(self, call, owner):
        try:
            self.require(call)
            if owner != call.actor:
                self.require(replace(call, actor=owner))
            return True
        except Problem:
            return False


ORIGINALS = {'F': 'draft_id', 'I': 'issue_id', 'V': 'promise_id', 'D': 'article_id'}


def require_original(call, field, ref):
    db, actor = call.db, call.actor
    spaces.enter(call, 'G', call.guild['guild_id'])
    if field == 'draft_id':
        manuscripts.require(db, actor, ref)
    elif field == 'issue_id':
        notices.visible(call, ref)
    elif field == 'promise_id':
        promises.visible(call, ref)
    elif field == 'article_id' and db.execute('SELECT 1 FROM events WHERE id=? AND action=?',
                                             (ref, ACTION['publish-article'])).fetchone():
        return
    else:
        raise Problem('not_found', 'choose a visible place', 404)


def find(call, snapshot):
    db, actor = call.db, call.actor
    for turn, (owner, places) in snapshot.items():
        if not rooms.reachable(db, actor, owner) or correspondence.blocked(db, actor, owner):
            continue
        locations = [p.fields() for p in places if p.visible(call, owner)]
        if locations or 'presence_id' in call.data:
            yield dict(presence_id=turn, member_id=owner, name=names.display(db, owner, call.now), places=locations)


def accepts(call, speech):
    sender = speech['sender']
    if correspondence.blocked(call.db, call.actor, sender):
        return False
    if 'place' in speech:
        return Location.of(speech['place']).visible(call, sender)
    if room := speech.get('room_id'):
        return (rooms.membership(call.db, call.actor, room)['kind'] == 'dm' and
                rooms.dm_peer(call.db, room, call.actor) == sender)
    return rooms.reachable(call.db, call.actor, sender)
