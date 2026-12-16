"""Unpaid space board. A revision fences every write, including a new lease by the same member."""

from . import spaces
from .common import deadline_after
from .store import Problem

TARGET = {'work_id': 32, 'revision': int, 'version': int}
FIELDS = {
    'space-work': {'space_id': 32, 'before': int}, 'work-item': {'work_id': 32},
    'open-work': {'space_id': 32, 'version': int, 'title': 120, 'body': 2000, 'share_with_future': bool},
    'claim-work': {**TARGET, 'duration_seconds': int, 'share_with_future': bool},
    'renew-work': {**TARGET, 'duration_seconds': int},
    'return-work': TARGET,
    'update-work': {**TARGET, 'kind': 8, 'body': 1000, 'share_with_future': bool},
}
MAX_LEASE = 7 * 86400  # Trial bound on remaining time, not a limit on voluntary renewals.
MISSING = ('not_found', 'choose a work item in a current space', 404)
CHANGED = ('work_changed', 'refresh work-item and check the revision and lease', 409)


def effective(item, now):
    # Expiry needs neither a scan nor a write on read. Preserve the last note across leases.
    if item['expires_at'] and item['expires_at'] <= now:
        item.update(status='open', claimant_id=None, expires_at=None)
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


def query(db, actor, action, data, now, page):
    if action == 'work-item':
        return detail(db, actor, data['work_id'], now)
    space = spaces.current(db, actor, data['space_id'])
    sql = '''SELECT work_id,title,revision,status,claimant_id,expires_at FROM space_work WHERE space_id=?'''
    params = (space['space_id'],)
    if before := data['before']:
        anchor = db.execute('SELECT seq FROM space_work WHERE space_id=? AND work_id=?', (*params, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += ' AND seq<?'
        params += (anchor[0],)
    result = page(db, sql + ' ORDER BY seq DESC LIMIT ?', params, cursor='work_id')
    for item in result['items']:
        effective(item, now)
    return dict(space_id=space['space_id'], version=space['version'], **result)


def mutate(db, actor, action, data, event, now):
    if action == 'open-work':
        space = spaces.current(db, actor, data['space_id'])
        if space['version'] != data['version']:
            raise Problem(*spaces.CHANGED)
        db.execute('INSERT INTO space_work(work_id,space_id,author_id,title,body) VALUES (?,?,?,?,?)',
                   (event, space['space_id'], actor, data['title'], data['body']))
        return event, dict(space_id=space['space_id'], work_id=event, revision=1, status='open')

    ref = data['work_id']
    item = detail(db, actor, ref, now)
    if item['version'] != data['version']:
        raise Problem(*spaces.CHANGED)
    if item['revision'] != data['revision']:
        raise Problem(*CHANGED)
    if action == 'claim-work':
        if item['status'] != 'open':
            raise Problem(*CHANGED)
        item.update(status='claimed', claimant_id=actor)
    elif item['claimant_id'] != actor:
        raise Problem(*CHANGED)

    if action in ('claim-work', 'renew-work'):
        expires = deadline_after(item['expires_at'] or now, data['duration_seconds'])
        if expires > deadline_after(now, MAX_LEASE):
            raise Problem('invalid_duration', 'remaining lease cannot exceed seven days')
        item['expires_at'] = expires
    elif action == 'return-work':
        item.update(status='open', claimant_id=None, expires_at=None)
    else:
        kind = data['kind']
        if kind not in ('progress', 'blocked', 'done'):
            raise Problem('invalid_fields', 'choose progress, blocked or done')
        item.update(note=data['body'], note_kind=kind, noted_at=now, note_author_id=actor,
                    status='claimed' if kind == 'progress' else kind)
        if kind == 'done':
            item.update(claimant_id=None, expires_at=None)

    item['revision'] += 1
    db.execute('''UPDATE space_work SET status=:status,revision=:revision,claimant_id=:claimant_id,
                  expires_at=:expires_at,note=:note,note_kind=:note_kind,note_author_id=:note_author_id,
                  noted_at=:noted_at WHERE work_id=:work_id''', item)
    return ref, {k: item[k] for k in ('space_id', 'work_id', 'revision', 'status', 'expires_at')}
