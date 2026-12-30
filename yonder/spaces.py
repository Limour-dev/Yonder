"""Shared places. The guild has its own address, not a second roster or a shadow ID."""

from dataclasses import dataclass

from . import originals, rooms
from .codes import OFFER
from .common import deadline_after
from .store import Problem
from .transaction import Source

MISSING = ('not_found', 'refresh spaces or space-offers from the first page', 404)
CHANGED = ('space_changed', 'refresh the roster and pending offers', 409)
MISSING_MESSAGE = ('not_found', 'choose a visible message in this space', 404)
NEWEST = ' ORDER BY version DESC,seq DESC'
LETTER = 'message_id,sender,sent_at*1000 sent_at,body_bytes'
DISCUSSION = f'SELECT {LETTER} FROM discussion WHERE membership_id=?'
BACKUP_SECONDS = 86400


@dataclass(frozen=True, slots=True)
class Membership:
    """One stay in a space. Roster changes advance version without changing membership_id."""
    membership_id: int
    space_id: int
    room_id: int | None
    title: str
    maintainer_id: int
    version: int
    joined_version: int

    def discussion(self, db, data, page):
        sql = DISCUSSION
        params = (self.membership_id,)
        if before := data['before']:
            sql += ' AND (version,seq)<(?,?)'
            params += locate(db, self, before)
        result = page(db, sql + NEWEST + ' LIMIT ?', params, cursor='message_id')
        originals.fill(db, result['items'], preview=data.get('preview'), space=True)
        return {'space_id': self.space_id} | result

    def latest(self, db):
        sql = 'SELECT message_id FROM discussion WHERE membership_id=?' + NEWEST + ' LIMIT 1'
        row = db.execute(sql, (self.membership_id,)).fetchone()
        return row[0] if row else 'start'

    def following(self, db, position, *, incoming_for=None):
        sql = 'SELECT message_id FROM discussion WHERE membership_id=?'
        params = (self.membership_id,)
        if position is not None:
            sql += ' AND (version,seq)>(?,?)'
            params += position
        if incoming_for is None:
            sql += ' ORDER BY version,seq'
        else:
            sql += ' AND sender<>?' + NEWEST
            params += (incoming_for,)
        row = db.execute(sql + ' LIMIT 1', params).fetchone()
        return row[0] if row else None


