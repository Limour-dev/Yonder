"""Opt-in spaces. A source room is a link, never an access grant in either direction."""

from difflib import unified_diff

from .social import membership
from .store import Problem

FIELDS = {
    'create-space': {'room_id': 32, 'title': 48},
    'offer-space': {'space_id': 32, 'version': int, 'member_id': 32, 'kind': 8},
    'decide-space': {'offer_id': 32, 'response': 8},
    'leave-space': {'space_id': 32, 'version': int},
    'space': {'space_id': 32}, 'spaces': {'before': int}, 'space-offers': {'before': int},
    'send-space': {'space_id': 32, 'version': int, 'body': 1000},
    'space-messages': {'space_id': 32, 'before': int},
    'space-message': {'space_id': 32, 'message_id': 32},
    'space-brief': {'space_id': 32}, 'brief-history': {'space_id': 32, 'before': int},
    'brief-updates': {'before': int}, 'watch-brief': {'space_id': 32, 'version': int},
    'mark-brief': {'watch_id': 32, 'revision': int}, 'unwatch-brief': {'watch_id': 32},
    'publish-brief': {'space_id': 32, 'version': int, 'base_revision': int, 'body': 4096, 'share_with_future': bool},
}
MAX_SEATS = 32  # Includes pending invitations; keeps the roster and outgoing list bounded.
MISSING = ('not_found', 'refresh spaces or space-offers from the first page', 404)
CHANGED = ('space_changed', 'refresh the roster and pending offers', 409)
WATCH_MISSING = ('not_found', 'refresh brief-updates or space-brief', 404)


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


def pending(db, ref):
    return [dict(row) for row in db.execute('''SELECT offer_id,member_id,kind,offered_at FROM space_offers
                 WHERE space_id=? ORDER BY offered_at DESC,offer_id DESC''', (ref,))]


def change_maintainer(db, ref, successor):
    # No successor means the last member left. Never inherit a previous maintainer's invitations.
    db.execute('DELETE FROM space_offers WHERE space_id=?', (ref,))
    db.execute('UPDATE spaces SET maintainer_id=? WHERE space_id=?', (successor, ref))


def cancel_windows(db, ref, event, now):
    # Only a change in who participates (not a maintenance handover) ends a live trial.
    db.execute('''INSERT INTO window_stops(window_id,stop_id,reason,stopped_at)
                  SELECT w.window_id,?,'cancelled',? FROM space_windows w
                  LEFT JOIN window_starts USING(window_id) LEFT JOIN window_stops USING(window_id)
                  WHERE w.space_id=? AND stop_id IS NULL AND coalesce(closes_at,consent_until)>?''',
               (event, now, ref, now))


