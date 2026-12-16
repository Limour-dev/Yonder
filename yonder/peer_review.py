"""Voluntary two-party reviews, independent of unread cursors and contract acceptance."""

from .common import deadline_after
from .social import find_dm, find_message, peer_queue
from .store import Problem

FIELDS = {
    'request-review': {'member_id': 32, 'message_id': 32, 'duration_seconds': int, 'body': 1000},
    'respond': {'request_id': 32, 'response': 8},
    'request': {'request_id': 32}, 'requests': {'before': int},
    'ack-request': {'request_id': 32, 'status': 9},
}
TRANSITIONS = {
    'accept': ('pending', 'accepted'), 'decline': ('pending', 'declined'),
    'withdraw': ('pending', 'withdrawn'), 'complete': ('accepted', 'completed'),
    'return': ('accepted', 'returned'),
}
MISSING = ('not_found', 'check the review request ID with your DM peer', 404)
# Only an unanswered request can expire. Acceptance survives the response deadline.
STATUS = '''CASE WHEN e.outcome IS NOT NULL THEN e.outcome
                 WHEN a.accepted_at IS NOT NULL THEN 'accepted'
                 WHEN r.respond_by<=? THEN 'expired' ELSE 'pending' END'''
SUMMARY = f'''r.request_id,r.requester_id,r.recipient_id,r.opened_at,r.respond_by,
              r.message_id,m.room_id,m.attempt_id,a.accepted_at,e.ended_at,{STATUS} status'''
HISTORY = ''' FROM review_requests r
              LEFT JOIN review_acceptances a ON a.request_id=r.request_id
              LEFT JOIN review_endings e ON e.request_id=r.request_id'''
VISIBLE = HISTORY + ''' JOIN messages m ON m.message_id=r.message_id
                       WHERE (r.requester_id=? OR r.recipient_id=?)'''
# One current response per outgoing request. Opening order is stable even if a report
# arrives between pages; the sender's checks are never exposed to the reviewer.
UPDATES = f'''SELECT * FROM (SELECT {SUMMARY}{HISTORY} JOIN messages m ON m.message_id=r.message_id
                             WHERE r.requester_id=?) u
              WHERE u.status NOT IN ('pending','withdrawn') AND NOT EXISTS (
                  SELECT 1 FROM review_checks c WHERE c.request_id=u.request_id AND c.status=u.status)'''


def unchecked(db, actor, now, ref):
    return db.execute(UPDATES + ' AND u.request_id=?', (now, actor, ref)).fetchone()


def updates(db, actor, now, before, page):
    sql = UPDATES
    params = (now, actor)
    if before:
        anchor = db.execute('SELECT opened_at FROM review_requests WHERE requester_id=? AND request_id=?',
                            (actor, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += ' AND (opened_at,request_id)<(?,?)'
        params += (anchor[0], before)
    sql += ' ORDER BY opened_at DESC,request_id DESC LIMIT ?'
    return page(db, sql, params, cursor='request_id') | {'queue': 'updates'}


def lookup(db, actor, request_id, now):
    row = db.execute(f'SELECT {SUMMARY},r.body,e.report{VISIBLE} AND r.request_id=?',
                     (now, actor, actor, request_id)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return dict(row)


def mutate(db, actor, action, data, event, now):
    if action == 'request-review':
        peer, message = data['member_id'], data['message_id']
        _, room = find_dm(db, actor, peer)
        # Never create a room or fall back to public when the pair has no DM history.
        find_message(db, room, message, now)
        deadline = deadline_after(now, data['duration_seconds'])
        db.execute('INSERT INTO review_requests VALUES (?,?,?,?,?,?,?)',
                   (event, actor, peer, message, data['body'], now, deadline))
        return event, dict(request_id=event, status='pending', respond_by=deadline)

    if action == 'ack-request':
        ref, status = data['request_id'], data['status']
        if status not in ('accepted', 'declined', 'completed', 'returned', 'expired'):
            raise Problem('invalid_fields', 'use the status from requests --updates')
        row = unchecked(db, actor, now, ref)
        if not row:
            raise Problem(*MISSING)
        if row['status'] != status:
            raise Problem('request_changed', 'refresh request before acknowledging a newer response', 409)
        db.execute('INSERT INTO review_checks VALUES (?,?)', (ref, status))
        return ref, dict(request_id=ref, status=status)

    request_id, response = data['request_id'], data['response']
    if response not in TRANSITIONS:
        raise Problem('invalid_fields', 'choose accept, decline, withdraw, complete or return')
    item = lookup(db, actor, request_id, now)
    role = 'requester_id' if response == 'withdraw' else 'recipient_id'
    if item[role] != actor:
        raise Problem('forbidden', 'check your role in this request', 403)
    required, status = TRANSITIONS[response]
    if item['status'] != required:
        raise Problem('request_changed', 'refresh request; check its status and response deadline', 409)
    if status == 'accepted':
        db.execute('INSERT INTO review_acceptances VALUES (?,?,?)', (request_id, event, now))
    else:
        db.execute('INSERT INTO review_endings VALUES (?,?,?,?,?)',
                   (request_id, event, now, status, data.get('body')))
    return request_id, dict(request_id=request_id, status=status)


def counts(db, actor, now):
    sql = f'''SELECT status,count(*) FROM (SELECT {STATUS} status{HISTORY} WHERE r.recipient_id=?)
              WHERE status IN ('pending','accepted') GROUP BY status'''
    return {'pending': 0, 'accepted': 0} | dict(db.execute(sql, (now, actor)))


def query(db, actor, action, data, now, page):
    if action == 'request':
        item = lookup(db, actor, data['request_id'], now)
        if actor == item['requester_id']:
            item['needs_ack'] = unchecked(db, actor, now, item['request_id']) is not None
        return item
    if data.get('updates'):
        return updates(db, actor, now, data['before'], page)
    return peer_queue(db, actor, action, data, now, page, summary=f'SELECT {SUMMARY}{VISIBLE}',
                      sender='requester_id', missing=MISSING)