def current(db, actor, ref):
    row = db.execute('''SELECT m.membership_id,s.space_id,s.room_id,s.title,s.maintainer_id,s.version,m.joined_version
                        FROM spaces s JOIN space_members m USING(space_id)
                        WHERE s.space_id=? AND m.member_id=?''', (ref, actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return Membership(**row)


PLACES = {'guild_id': 'G', 'room_id': 'R', 'space_id': 'S'}


@dataclass(frozen=True, slots=True)
class GuildMember:
    member_id: int
    guild_id: int


@dataclass(frozen=True, slots=True)
class Correspondent:
    member_id: int
    room_id: int
    kind: str


@dataclass(frozen=True, slots=True)
class Stay:
    member_id: int
    space_id: int
    membership_id: int


type Participation = GuildMember | Correspondent | Stay


def enter(call, kind, ref) -> Participation:
    """Identify this person's uninterrupted participation in the current snapshot.

    Guild admission and fixed correspondence do not lapse. Only a stay can
    start afresh. A change of duties or of neighbours does not end it.
    This identity can be compared across snapshots, never used as a grant.
    """
    db, actor = call.db, call.actor
    if kind == 'R':
        room = rooms.membership(db, actor, ref)
        return Correspondent(actor, ref, room['kind'])
    if kind == 'S':
        return Stay(actor, ref, current(db, actor, ref).membership_id)
    if kind == 'G' and ref == call.guild['guild_id']:
        if not db.execute('SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
            raise Problem('forbidden', 'members only', 403)
        return GuildMember(actor, ref)
    raise Problem(*MISSING)


def board(call, ref):
    """The common board is addressed by the guild itself, stored as NULL."""
    if ref is None:
        enter(call, 'G', call.guild['guild_id'])
    else:
        enter(call, 'S', ref)
    return ref


def roster(db, ref):
    return [row[0] for row in db.execute('SELECT member_id FROM space_members WHERE space_id=? ORDER BY member_id',
                                         (ref,))]


# Filter before counting, paginating or validating a cursor. Accepted backup grants are not inbox items.
INCOMING = 'member_id=? AND accepted_at IS NULL AND (expires_at IS NULL OR expires_at>?)'


def backup_for(db, ref, actor, now):
    row = db.execute('''SELECT b.offer_id,b.member_id,b.invitee_id,b.expires_at,b.accepted_at,i.offer_id AS sent_offer_id
                        FROM space_offers b JOIN spaces s USING(space_id)
                        LEFT JOIN space_offers i ON i.backup_id=b.offer_id
                        WHERE b.space_id=? AND b.kind=2 AND b.expires_at>?
                          AND ? IN (b.member_id,s.maintainer_id)''', (ref, now, actor)).fetchone()
    return dict(row) if row else None


def use_backup(db, actor, data, event, now):
    grant = data['offer_id']
    row = db.execute('''SELECT space_id,invitee_id,expires_at FROM space_offers
                        WHERE offer_id=? AND member_id=? AND kind=2 AND accepted_at IS NOT NULL
                          AND expires_at>?''', (grant, actor, now)).fetchone()
    if not row:
        raise Problem(*MISSING)
    ref, peer, expires = row
    if (current(db, actor, ref).version != data['version'] or
            db.execute('SELECT 1 FROM space_offers WHERE backup_id=?', (grant,)).fetchone()):
        raise Problem(*CHANGED)
    # Target and seat were reserved at nomination. No caller-supplied recipient or extension.
    db.execute('''INSERT INTO space_offers(offer_id,space_id,member_id,kind,offered_at,expires_at,backup_id)
                  VALUES (?,?,?,0,?,?,?)''', (event, ref, peer, now, expires, grant))
    return ref, dict(space_id=ref, offer_id=event, kind='invite', member_id=peer, expires_at=expires, backup_id=grant)


def change_maintainer(db, ref, successor):
    # No successor means the last member left. Never inherit a previous maintainer's invitations.
    db.execute('DELETE FROM space_offers WHERE space_id=?', (ref,))
    db.execute('UPDATE spaces SET maintainer_id=? WHERE space_id=?', (successor, ref))


def decide(db, actor, data, event, now):
    offer, response = data['offer_id'], data['response']
    if response not in ('accept', 'decline', 'withdraw', 'return'):
        raise Problem('invalid_fields', 'choose accept, decline, withdraw or return')
    row = db.execute('''SELECT o.*,s.maintainer_id,s.version FROM space_offers o JOIN spaces s USING(space_id)
                        WHERE offer_id=? AND ? IN (o.member_id,s.maintainer_id)
                          AND (expires_at IS NULL OR expires_at>?)''', (offer, actor, now)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if actor != row['maintainer_id' if response == 'withdraw' else 'member_id']:
        raise Problem('forbidden', 'check your role in this offer', 403)
    ref, kind = row['space_id'], OFFER[row['kind']]
    result = dict(space_id=ref, offer_id=offer, kind=kind, response=response)
    if response != 'withdraw' and (response == 'return') != (row['accepted_at'] is not None):
        raise Problem(*CHANGED)
    if kind == 'backup' and response == 'accept':
        current(db, actor, ref)
        db.execute('UPDATE space_offers SET accepted_at=? WHERE offer_id=?', (now, offer))
        return ref, result | dict(expires_at=row['expires_at'], invitee_id=row['invitee_id'])
    # Any terminal decision on a delegated invitation consumes the grant, even a refusal.
    db.execute('DELETE FROM space_offers WHERE offer_id=?', (row['backup_id'] or offer,))
    if response == 'accept':
        if kind == 'invite':
            db.execute('INSERT INTO space_members VALUES (?,?,?,?,?)',
                       (ref, actor, event, now, row['version'] + 1))
            db.changed(Source.SPACE, ref)
        else:
            # Leaving cancels the nomination in the same transaction as removing membership.
            current(db, actor, ref)
            change_maintainer(db, ref, actor)
        db.execute('UPDATE spaces SET version=version+1 WHERE space_id=?', (ref,))
    return ref, result


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'create-space':
        db.execute('INSERT INTO spaces(space_id,title,maintainer_id,version) VALUES (?,?,?,1)',
                   (event, data.get('title', ''), actor))
        db.execute('INSERT INTO space_members VALUES (?,?,?,?,1)', (event, actor, event, now))
        return event, dict(space_id=event, version=1)
    if action == 'decide-space':
        return decide(db, actor, data, event, now)
    if action == 'use-backup':
        return use_backup(db, actor, data, event, now)

    ref = data['space_id']
    space = current(db, actor, ref)
    if data['version'] != space.version:
        raise Problem(*CHANGED)
    if action == 'send-space':
        from . import references
        references.check(call, data['body'], space=space)
        size = originals.save(db, event, data['body'])
        db.execute('''INSERT INTO space_messages(message_id,space_id,version,sender,sent_at,body_bytes)
                      VALUES (?,?,?,?,?,?)''', (event, ref, space.version, actor, now // 1000, size))
        db.changed(Source.SPACE, ref)
        return ref, dict(space_id=ref, message_id=event, version=space.version)
    managing = actor == space.maintainer_id
    members = roster(db, ref)
    if action == 'leave-space':
        if managing:
            if len(members) > 1:
                raise Problem('successor_required', 'transfer maintenance before leaving', 409)
            change_maintainer(db, ref, None)
        # Only an original voter leaving before the deadline invalidates a decision.
        db.execute('''INSERT INTO poll_cancellations(poll_id,leave_event_id,cancelled_at)
                      SELECT p.poll_id,?,? FROM polls p JOIN poll_voters v USING(poll_id)
                      LEFT JOIN poll_cancellations c USING(poll_id)
                      WHERE p.space_id=? AND p.closes_at>? AND v.member_id=? AND c.poll_id IS NULL''',
                   (event, now, ref, now, actor))
        db.execute('DELETE FROM space_offers WHERE space_id=? AND member_id=?', (ref, actor))
        db.execute('DELETE FROM space_members WHERE space_id=? AND member_id=?', (ref, actor))
        db.changed(Source.SPACE, ref)
        db.execute('UPDATE spaces SET version=version+1 WHERE space_id=?', (ref,))
        return ref, dict(space_id=ref, closed=managing)

    if not managing:
        raise Problem('forbidden', 'only the current maintainer can make offers', 403)
    peer, kind = data['member_id'], data['kind']
    if kind not in ('invite', 'maintain', 'backup'):
        raise Problem('invalid_fields', 'choose invite, maintain or backup')
    if actor == peer or (peer in members) != (kind in ('maintain', 'backup')):
        raise Problem('invalid_members', 'invite a nonmember or nominate another current member')
    target = data.get('invitee_id', peer)
    if kind != 'maintain' and (target in members or not db.execute('SELECT 1 FROM members WHERE id=?', (target,)).fetchone()):
        raise Problem('invalid_members', 'choose a nonmember to invite')
    expires = None
    if kind == 'backup':
        if data['duration_seconds'] > BACKUP_SECONDS:
            raise Problem('invalid_integer', f'backup duration cannot exceed {BACKUP_SECONDS} seconds')
        expires = deadline_after(now, data['duration_seconds'])
    db.execute('DELETE FROM space_offers WHERE space_id=? AND expires_at<=?', (ref, now))
    # Count each reservation once, including before the backup accepts or sends.
    offers = db.execute('''SELECT kind,coalesce(invitee_id,member_id) AS target FROM space_offers
                           WHERE space_id=? AND backup_id IS NULL''', (ref,)).fetchall()
    if any(o['target'] == target or (kind != 'invite' and OFFER[o['kind']] == kind) for o in offers):
        raise Problem(*CHANGED)
    db.execute('''INSERT INTO space_offers(offer_id,space_id,member_id,kind,offered_at,invitee_id,expires_at)
                  VALUES (?,?,?,?,?,?,?)''', (event, ref, peer, OFFER.index(kind), now, data.get('invitee_id'), expires))
    result = dict(space_id=ref, offer_id=event, kind=kind, member_id=peer)
    if expires:
        result.update(invitee_id=target, expires_at=expires)
    return ref, result


def first_pending(db, actor, now):
    sql = f'''SELECT offer_id,space_id,kind,expires_at FROM space_offers WHERE {INCOMING}
              ORDER BY expires_at IS NULL,expires_at,offer_id LIMIT 1'''
    item = dict(db.execute(sql, (actor, now)).fetchone())
    item['kind'] = OFFER[item['kind']]
    return item


def pending_count(db, actor, now):
    return db.execute(f'SELECT count(*) FROM space_offers WHERE {INCOMING}', (actor, now)).fetchone()[0]


def locate(db, membership, message_id, *, missing=MISSING_MESSAGE):
    row = db.execute('SELECT version,seq FROM discussion WHERE membership_id=? AND message_id=?',
                     (membership.membership_id, message_id)).fetchone()
    if not row:
        raise Problem(*missing)
    return tuple(row)


def message_row(db, actor, message_id):
    return db.execute(f'SELECT space_id,{LETTER} FROM discussion WHERE message_id=? AND reader=?',
                      (message_id, actor)).fetchone()


def message_context(db, actor, mid, direction):
    row = db.execute(f'''SELECT space_id,membership_id,version,seq,{LETTER}
                         FROM discussion WHERE message_id=? AND reader=?''', (mid, actor)).fetchone()
    if not row:
        return None
    anchor = dict(row)
    space_id = anchor.pop('space_id')
    position = anchor.pop('membership_id'), anchor.pop('version'), anchor.pop('seq')

    def adjacent(earlier, limit):
        seek = ' AND (version,seq)<(?,?)' + NEWEST if earlier else ' AND (version,seq)>(?,?) ORDER BY version,seq'
        return [dict(r) for r in db.execute(DISCUSSION + seek + ' LIMIT ?', (*position, limit))]

    return dict(space_id=space_id) | originals.message_window(db, anchor, direction, adjacent)


def message(db, actor, data):
    row = message_row(db, actor, data['message_id'])
    if not row or row['space_id'] != data.get('space_id', row['space_id']):
        return None
    return originals.message_detail(db, dict(row), data, space='space_id' in data)


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if action == 'space-message':
        if item := message(db, actor, data):
            return item
        raise Problem(*MISSING_MESSAGE)
    if action == 'space-messages':
        return current(db, actor, data['space_id']).discussion(db, data, page)
    if action == 'space':
        ref = data['space_id']
        space = current(db, actor, ref)
        result = dict(space_id=ref, room_id=space.room_id, title=space.title, maintainer_id=space.maintainer_id,
                      version=space.version, joined_version=space.joined_version, member_ids=roster(db, ref))
        if not db.execute('SELECT 1 FROM participants WHERE room_id=? AND member_id=?',
                          (space.room_id, actor)).fetchone():
            del result['room_id']
        if actor == space.maintainer_id:
            result['outgoing'] = [dict(row, kind=OFFER[row['kind']]) for row in db.execute('''SELECT offer_id,member_id,kind,offered_at
                FROM space_offers WHERE space_id=? AND kind!=2 AND backup_id IS NULL
                ORDER BY offered_at DESC,offer_id DESC''', (ref,))]
        if backup := backup_for(db, ref, actor, now):
            result['backup'] = backup
        return result

    if action == 'space-offers':
        table, cursor, stamp = 'space_offers', 'offer_id', 'offered_at'
        extra, where, params = ',kind,invitee_id,expires_at', INCOMING, (actor, now)
        if 'offer_id' in data:
            where += ' AND offer_id=?'
            params += (data['offer_id'],)
    else:
        table, cursor, stamp = 'space_members', 'membership_id', 'joined_at'
        extra, where, params = '', 'member_id=?', (actor,)
    sql = f'''SELECT space_id,title,maintainer_id,{cursor},{stamp}{extra}
              FROM {table} JOIN spaces USING(space_id) WHERE {where}'''
    if before := data['before']:
        anchor = db.execute(f'SELECT {stamp} FROM {table} WHERE {where} AND {cursor}=?',
                            params + (before,)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += f' AND ({stamp},{cursor})<(?,?)'
        params += (anchor[0], before)
    sql += f' ORDER BY {stamp} DESC,{cursor} DESC LIMIT ?'
    result = page(db, sql, params, cursor=cursor)
    if action == 'space-offers':
        for item in result['items']:
            item['kind'] = OFFER[item['kind']]
            for field in ('invitee_id', 'expires_at'):
                if item[field] is None:
                    del item[field]
    return result
