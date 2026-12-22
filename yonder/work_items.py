"""Unpaid space board. A revision fences every write, including a new lease by the same member."""

from . import originals, spaces
from .codes import DECISION, NOTE, PARTNER, WORK
from .common import WORK_FOCUS, deadline_after
from .parameters import check_fields, cursor_field
from .store import Problem

TARGET = {'work_id': 16, 'revision': int, 'version': int}
FIELDS = {
    'space-work': {'space_id': 16, 'before': int}, 'work-item': {'work_id': 16},
    'open-work': {'space_id': 16, 'version': int, 'title': 120, 'body': originals.validate, 'share_with_future': bool},
    'claim-work': {**TARGET, 'duration_seconds': int, 'share_with_future': bool},
    'invite-work': {**TARGET, 'member_id': 16},
    'cancel-work-invite': TARGET,
    'checkpoint-work': {**TARGET, 'body': originals.validate, 'share_with_future': bool},
    'work-checkpoints': {'work_id': 16, 'before': int},
    'offer-transfer': {**TARGET, 'member_id': 16},
    'work-transfers': {'before': int},
    'transfer-results': {'before': int},
    'ack-transfer': {'transfer_id': 16},
    'work-ready': {'before': int},
    'ack-ready': {'wait_id': 16},
    'snooze-transfer': {'transfer_id': 16, 'snooze_seconds': int},
    'accept-transfer': {**TARGET, 'duration_seconds': int, 'share_with_future': bool},
    'cancel-transfer': TARGET,
    'join-work': {**TARGET, 'duration_seconds': int, 'share_with_future': bool},
    'renew-work': {**TARGET, 'duration_seconds': int},
    'return-work': TARGET,
    'update-work': {**TARGET, 'kind': 8, 'body': originals.validate, 'share_with_future': bool},
    'review-work': {**TARGET, 'note_id': 16, 'body': originals.validate, 'share_with_future': bool},
    'work-reviews': {'work_id': 16, 'before': int},
    'work-dependency': {**TARGET, 'operation': 6, 'prerequisite_id': 16, 'share_with_future': bool},
}
HISTORY = {'work-checkpoints': ('work_checkpoints', 'checkpoint_id'), 'work-reviews': ('work_reviews', 'review_id')}
MAX_LEASE = 7 * 86400  # Trial bound on remaining time, not a limit on voluntary renewals.
MAX_PREREQUISITES = 10  # Bound the direct links returned with one work-item.
MISSING = ('not_found', 'choose a work item in a current space', 404)
CHANGED = ('work_changed', 'refresh work-item and check the revision and lease', 409)


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in HISTORY and 'body_offset' in data:
        return check_fields(data, {'work_id': 16, HISTORY[action][1]: 16, 'body_offset': int})
    if action == 'work-item' and 'body_offset' in data:
        fields.update(body_offset=int, body_field=4)
        if data.get('body_field') == 'note':
            fields['note_id'] = 16
    if action == 'space-work' and 'focus' in data:
        if data['focus'] not in WORK_FOCUS:
            raise Problem('invalid_fields', 'choose ' + ', '.join(WORK_FOCUS))
        fields['focus'] = 16
    elif action == 'work-transfers' and 'snoozed' in data:
        fields['snoozed'] = bool
    cursor_field(action, data, fields)
    check_fields(data, fields)


def clear_partner(item):
    item.update(partner_id=None, partner_state=None, partner_until=None)


def clear_transfer(item):
    item.update(successor_id=None, transfer_until=None, transfer_id=None, snoozed_until=None)


def end_lease(item, status='open'):
    item.update(status=status, claimant_id=None, expires_at=None)
    # Prerequisites only project the lead lease; the board omits checkpoint IDs.
    if 'checkpoint_id' in item:
        item['checkpoint_id'] = None
        item['wait_id'] = None
    if item.get('partner_id'):
        clear_partner(item)
    if item.get('successor_id'):
        clear_transfer(item)


def effective(item, now):
    item['status'] = WORK[item['status']]
    if item.get('partner_state') is not None:
        item['partner_state'] = PARTNER[item['partner_state']]
    if item.get('note_kind') is not None:
        item['note_kind'] = NOTE[item['note_kind']]
    # Expiry needs neither a scan nor a write on read. Preserve the last note across leases.
    if item['expires_at'] and item['expires_at'] <= now:
        end_lease(item)
    if item.get('transfer_until') and item['transfer_until'] <= now:
        clear_transfer(item)
    if item.get('partner_until') and item['partner_until'] <= now:
        clear_partner(item)
    return item