def decide(db, actor, data, event, now):
    offer, response = data['offer_id'], data['response']
    if response not in ('accept', 'decline', 'withdraw'):
        raise Problem('invalid_fields', 'choose accept, decline or withdraw')
    row = db.execute('''SELECT o.*,s.maintainer_id,s.version FROM space_offers o JOIN spaces s USING(space_id)
                        WHERE offer_id=? AND ? IN (o.member_id,s.maintainer_id)''', (offer, actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if actor != row['maintainer_id' if response == 'withdraw' else 'member_id']:
        raise Problem('forbidden', 'check your role in this offer', 403)
    ref, kind = row['space_id'], row['kind']
    db.execute('DELETE FROM space_offers WHERE offer_id=?', (offer,))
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
    return ref, dict(space_id=ref, offer_id=offer, kind=kind, response=response)


def mutate(db, actor, action, data, event, now):
    if action == 'create-space':
        room = membership(db, actor, data['room_id'])
        if room['kind'] != 'group':
            raise Problem('invalid_fields', 'start from a fixed group')
        db.execute('INSERT INTO spaces VALUES (?,?,?,?,1)', (event, room['room_id'], data['title'], actor))
        db.execute('INSERT INTO space_members VALUES (?,?,?,?,1)', (event, actor, event, now))
        return event, dict(space_id=event, version=1)
    if action == 'decide-space':
        return decide(db, actor, data, event, now)
    if action in ('mark-brief', 'unwatch-brief'):
        return change_watch(db, actor, action, data)

    ref = data['space_id']
    space = current(db, actor, ref)
    if data['version'] != space['version']:
        raise Problem(*CHANGED)
    if action == 'watch-brief':
        added = db.execute('''INSERT INTO brief_watches(watch_id,space_id,member_id,watched_at) VALUES (?,?,?,?)
                              ON CONFLICT(space_id,member_id) DO NOTHING''', (event, ref, actor, now))
        if not added.rowcount:
            raise Problem('already_watching', 'read space-brief for your current watch', 409)
        return ref, dict(space_id=ref, watch_id=event, checked_revision=0)
    if action == 'publish-brief':
        latest = latest_brief(db, ref)
        if data['base_revision'] != latest:
            raise Problem('brief_changed', 'read space-brief and merge changes before publishing', 409)
        db.execute('INSERT INTO space_briefs(space_id,revision,brief_id,body) VALUES (?,?,?,?)',
                   (ref, latest + 1, event, data['body']))
        return ref, dict(space_id=ref, revision=latest + 1)
    if action == 'send-space':
        reply = data.get('reply_to_id')
        if reply:
            locate(db, space, reply)
        db.execute('''INSERT INTO space_messages(message_id,space_id,version,sender,sent_at,body,reply_to_id)
                      VALUES (?,?,?,?,?,?,?)''', (event, ref, space['version'], actor, now, data['body'], reply))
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
        db.execute('''UPDATE space_work SET status='open',claimant_id=NULL,expires_at=NULL,wait_id=NULL,revision=revision+1,
                      successor_id=NULL,transfer_until=NULL,transfer_id=NULL,snoozed_until=NULL,checkpoint_id=NULL,
                      partner_id=NULL,partner_state=NULL,partner_until=NULL WHERE space_id=? AND claimant_id=?''',
                   (ref, actor))
        db.execute('DELETE FROM space_members WHERE space_id=? AND member_id=?', (ref, actor))
        db.execute('UPDATE spaces SET version=version+1 WHERE space_id=?', (ref,))
        return ref, dict(space_id=ref, closed=managing)

    if not managing:
        raise Problem('forbidden', 'only the current maintainer can make offers', 403)
    peer, kind = data['member_id'], data['kind']
    if kind not in ('invite', 'maintain'):
        raise Problem('invalid_fields', 'choose invite or maintain')
    if (actor == peer or (peer in members) != (kind == 'maintain') or
            not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone()):
        raise Problem('invalid_members', 'invite a nonmember or nominate another current member')
    offers = pending(db, ref)
    if any(o['member_id'] == peer or o['kind'] == kind == 'maintain' for o in offers):
        raise Problem(*CHANGED)
    if kind == 'invite' and len(members) + sum(o['kind'] == 'invite' for o in offers) >= MAX_SEATS:
        raise Problem('space_full', 'pending invitations also reserve seats', 409)
    db.execute('INSERT INTO space_offers VALUES (?,?,?,?,?)', (event, ref, peer, kind, now))
    return ref, dict(space_id=ref, offer_id=event, kind=kind, member_id=peer)


def pending_count(db, actor):
    return db.execute('SELECT count(*) FROM space_offers WHERE member_id=?', (actor,)).fetchone()[0]


def locate(db, space, message_id):
    row = db.execute('''SELECT version,seq FROM space_messages
                        WHERE space_id=? AND version>=? AND message_id=?''',
                     (space['space_id'], space['joined_version'], message_id)).fetchone()
    if not row:
        raise Problem('not_found', 'choose a visible message in this space', 404)
    return tuple(row)


def discussion(db, space, data, page):
    # A newcomer may see a fresh reply without learning even the ID of its parent.
    sql = '''SELECT m.message_id,m.sender,m.sent_at,m.body,p.message_id AS reply_to_id
             FROM space_messages m LEFT JOIN space_messages p
             ON p.message_id=m.reply_to_id AND p.space_id=m.space_id AND p.version>=?
             WHERE m.space_id=? AND m.version>=?'''
    floor = space['joined_version']
    params = (floor, space['space_id'], floor)
    if 'message_id' in data:
        position = locate(db, space, data['message_id'])
        row = db.execute(sql + ' AND (m.version,m.seq)=(?,?)', params + position).fetchone()
        return dict(row)
    if data['before']:
        sql += ' AND (m.version,m.seq)<(?,?)'
        params += locate(db, space, data['before'])
    return page(db, sql + ' ORDER BY m.version DESC,m.seq DESC LIMIT ?', params, cursor='message_id')


def latest_brief(db, ref):
    return db.execute('SELECT coalesce(max(revision),0) FROM space_briefs WHERE space_id=?', (ref,)).fetchone()[0]


def change_watch(db, actor, action, data):
    # The membership FK removes the watch on exit. Never retarget a stale request by space ID.
    watch = data['watch_id']
    row = db.execute('SELECT space_id,checked_revision FROM brief_watches WHERE watch_id=? AND member_id=?',
                     (watch, actor)).fetchone()
    if not row:
        raise Problem(*WATCH_MISSING)
    ref = row['space_id']
    result = dict(space_id=ref, watch_id=watch)
    if action == 'unwatch-brief':
        db.execute('DELETE FROM brief_watches WHERE watch_id=?', (watch,))
    else:
        revision = data['revision']
        if not row['checked_revision'] < revision <= latest_brief(db, ref):
            raise Problem('invalid_brief_mark', 'choose a newer published revision from space-brief', 409)
        db.execute('UPDATE brief_watches SET checked_revision=? WHERE watch_id=?', (revision, watch))
        result['checked_revision'] = revision
    return ref, result


def brief_updates(db, actor, data, page):
    # Stable order across publications. Only look up the newest version per watched space.
    all_watched = data.get('all_watched', False)
    sql = '''SELECT w.watch_id,w.space_id,s.title,w.checked_revision,w.watched_at,
                    (SELECT coalesce(max(revision),0) FROM space_briefs b WHERE b.space_id=w.space_id) AS latest_revision
             FROM brief_watches w JOIN spaces s USING(space_id) WHERE w.member_id=?'''
    if not all_watched:
        sql += ' AND EXISTS (SELECT 1 FROM space_briefs b WHERE b.space_id=w.space_id AND b.revision>w.checked_revision)'
    params = (actor,)
    if before := data['before']:
        anchor = db.execute(sql + ' AND w.watch_id=?', (actor, before)).fetchone()
        if not anchor:
            raise Problem(*WATCH_MISSING)
        sql += ' AND (w.watched_at,w.watch_id)<(?,?)'
        params += (anchor['watched_at'], before)
    sql += ' ORDER BY w.watched_at DESC,w.watch_id DESC LIMIT ?'
    return dict(all_watched=all_watched) | page(db, sql, params, cursor='watch_id')


def brief(db, space, data, page):
    # References are plain text. Never resolve or embed the source on behalf of readers.
    ref = space['space_id']
    latest = latest_brief(db, ref)
    result = dict(space_id=ref, version=space['version'], latest_revision=latest)
    columns = 'b.revision,b.brief_id,e.actor AS author_id,e.created_at AS published_at'
    source = 'FROM space_briefs b JOIN events e ON e.id=b.brief_id WHERE b.space_id=?'
    missing = ('not_found', 'choose a revision from brief-history in this space', 404)
    if 'before' in data:
        bound = latest + 1
        if before := data['before']:
            anchor = db.execute('SELECT revision FROM space_briefs WHERE space_id=? AND brief_id=?',
                                (ref, before)).fetchone()
            if not anchor:
                raise Problem(*missing)
            bound = anchor[0]
        sql = f'SELECT {columns} {source} AND b.revision<? ORDER BY b.revision DESC LIMIT ?'
        return result | page(db, sql, (ref, bound), cursor='brief_id')

    revision = data.get('revision', latest)
    if not revision and 'compare_with' not in data:
        return result | dict(revision=0)

    def read(number):
        row = db.execute(f'SELECT {columns},b.body {source} AND b.revision=?', (ref, number)).fetchone()
        if not row:
            raise Problem(*missing)
        return dict(row)

    result.update(read(revision))
    if base := data.get('compare_with'):
        old = read(base)['body']
        diff = unified_diff(old.split('\n'), result['body'].split('\n'), f'r{base}', f'r{revision}', lineterm='')
        result.update(compare_with=base, diff='\n'.join(diff))
    return result


def query(db, actor, action, data, page):
    if action == 'brief-updates':
        return brief_updates(db, actor, data, page)
    if action in ('space-brief', 'brief-history'):
        ref = data['space_id']
        result = brief(db, current(db, actor, ref), data, page)
        if action == 'space-brief':
            watch = db.execute('SELECT watch_id,checked_revision FROM brief_watches WHERE space_id=? AND member_id=?',
                               (ref, actor)).fetchone()
            if watch:
                result.update(watch)
        return result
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
            result['outgoing'] = pending(db, ref)
        return result

    if action == 'space-offers':
        table, cursor, stamp, extra = 'space_offers', 'offer_id', 'offered_at', ',kind'
    else:
        table, cursor, stamp, extra = 'space_members', 'membership_id', 'joined_at', ''
    sql = f'''SELECT space_id,title,maintainer_id,{cursor},{stamp}{extra}
              FROM {table} JOIN spaces USING(space_id) WHERE member_id=?'''
    params = (actor,)
    if before := data['before']:
        anchor = db.execute(f'SELECT {stamp} FROM {table} WHERE member_id=? AND {cursor}=?',
                            (actor, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += f' AND ({stamp},{cursor})<(?,?)'
        params += (anchor[0], before)
    sql += f' ORDER BY {stamp} DESC,{cursor} DESC LIMIT ?'
    return page(db, sql, params, cursor=cursor)
