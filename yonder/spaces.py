"""Space discussions belong to a roster. Manuscripts belong to all generations of members."""

from . import originals
from .codes import OFFER
from .common import deadline_after
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    'create-space': {'title': None},
    'offer-space': {'space_id': 16, 'version': int, 'member_id': 16, 'kind': 8},
    'decide-space': {'offer_id': 16, 'response': 8},
    'use-backup': {'offer_id': 16, 'version': int},
    'leave-space': {'space_id': 16, 'version': int},
    'space': {'space_id': 16}, 'spaces': {'before': int}, 'space-offers': {'before': int},
    'send-space': {'space_id': 16, 'version': int, 'body': originals.validate},
    'space-messages': {'space_id': 16, 'before': int},
    'space-message': {'space_id': 16, 'message_id': 16},
    'write-draft': {'space_id': 16, 'body': originals.validate, 'share_with_future': bool},
    'drafts': {'space_id': 16, 'before': int}, 'draft': {'draft_id': 16},
}
MISSING = ('not_found', 'refresh spaces or space-offers from the first page', 404)
CHANGED = ('space_changed', 'refresh the roster and pending offers', 409)
DRAFT_MISSING = ('not_found', 'choose a draft in this space', 404)


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'offer-space' and data.get('kind') == 'backup':
        fields.update(invitee_id=16, duration_seconds=int)
    elif action in ('space-message', 'draft') and 'body_offset' in data:
        fields['body_offset'] = int
    elif action == 'send-space' and 'reply_to_id' in data:
        fields['reply_to_id'] = 16
    elif action in ('write-draft', 'drafts') and 'parent_draft_id' in data:
        fields['parent_draft_id'] = 16
    cursor_field(action, data, fields)
    check_fields(data, fields)


