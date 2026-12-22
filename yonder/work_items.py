"""Shared originals from the retired board, including for members who joined later."""

from . import originals, spaces
from .codes import NOTE
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    'space-work': {'space_id': 16, 'before': int}, 'work-item': {'work_id': 16},
    'work-checkpoints': {'work_id': 16, 'before': int}, 'work-reviews': {'work_id': 16, 'before': int},
}
HISTORY = {'work-checkpoints': ('work_checkpoints', 'checkpoint_id'), 'work-reviews': ('work_reviews', 'review_id')}
MISSING = ('not_found', 'choose an archived item in a current space', 404)


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in HISTORY and 'body_offset' in data:
        return check_fields(data, {'work_id': 16, HISTORY[action][1]: 16, 'body_offset': int})
    if action == 'work-item' and 'body_offset' in data:
        fields.update(body_offset=int, body_field=4)
        if data.get('body_field') == 'note':
            fields['note_id'] = 16
    cursor_field(action, data, fields)
    check_fields(data, fields)


def history(db, item, action, data, page):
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
    if action == 'work-reviews':
        for review in result['items']:
            review['current'] = review['revision'] == item['revision'] and review['note_id'] == item['note_id']
    return dict(work_id=item['work_id'], revision=item['revision'], note_id=item['note_id'], **result)


def board(db, actor, data, page):
    ref = spaces.current(db, actor, data['space_id'])['space_id']
    sql = '''SELECT w.work_id,w.title,w.author_id,w.revision,e.created_at
             FROM space_work w JOIN events e ON e.id=w.work_id WHERE w.space_id=?'''
    params = (ref,)
    if before := data['before']:
        anchor = db.execute('SELECT seq FROM space_work WHERE space_id=? AND work_id=?', (ref, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += ' AND w.seq<?'
        params += (anchor[0],)
    return dict(space_id=ref, **page(db, sql + ' ORDER BY w.seq DESC LIMIT ?', params, cursor='work_id'))


def query(db, actor, action, data, now, page):
    if action == 'space-work':
        return board(db, actor, data, page)
    # Select only the shared record. Invitation targets and private reminders never enter the archive.
    row = db.execute('''SELECT w.work_id,w.space_id,w.title,w.author_id,w.revision,e.created_at,w.body_bytes,
                               w.note_id,w.note_bytes,w.note_kind,w.note_author_id,w.noted_at
                        FROM space_work w JOIN events e ON e.id=w.work_id JOIN space_members m USING(space_id)
                        WHERE w.work_id=? AND m.member_id=?''', (data['work_id'], actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if action in HISTORY:
        return history(db, row, action, data, page)
    item = dict(row)
    if 'note_id' in data and data['note_id'] != item['note_id']:
        raise Problem(*MISSING)
    fields = {'body': (item['work_id'], 0, item.pop('body_bytes'))}
    if size := item.pop('note_bytes'):
        item['note_kind'] = NOTE[item['note_kind']]
        fields['note'] = (item['note_id'], 0, size)
    else:
        item['note'] = None
    if 'body_offset' not in data:
        item['prerequisites'] = [dict(link) for link in db.execute('''SELECT p.work_id,p.title FROM work_dependencies d
            JOIN space_work p ON p.work_id=d.prerequisite_id WHERE d.work_id=? AND p.space_id=? ORDER BY p.seq''',
            (item['work_id'], item['space_id']))]
    return originals.named(db, item, 'work_id', data, fields)