def visible(item, actor):
    # Never publish an unaccepted invitation on the shared board.
    if actor not in (item['claimant_id'], item['successor_id']):
        clear_transfer(item)
    item.pop('snoozed_until', None)  # Private to the recipient's queue, even from the lead.
    item.pop('wait_id', None)
    if item['partner_state'] == 'invited' and actor not in (item['claimant_id'], item['partner_id']):
        clear_partner(item)
    return item


def detail(db, actor, ref, now):
    row = db.execute('''SELECT w.*,s.version FROM space_work w JOIN spaces s USING(space_id)
                        JOIN space_members m USING(space_id) WHERE w.work_id=? AND m.member_id=?''',
                     (ref, actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    item = dict(row)
    del item['seq']
    return effective(item, now)


def prerequisites(db, item, now):
    rows = db.execute('''SELECT p.work_id,p.title,p.status,p.claimant_id,p.expires_at
                         FROM work_dependencies d JOIN space_work p ON p.work_id=d.prerequisite_id
                         WHERE d.work_id=? AND p.space_id=? ORDER BY p.status=3,p.seq''',
                      (item['work_id'], item['space_id']))
    return [effective(dict(row), now) for row in rows]


def change_dependency(db, item, data):
    ref, target = item['work_id'], data['prerequisite_id']
    if data['operation'] == 'remove':
        if not db.execute('DELETE FROM work_dependencies WHERE work_id=? AND prerequisite_id=?', (ref, target)).rowcount:
            raise Problem(*MISSING)
        return
    if data['operation'] != 'add':
        raise Problem('invalid_fields', 'choose add or remove')
    if not db.execute('SELECT 1 FROM space_work WHERE work_id=? AND space_id=?', (target, item['space_id'])).fetchone():
        raise Problem(*MISSING)
    links = db.execute('SELECT prerequisite_id FROM work_dependencies WHERE work_id=?', (ref,)).fetchall()
    if any(row[0] == target for row in links):
        raise Problem('duplicate_dependency', 'already a direct prerequisite', 409)
    if len(links) >= MAX_PREREQUISITES:
        raise Problem('dependency_limit', f'at most {MAX_PREREQUISITES} direct prerequisites')
    # Include the target itself; UNION visits each reachable item once even on converging paths.
    cycle = db.execute('''WITH RECURSIVE reachable(id) AS (
                              SELECT ? UNION SELECT d.prerequisite_id FROM work_dependencies d
                              JOIN reachable r ON d.work_id=r.id
                          ) SELECT 1 FROM reachable WHERE id=?''', (target, ref)).fetchone()
    if cycle:
        raise Problem('dependency_cycle', 'cannot depend on this work item directly or indirectly', 409)
    db.execute('INSERT INTO work_dependencies(work_id,prerequisite_id) VALUES (?,?)', (ref, target))


def history(db, actor, action, data, now, page):
    item = detail(db, actor, data['work_id'], now)
    params = (item['work_id'],)
    table, cursor = HISTORY[action]
    if 'body_offset' in data:
        row = db.execute(f'SELECT {cursor},body_bytes FROM {table} WHERE work_id=? AND {cursor}=?',
                         (*params, data[cursor])).fetchone()
        if not row:
            raise Problem(*MISSING)
        return originals.detail(db, row, data['body_offset'], ref=cursor)
    if action == 'work-checkpoints':
        sql = '''SELECT r.checkpoint_id,r.revision,r.body_bytes,e.actor AS author_id,e.created_at
                 FROM work_checkpoints r JOIN events e ON e.id=r.checkpoint_id WHERE r.work_id=?'''
    else:
        sql = '''SELECT r.review_id,r.revision,r.note_id,r.body_bytes,
                        e.actor AS reviewer_id,e.created_at AS reviewed_at,
                        n.actor AS note_author_id,n.created_at AS noted_at
                 FROM work_reviews r JOIN events e ON e.id=r.review_id JOIN events n ON n.id=r.note_id
                 WHERE r.work_id=?'''
    if before := data['before']:
        anchor = db.execute(f'SELECT seq FROM {table} WHERE work_id=? AND {cursor}=?', (*params, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += ' AND r.seq<?'
        params += (anchor[0],)
    result = page(db, sql + ' ORDER BY r.seq DESC LIMIT ?', params, cursor=cursor)
    originals.fill(db, result['items'], ref=cursor)
    if action == 'work-checkpoints':
        return dict(work_id=item['work_id'], checkpoint_id=item['checkpoint_id'], **result)
    for review in result['items']:
        review['current'] = review['revision'] == item['revision'] and review['note_id'] == item['note_id']
    return dict(work_id=item['work_id'], revision=item['revision'], note_id=item['note_id'], **result)


def incoming_transfers(actor, now, snoozed):
    # Both the cursor and the write must still belong to this member's live queue.
    sql = ''' FROM space_work w JOIN spaces s USING(space_id) JOIN space_members m USING(space_id)
              WHERE w.successor_id=? AND m.member_id=w.successor_id AND w.transfer_until>? AND w.expires_at>?'''
    sql += ' AND w.snoozed_until>?' if snoozed else ' AND (w.snoozed_until IS NULL OR w.snoozed_until<=?)'
    return sql, (actor, now, now, now)


def transfer_deadline(db, sql, params, ref):
    row = db.execute('SELECT w.transfer_until' + sql + ' AND w.transfer_id=?', (*params, ref)).fetchone()
    if not row:
        raise Problem('not_found', 'refresh work-transfers from the first page', 404)
    return row[0]


def transfers(db, actor, data, now, page):
    snoozed = data.get('snoozed', False)
    sql, params = incoming_transfers(actor, now, snoozed)
    if before := data['before']:
        until = transfer_deadline(db, sql, params, before)
        sql += ' AND (w.transfer_until,w.transfer_id)>(?,?)'
        params += (until, before)
    fields = '''SELECT w.transfer_id,w.transfer_until,w.space_id,s.title AS space_title,
                       w.work_id,w.title,w.status,w.revision,w.claimant_id'''
    if snoozed:
        fields += ',w.snoozed_until'
    result = page(db, fields + sql + ' ORDER BY w.transfer_until,w.transfer_id LIMIT ?', params, cursor='transfer_id')
    for item in result['items']:
        item['status'] = WORK[item['status']]
    return dict(snoozed=snoozed, **result)


# A reply replaces the scheduled expiry. The sender's membership owns the row,
# not the current holder of the work item, which may have changed many times.
RESULTS = ''' FROM transfer_results r JOIN space_work w USING(work_id,space_id) JOIN spaces s USING(space_id)
              WHERE r.sender_id=? AND r.result_at<=?'''


def result_anchor(db, actor, now, ref):
    row = db.execute('SELECT r.result_at' + RESULTS + ' AND r.transfer_id=?', (actor, now, ref)).fetchone()
    if not row:
        raise Problem('not_found', 'refresh transfer-results from the first page', 404)
    return row[0]


def transfer_results(db, actor, data, now, page):
    sql = '''SELECT r.transfer_id,r.space_id,s.title AS space_title,r.work_id,w.title,r.recipient_id,
                    CASE r.outcome WHEN 0 THEN 'accepted' WHEN 1 THEN 'declined' ELSE 'expired' END outcome,r.result_at''' + RESULTS
    params = (actor, now)
    if before := data['before']:
        sql += ' AND (r.result_at,r.transfer_id)<(?,?)'
        params += (result_anchor(db, actor, now, before), before)
    return page(db, sql + ' ORDER BY r.result_at DESC,r.transfer_id DESC LIMIT ?', params, cursor='transfer_id')


# Only a lead who started this lease or edited this dependency set with unfinished
# prerequisites can have a wait_id. Resolve it on read, without fan-out on completion.
READY = ''' FROM space_work w JOIN spaces s USING(space_id) JOIN space_members m USING(space_id)
            WHERE w.claimant_id=? AND m.member_id=w.claimant_id AND w.expires_at>? AND w.wait_id IS NOT NULL
              AND NOT EXISTS (SELECT 1 FROM work_dependencies d JOIN space_work p ON p.work_id=d.prerequisite_id
                              WHERE d.work_id=w.work_id AND p.status<>3)'''


def ready_anchor(db, actor, now, wait_id):
    row = db.execute('SELECT w.seq' + READY + ' AND w.wait_id=?', (actor, now, wait_id)).fetchone()
    if not row:
        raise Problem('not_found', 'refresh work-ready from the first page', 404)
    return row[0]


def ready(db, actor, data, now, page):
    sql = '''SELECT w.wait_id,w.space_id,s.title AS space_title,w.work_id,w.title,w.status,w.revision,w.expires_at''' + READY
    params = (actor, now)
    if before := data['before']:
        sql += ' AND w.seq<?'
        params += (ready_anchor(db, actor, now, before),)
    result = page(db, sql + ' ORDER BY w.seq DESC LIMIT ?', params, cursor='wait_id')
    for item in result['items']:
        item['status'] = WORK[item['status']]
    return result


def query(db, actor, action, data, now, page):
    if action == 'work-ready':
        return ready(db, actor, data, now, page)
    if action == 'transfer-results':
        return transfer_results(db, actor, data, now, page)
    if action == 'work-transfers':
        return transfers(db, actor, data, now, page)
    if action == 'work-item':
        item = detail(db, actor, data['work_id'], now)
        fields = {'body': (item['work_id'], 0, item.pop('body_bytes'))}
        size = item.pop('note_bytes')
        if size:
            fields['note'] = (item['note_id'], 0, size)
        else:
            item['note'] = None
        if 'note_id' in data and data['note_id'] != item['note_id']:
            raise Problem(*CHANGED)
        if 'body_offset' not in data:
            item['prerequisites'] = prerequisites(db, item, now)
        return originals.named(db, visible(item, actor), 'work_id', data, fields)
    if action in HISTORY:
        return history(db, actor, action, data, now, page)
    return board(db, actor, data, now, page)


def board(db, actor, data, now, page):
    space = spaces.current(db, actor, data['space_id'])
    ref = space['space_id']
    focus = data.get('focus')
    fields = '''SELECT w.work_id,w.title,w.revision,w.status,w.claimant_id,w.expires_at,
                       w.partner_id,w.partner_state,w.partner_until,w.successor_id,w.transfer_until,w.transfer_id,
                       (SELECT count(*) FROM work_dependencies d JOIN space_work p ON p.work_id=d.prerequisite_id
                        WHERE d.work_id=w.work_id AND p.space_id=w.space_id AND p.status<>3) AS pending_prerequisites'''
    sql = ' FROM space_work w WHERE w.space_id=?'
    params = (ref,)
    if focus == 'available':
        # A return or departure clears expires_at without recording when the new vacancy began on the board.
        fields += ''',e.created_at,CASE WHEN w.revision=1 THEN e.created_at ELSE w.expires_at END AS available_since'''
        sql = ''' FROM space_work w JOIN events e ON e.id=w.work_id
                  WHERE w.space_id=? AND (w.status=0 OR w.expires_at<=?)'''
        params = (ref, now)
    elif focus == 'bottlenecks':
        # Group only this board's direct links. Two distinct examples suffice to verify the threshold.
        fields += ',b.unfinished_dependents,b.low_id,b.high_id'
        sql = ''' FROM space_work w JOIN (
                      SELECT d.prerequisite_id,count(*) AS unfinished_dependents,
                             min(d.work_id) AS low_id,max(d.work_id) AS high_id
                      FROM space_work child JOIN work_dependencies d ON d.work_id=child.work_id
                      WHERE child.space_id=? AND child.status<>3
                      GROUP BY d.prerequisite_id HAVING count(*)>=2
                  ) b ON b.prerequisite_id=w.work_id WHERE w.space_id=? AND w.status<>3 '''
        params = (ref, ref)
    oldest = focus == 'available'
    if before := data['before']:
        anchor = db.execute('SELECT seq FROM space_work WHERE space_id=? AND work_id=?', (ref, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += ' AND w.seq>?' if oldest else ' AND w.seq<?'
        params += (anchor[0],)
    sql += ' ORDER BY w.seq ASC LIMIT ?' if oldest else ' ORDER BY w.seq DESC LIMIT ?'
    result = page(db, fields + sql, params, cursor='work_id')
    if focus:
        result['focus'] = focus
    for item in result['items']:
        if focus == 'bottlenecks':
            item['example_dependent_ids'] = [item.pop('low_id'), item.pop('high_id')]
        visible(effective(item, now), actor)
    return dict(space_id=space['space_id'], version=space['version'], **result)


def invitation(db, item, actor, action, data, event, now):
    if action in ('invite-work', 'offer-transfer'):
        if actor != item['claimant_id'] or item['partner_id'] or item['successor_id']:
            raise Problem(*CHANGED)
        peer = data['member_id']
        if peer == actor or peer not in spaces.roster(db, item['space_id']):
            raise Problem('invalid_members', 'invite another current member of this space')
        # Freeze both types of offer at the original deadline, even if the lead renews.
        if action == 'offer-transfer':
            if not item['checkpoint_id']:
                raise Problem('checkpoint_required', 'append a checkpoint during this lease first', 409)
            item.update(successor_id=peer, transfer_id=event, transfer_until=item['expires_at'])
            db.execute('''INSERT INTO transfer_results(transfer_id,work_id,space_id,sender_id,recipient_id,result_at)
                          VALUES (?,?,?,?,?,?)''', (event, item['work_id'], item['space_id'], actor, peer, item['expires_at']))
        else:
            item.update(partner_id=peer, partner_state='invited', partner_until=item['expires_at'])
    elif action == 'cancel-transfer':
        if not item['successor_id'] or actor not in (item['claimant_id'], item['successor_id']):
            raise Problem(*CHANGED)
        clear_transfer(item)
    elif action == 'cancel-work-invite':
        if item['partner_state'] != 'invited' or actor not in (item['claimant_id'], item['partner_id']):
            raise Problem(*CHANGED)
        clear_partner(item)
    else:  # join-work
        if item['partner_state'] != 'invited' or actor != item['partner_id']:
            raise Problem(*CHANGED)
        until = min(deadline_after(now, data['duration_seconds']), item['expires_at'])
        item.update(partner_state='joined', partner_until=until)


def mutate(db, actor, action, data, event, now):
    if action == 'ack-transfer':
        ref = data['transfer_id']
        result_anchor(db, actor, now, ref)
        db.execute('DELETE FROM transfer_results WHERE transfer_id=?', (ref,))
        return ref, dict(transfer_id=ref)
    if action == 'ack-ready':
        ref = data['wait_id']
        seq = ready_anchor(db, actor, now, ref)
        db.execute('UPDATE space_work SET wait_id=NULL WHERE seq=?', (seq,))
        return ref, dict(wait_id=ref)
    if action == 'snooze-transfer':
        ref = data['transfer_id']
        sql, params = incoming_transfers(actor, now, False)
        deadline = transfer_deadline(db, sql, params, ref)
        until = deadline_after(now, data['snooze_seconds'])
        if until >= deadline:
            raise Problem('invalid_duration', 'resume before the invitation expires')
        # A private preference, not a board revision or a response to the invitation.
        db.execute('UPDATE space_work SET snoozed_until=? WHERE transfer_id=?', (until, ref))
        return ref, dict(transfer_id=ref, snoozed_until=until, transfer_until=deadline)
    if action == 'open-work':
        space = spaces.current(db, actor, data['space_id'])
        if space['version'] != data['version']:
            raise Problem(*spaces.CHANGED)
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO space_work(work_id,space_id,author_id,title,body_bytes) VALUES (?,?,?,?,?)',
                   (event, space['space_id'], actor, data['title'], size))
        return event, dict(space_id=space['space_id'], work_id=event, revision=1, status='open')

    ref = data['work_id']
    item = detail(db, actor, ref, now)
    if item['version'] != data['version']:
        raise Problem(*spaces.CHANGED)
    if item['revision'] != data['revision']:
        raise Problem(*CHANGED)
    lead = actor == item['claimant_id']
    pending_transfer = item['transfer_id']  # Already excludes expired offers.
    partner = actor == item['partner_id'] and item['partner_state'] == 'joined'
    if action == 'review-work':
        if item['note_id'] != data['note_id']:
            raise Problem(*CHANGED)
        if lead or partner or actor == item['note_author_id']:
            raise Problem('not_independent', 'the note author and active claimants cannot review', 403)
        # No lease or revision change: concurrent opinions can address exactly the same note.
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO work_reviews(review_id,work_id,revision,note_id,body_bytes) VALUES (?,?,?,?,?)',
                   (event, ref, item['revision'], item['note_id'], size))
        return ref, dict(work_id=ref, revision=item['revision'], note_id=item['note_id'], review_id=event)
    if action == 'claim-work':
        if item['status'] != 'open':
            raise Problem(*CHANGED)
        item.update(status='claimed', claimant_id=actor)
    elif action == 'accept-transfer':
        if actor != item['successor_id']:
            raise Problem(*CHANGED)
        # Preserve the current status (including blocked) but start an independent lead lease.
        clear_transfer(item)
        item.update(claimant_id=actor, expires_at=None, checkpoint_id=None)
    elif action in ('invite-work', 'cancel-work-invite', 'join-work', 'offer-transfer', 'cancel-transfer'):
        invitation(db, item, actor, action, data, event, now)
    elif not lead and not partner:
        raise Problem(*CHANGED)

    if action in ('claim-work', 'renew-work', 'accept-transfer'):
        if partner:
            until = min(deadline_after(item['partner_until'], data['duration_seconds']), item['expires_at'])
            if until == item['partner_until']:
                raise Problem('invalid_duration', 'partner lease already reaches the lead deadline')
            item['partner_until'] = until
        else:
            expires = deadline_after(item['expires_at'] or now, data['duration_seconds'])
            if expires > deadline_after(now, MAX_LEASE):
                raise Problem('invalid_duration', 'remaining lease cannot exceed seven days')
            item['expires_at'] = expires
    elif action == 'return-work':
        if lead:
            end_lease(item)
        else:
            clear_partner(item)
    elif action == 'checkpoint-work':
        if not lead:
            raise Problem(*CHANGED)
        size = originals.save(db, event, data['body'])
        db.execute('INSERT INTO work_checkpoints(checkpoint_id,work_id,revision,body_bytes) VALUES (?,?,?,?)',
                   (event, ref, item['revision'] + 1, size))
        item['checkpoint_id'] = event
    elif action == 'work-dependency':
        if not lead:
            raise Problem(*CHANGED)
        change_dependency(db, item, data)
    elif action == 'update-work':
        kind = data['kind']
        if kind not in ('progress', 'blocked', 'done'):
            raise Problem('invalid_fields', 'choose progress, blocked or done')
        item['status'] = 'claimed' if kind == 'progress' else kind
        if kind == 'done':
            if not lead:
                raise Problem(*CHANGED)
            if any(p['status'] != 'done' for p in prerequisites(db, item, now)):
                raise Problem('unfinished_prerequisites', 'check work-item for unfinished prerequisites', 409)
            end_lease(item, 'done')
        db.execute('DELETE FROM originals WHERE event_id=?', (item['note_id'],))
        item.update(note_id=event, note_bytes=originals.save(db, event, data['body']),
                    note_kind=kind, noted_at=now, note_author_id=actor)

    if action in ('claim-work', 'accept-transfer', 'work-dependency'):
        pending = any(p['status'] != 'done' for p in prerequisites(db, item, now))
        item['wait_id'] = event if pending else None

    if pending_transfer and not item['transfer_id']:
        if lead:  # Withdrawn, returned or completed by the sender, not a reply.
            db.execute('DELETE FROM transfer_results WHERE transfer_id=?', (pending_transfer,))
        else:
            outcome = 'accepted' if action == 'accept-transfer' else 'declined'
            db.execute('UPDATE transfer_results SET outcome=?,result_at=? WHERE transfer_id=?',
                       (DECISION.index(outcome), now, pending_transfer))

    item['revision'] += 1
    db.execute('''UPDATE space_work SET status=:status,revision=:revision,claimant_id=:claimant_id,
                  partner_id=:partner_id,partner_state=:partner_state,partner_until=:partner_until,
                  checkpoint_id=:checkpoint_id,successor_id=:successor_id,transfer_until=:transfer_until,
                  wait_id=:wait_id,transfer_id=:transfer_id,snoozed_until=:snoozed_until,
                  expires_at=:expires_at,note_bytes=:note_bytes,note_kind=:note_kind,note_author_id=:note_author_id,
                  note_id=:note_id,noted_at=:noted_at WHERE work_id=:work_id''',
               item | dict(status=WORK.index(item['status']),
                           partner_state=PARTNER.index(item['partner_state']) if item['partner_state'] else None,
                           note_kind=NOTE.index(item['note_kind']) if item['note_kind'] else None))
    result = {k: item[k] for k in ('space_id', 'work_id', 'revision', 'status', 'expires_at')}
    if action == 'checkpoint-work':
        result['checkpoint_id'] = event
    if action == 'offer-transfer':
        result['transfer_until'] = item['transfer_until']
    if item['partner_until']:
        result.update(partner_state=item['partner_state'], partner_until=item['partner_until'])
    return ref, result
