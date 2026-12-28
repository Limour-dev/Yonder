"""Project live locations through the same snapshot as the viewer's credential."""
from dataclasses import replace

from . import correspondence, manuscripts, names, notices, promises, rooms, spaces
from .codes import ACTION
from .store import Problem


def require(call, place):
    db, actor = call.db, call.actor
    field, ref = place
    if field == 'room_id':
        rooms.membership(db, actor, ref)
        return
    if not db.execute('SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
        raise Problem('forbidden', 'members only', 403)
    if field == 'space_id':
        return spaces.current(db, actor, ref)
    elif field == 'draft_id':
        manuscripts.require(db, actor, ref)
    elif field == 'issue_id':
        notices.visible(call, ref)
    elif field == 'promise_id':
        promises.visible(call, ref)
    elif field == 'guild_id' and call.guild['guild_id'] == ref:
        return
    elif field == 'article_id' and db.execute('SELECT 1 FROM events WHERE id=? AND action=?',
                                             (ref, ACTION['publish-article'])).fetchone():
        return
    else:
        raise Problem('not_found', 'choose a visible place', 404)


def visible(call, owner, place):
    try:
        require(call, place)
        if owner != call.actor:
            require(replace(call, actor=owner), place)
        return True
    except Problem:
        return False


def find(call, snapshot):
    db, actor = call.db, call.actor
    target = call.data.get('place')
    if target:
        require(call, next(iter(target.items())))
    for turn, (owner, places) in snapshot.items():
        if not rooms.reachable(db, actor, owner) or correspondence.blocked(db, actor, owner):
            continue
        locations = [{key: ref} for key, ref in places if visible(call, owner, (key, ref))]
        if locations or 'presence_id' in call.data:
            yield dict(presence_id=turn, member_id=owner, name=names.display(db, owner, call.now), places=locations)


def accepts(call, speech):
    sender = speech['sender']
    if correspondence.blocked(call.db, call.actor, sender):
        return False
    if 'place' in speech:
        return visible(call, sender, next(iter(speech['place'].items())))
    if room := speech.get('room_id'):
        return (rooms.membership(call.db, call.actor, room)['kind'] == 'dm' and
                rooms.dm_peer(call.db, room, call.actor) == sender)
    return rooms.reachable(call.db, call.actor, sender)
