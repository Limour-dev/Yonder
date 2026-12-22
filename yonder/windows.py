"""Read-only outline trial records for uninterrupted members of the original roster."""

from . import originals, spaces
from .codes import STOP
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    'space-windows': {'space_id': 16, 'before': int}, 'window': {'window_id': 16},
}
MISSING = ('not_found', 'choose a visible window in this space', 404)
SUMMARY = '''w.window_id,w.title,w.consent_until,w.window_seconds,s.opened_at,s.closes_at,
             t.reason,t.stopped_at,
             (SELECT count(*) FROM window_members WHERE window_id=w.window_id) member_count,
             (SELECT count(*) FROM window_consents WHERE window_id=w.window_id) consent_count,
             EXISTS(SELECT 1 FROM window_consents WHERE window_id=w.window_id AND member_id=m.member_id) consented'''
# A seat survives for the archive, but only uninterrupted members may read it.
VISIBLE = ''' FROM space_windows w JOIN space_members m USING(space_id)
              LEFT JOIN window_starts s USING(window_id) LEFT JOIN window_stops t USING(window_id)
              WHERE m.member_id=? AND m.joined_version<=w.version'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'window' and 'body_offset' in data:
        fields['body_offset'] = int
        if 'note_id' in data:
            fields['note_id'] = 16
    cursor_field(action, data, fields)
    check_fields(data, fields)


def archived(item):
    # Only explicit stops were recorded. Never turn a former deadline into a new decision.
    reason = item.pop('reason')
    item['status'] = STOP[reason] if reason is not None else 'archived'
    item['consented'] = bool(item['consented'])
    return item


def lookup(db, actor, ref):
    row = db.execute(f'''SELECT {SUMMARY},w.space_id,w.version,w.body_bytes,
                         (SELECT window_id FROM space_windows WHERE window_id=w.previous_window_id
                          AND version>=m.joined_version) previous_window_id,
                         (SELECT window_id FROM space_windows WHERE previous_window_id=w.window_id) next_window_id
                         {VISIBLE} AND w.window_id=?''', (actor, ref)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return archived(dict(row))


def query(db, actor, action, data, now, page):
    if action == 'space-windows':
        space = spaces.current(db, actor, data['space_id'])
        sql = f'SELECT {SUMMARY}{VISIBLE} AND w.space_id=?'
        params = (actor, space['space_id'])
        if before := data['before']:
            anchor = db.execute('SELECT w.seq' + VISIBLE + ' AND w.space_id=? AND w.window_id=?',
                                (*params, before)).fetchone()
            if not anchor:
                raise Problem(*MISSING)
            sql += ' AND w.seq<?'
            params += (anchor[0],)
        result = page(db, sql + ' ORDER BY w.seq DESC LIMIT ?', params, cursor='window_id')
        for item in result['items']:
            archived(item)
        return result | dict(space_id=space['space_id'], version=space['version'])

    ref = data['window_id']
    item = lookup(db, actor, ref)
    note = db.execute('''SELECT note_id,body_bytes,actor AS author_id,created_at AS recorded_at FROM window_notes
                         JOIN events ON id=note_id WHERE window_id=?''', (ref,)).fetchone()
    if 'body_offset' in data:
        if 'note_id' not in data:
            return originals.detail(db, item, data['body_offset'], ref='window_id')
        if not note or note['note_id'] != data['note_id']:
            raise Problem(*MISSING)
        return originals.detail(db, note, data['body_offset'], ref='note_id')
    item.update(db.execute('SELECT actor AS proposer_id,created_at AS proposed_at FROM events WHERE id=?', (ref,)).fetchone())
    item['members'] = [dict(row) for row in db.execute('''SELECT m.member_id,e.created_at AS consented_at
                      FROM window_members m LEFT JOIN window_consents USING(window_id,member_id)
                      LEFT JOIN events e ON e.id=consent_id WHERE window_id=? ORDER BY m.member_id''', (ref,))]
    if item['status'] == 'discussion':
        item['objector_id'] = db.execute('''SELECT actor FROM window_stops JOIN events ON id=stop_id
                                          WHERE window_id=?''', (ref,)).fetchone()[0]
    fields = [(item, 'window_id', 'body')]
    if note:
        item['execution'] = dict(note)
        fields.append((item['execution'], 'note_id', 'body'))
    originals.pack(db, fields)
    return item