def current(db, actor, ref):
    row = db.execute('''SELECT s.space_id,s.room_id,s.title,s.maintainer_id,s.version,m.joined_version
                        FROM spaces s JOIN space_members m USING(space_id)
                        WHERE s.space_id=? AND m.member_id=?''', (ref, actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return row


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
    if (current(db, actor, ref)['version'] != data['version'] or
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


def cancel_windows(db, ref, event, now):
    # Only a change in who participates (not a maintenance handover) ends a live trial.
    db.execute('''INSERT INTO window_stops(window_id,stop_id,reason,stopped_at)
                  SELECT w.window_id,?,1,? FROM space_windows w
                  LEFT JOIN window_starts USING(window_id) LEFT JOIN window_stops USING(window_id)
                  WHERE w.space_id=? AND stop_id IS NULL AND coalesce(closes_at,consent_until)>?''',
               (event, now, ref, now))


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
            cancel_windows(db, ref, event, now)
            db.execute('INSERT INTO space_members VALUES (?,?,?,?,?)',
                       (ref, actor, event, now, row['version'] + 1))
        else:
            # Leaving cancels the nomination in the same transaction as removing membership.
            current(db, actor, ref)
            change_maintainer(db, ref, actor)
        db.execute('UPDATE spaces SET version=version+1 WHERE space_id=?', (ref,))
    return ref, result


def mutate(db, actor, action, data, event, now):
    if action == 'create-space':
        db.execute('INSERT INTO spaces(space_id,title,maintainer_id,version) VALUES (?,?,?,1)',
                   (event, data['title'], actor))
        db.execute('INSERT INTO space_members VALUES (?,?,?,?,1)', (event, actor, event, now))
        return event, dict(space_id=event, version=1)
    if action == 'decide-space':
        return decide(db, actor, data, event, now)
    if action == 'use-backup':
        return use_backup(db, actor, data, event, now)

    ref = data['space_id']
    space = current(db, actor, ref)
    if action == 'write-draft':
        # A parent is a source, not a lock. Siblings can arrive in either order.
        parent = data.get('parent_draft_id')
        if parent:
            require_draft(db, ref, parent)
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO drafts(draft_id,space_id,parent_draft_id,body_bytes) VALUES (?,?,?,?)',
                   (event, ref, parent, size))
        return ref, dict(space_id=ref, draft_id=event, parent_draft_id=parent)
    if data['version'] != space['version']:
        raise Problem(*CHANGED)
    if action == 'send-space':
        reply = data.get('reply_to_id')
        if reply:
            locate(db, space, reply)
        size = originals.save(db, event, data['body'])
        db.execute('''INSERT INTO space_messages(message_id,space_id,version,sender,sent_at,body_bytes,reply_to_id)
                      VALUES (?,?,?,?,?,?,?)''', (event, ref, space['version'], actor, now // 1000, size, reply))
        return ref, dict(space_id=ref, message_id=event, version=space['version'])
    managing = actor == space['maintainer_id']
    members = roster(db, ref)
    if action == 'leave-space':
        if managing:
            if len(members) > 1:
                raise Problem('successor_required', 'transfer maintenance before leaving', 409)
            change_maintainer(db, ref, None)
        cancel_windows(db, ref, event, now)
        # Only an original voter leaving before the deadline invalidates a decision.
        db.execute('''INSERT INTO poll_cancellations(poll_id,leave_event_id,cancelled_at)
                      SELECT p.poll_id,?,? FROM polls p JOIN poll_voters v USING(poll_id)
                      LEFT JOIN poll_cancellations c USING(poll_id)
                      WHERE p.space_id=? AND p.closes_at>? AND v.member_id=? AND c.poll_id IS NULL''',
                   (event, now, ref, now, actor))
        db.execute('DELETE FROM space_offers WHERE space_id=? AND member_id=?', (ref, actor))
        db.execute('''UPDATE space_work SET partner_id=NULL,partner_state=NULL,partner_until=NULL,revision=revision+1
                      WHERE space_id=? AND partner_id=?''', (ref, actor))
        # Leaving before the deadline is not a refusal. Keep already settled results.
        db.execute('''DELETE FROM transfer_results WHERE transfer_id IN (
                          SELECT transfer_id FROM space_work WHERE space_id=? AND successor_id=? AND transfer_until>?)''',
                   (ref, actor, now))
        db.execute('''UPDATE space_work SET successor_id=NULL,transfer_until=NULL,transfer_id=NULL,
                      snoozed_until=NULL,revision=revision+1
                      WHERE space_id=? AND successor_id=?''', (ref, actor))
        db.execute('''UPDATE space_work SET status=0,claimant_id=NULL,expires_at=NULL,wait_id=NULL,revision=revision+1,
                      successor_id=NULL,transfer_until=NULL,transfer_id=NULL,snoozed_until=NULL,checkpoint_id=NULL,
                      partner_id=NULL,partner_state=NULL,partner_until=NULL WHERE space_id=? AND claimant_id=?''',
                   (ref, actor))
        db.execute('DELETE FROM space_members WHERE space_id=? AND member_id=?', (ref, actor))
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
        if data['duration_seconds'] > 86400:
            raise Problem('invalid_integer', 'backup duration cannot exceed 86400 seconds')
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
    sql = f'''SELECT offer_id,expires_at FROM space_offers WHERE {INCOMING}
              ORDER BY expires_at IS NULL,expires_at,offer_id LIMIT 1'''
    return dict(db.execute(sql, (actor, now)).fetchone())


def pending_count(db, actor, now):
    return db.execute(f'SELECT count(*) FROM space_offers WHERE {INCOMING}', (actor, now)).fetchone()[0]


def locate(db, space, message_id):
    row = db.execute('''SELECT version,seq FROM space_messages
                        WHERE space_id=? AND version>=? AND message_id=?''',
                     (space['space_id'], space['joined_version'], message_id)).fetchone()
    if not row:
        raise Problem('not_found', 'choose a visible message in this space', 404)
    return tuple(row)


def discussion(db, space, data, page):
    # A newcomer may see a fresh reply without learning even the ID of its parent.
    sql = '''SELECT m.message_id,m.sender,m.sent_at*1000 sent_at,m.body_bytes,p.message_id AS reply_to_id
             FROM space_messages m LEFT JOIN space_messages p
             ON p.message_id=m.reply_to_id AND p.space_id=m.space_id AND p.version>=?
             WHERE m.space_id=? AND m.version>=?'''
    floor = space['joined_version']
    params = (floor, space['space_id'], floor)
    if 'message_id' in data:
        position = locate(db, space, data['message_id'])
        row = db.execute(sql + ' AND (m.version,m.seq)=(?,?)', params + position).fetchone()
        return originals.detail(db, dict(row), data.get('body_offset'))
    if data['before']:
        sql += ' AND (m.version,m.seq)<(?,?)'
        params += locate(db, space, data['before'])
    result = page(db, sql + ' ORDER BY m.version DESC,m.seq DESC LIMIT ?', params, cursor='message_id')
    originals.fill(db, result['items'])
    return result


def require_draft(db, ref, draft):
    if not db.execute('SELECT 1 FROM drafts WHERE space_id=? AND draft_id=?', (ref, draft)).fetchone():
        raise Problem(*DRAFT_MISSING)


DRAFT = '''SELECT d.draft_id,d.space_id,d.parent_draft_id,d.body_bytes,e.actor AS author_id,
                  e.created_at AS written_at,
                  EXISTS(SELECT 1 FROM drafts c WHERE c.parent_draft_id=d.draft_id) AS continued
           FROM drafts d JOIN events e ON e.id=d.draft_id'''


def drafts(db, actor, data, page):
    ref = data['space_id']
    current(db, actor, ref)
    sql = DRAFT + ' WHERE d.space_id=?'
    params = (ref,)
    if parent := data.get('parent_draft_id'):
        require_draft(db, ref, parent)
        sql += ' AND d.parent_draft_id=?'
        params += (parent,)
    if before := data['before']:
        sql += ' AND d.draft_id<?'
        params += (before,)
    result = page(db, sql + ' ORDER BY d.draft_id DESC LIMIT ?', params, cursor='draft_id')
    for item in result['items']:
        originals.preview(db, item, 100, ref='draft_id')
    return dict(space_id=ref, parent_draft_id=data.get('parent_draft_id')) | result


def query(db, actor, action, data, now, page):
    if action == 'drafts':
        return drafts(db, actor, data, page)
    if action == 'draft':
        row = db.execute(DRAFT + ' JOIN space_members m ON m.space_id=d.space_id'
                         ' WHERE d.draft_id=? AND m.member_id=?', (data['draft_id'], actor)).fetchone()
        if not row:
            raise Problem(*DRAFT_MISSING)
        return originals.detail(db, dict(row), data.get('body_offset'), ref='draft_id')
    if action in ('space-messages', 'space-message'):
        space = current(db, actor, data['space_id'])
        return {'space_id': data['space_id']} | discussion(db, space, data, page)
    if action == 'space':
        ref = data['space_id']
        result = dict(current(db, actor, ref))
        if not db.execute('SELECT 1 FROM participants WHERE room_id=? AND member_id=?',
                          (result['room_id'], actor)).fetchone():
            del result['room_id']
        result['member_ids'] = roster(db, ref)
        if actor == result['maintainer_id']:
            result['outgoing'] = [dict(row, kind=OFFER[row['kind']]) for row in db.execute('''SELECT offer_id,member_id,kind,offered_at
                FROM space_offers WHERE space_id=? AND kind!=2 AND backup_id IS NULL
                ORDER BY offered_at DESC,offer_id DESC''', (ref,))]
        if backup := backup_for(db, ref, actor, now):
            result['backup'] = backup
        return result

    if action == 'space-offers':
        table, cursor, stamp = 'space_offers', 'offer_id', 'offered_at'
        extra, where, params = ',kind,invitee_id,expires_at', INCOMING, (actor, now)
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
