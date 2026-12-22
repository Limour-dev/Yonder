"""Named opt-in to silence for one reversible outline trial. No automatic execution."""

from . import originals, spaces
from .codes import STOP
from .common import deadline_after
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {
    'open-window': {'space_id': 16, 'version': int, 'title': None, 'body': originals.validate, 'outline_only': bool,
                    'consent_seconds': int, 'window_seconds': int},
    'consent-window': {'window_id': 16, 'accept_silence': bool},
    'object-window': {'window_id': 16},
    'record-window': {'window_id': 16, 'body': originals.validate},
    'space-windows': {'space_id': 16, 'before': int}, 'window': {'window_id': 16},
}
MISSING = ('not_found', 'choose a visible window in this space', 404)
CHANGED = ('window_changed', 'read window again to check status, consents and revisions', 409)
LIVE = ('collecting', 'open')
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
    if action == 'open-window' and 'previous_window_id' in data:
        fields['previous_window_id'] = 16
    if action == 'window' and 'body_offset' in data:
        fields['body_offset'] = int
        if 'note_id' in data:
            fields['note_id'] = 16
    cursor_field(action, data, fields)
    check_fields(data, fields)


def classify(item, now):
    reason = item.pop('reason')
    if reason is not None:
        item['status'] = STOP[reason]
    elif item['closes_at']:
        item['status'] = 'open' if now < item['closes_at'] else 'passed'
    else:
        item['status'] = 'collecting' if now < item['consent_until'] else 'expired'
    item['consented'] = bool(item['consented'])
    return item


def lookup(db, actor, ref, now):
    row = db.execute(f'''SELECT {SUMMARY},w.space_id,w.version,w.body_bytes,
                         (SELECT window_id FROM space_windows WHERE window_id=w.previous_window_id
                          AND version>=m.joined_version) previous_window_id,
                         (SELECT window_id FROM space_windows WHERE previous_window_id=w.window_id) next_window_id
                         {VISIBLE} AND w.window_id=?''', (actor, ref)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return classify(dict(row), now)


def propose(db, actor, data, event, now):
    space, version = data['space_id'], data['version']
    if spaces.current(db, actor, space)['version'] != version:
        raise Problem(*spaces.CHANGED)
    members = spaces.roster(db, space)
    if len(members) < 2:
        raise Problem('invalid_members', 'invite a second participant first')
    previous = data.get('previous_window_id')
    if previous:
        old = lookup(db, actor, previous, now)
        if old['space_id'] != space:
            raise Problem(*MISSING)
        if old['status'] in LIVE or old['next_window_id']:
            raise Problem(*CHANGED)
    until = deadline_after(now, data['consent_seconds'])
    size = originals.save(db, event, data['body'])
    db.execute('''INSERT INTO space_windows(window_id,space_id,version,title,body_bytes,consent_until,window_seconds,
                  previous_window_id) VALUES (?,?,?,?,?,?,?,?)''',
               (event, space, version, data['title'], size, until, data['window_seconds'], previous))
    db.executemany('INSERT INTO window_members VALUES (?,?)', ((event, member) for member in members))
    return event, dict(window_id=event, space_id=space, consent_until=until)


def mutate(db, actor, action, data, event, now):
    if action == 'open-window':
        return propose(db, actor, data, event, now)
    ref = data['window_id']
    item = lookup(db, actor, ref, now)
    result = dict(window_id=ref, space_id=item['space_id'])
    if action == 'record-window':
        if item['status'] != 'passed' or db.execute('SELECT 1 FROM window_notes WHERE window_id=?', (ref,)).fetchone():
            raise Problem(*CHANGED)
        db.execute('INSERT INTO window_notes VALUES (?,?,?)', (ref, event, originals.save(db, event, data['body'])))
    elif action == 'object-window':
        if item['status'] not in LIVE:
            raise Problem(*CHANGED)
        db.execute("INSERT INTO window_stops VALUES (?,?,0,?)", (ref, event, now))
    else:
        if item['status'] != 'collecting' or item['consented']:
            raise Problem(*CHANGED)
        db.execute('INSERT INTO window_consents VALUES (?,?,?)', (ref, actor, event))
        if item['consent_count'] + 1 == item['member_count']:
            # The last signer gets the entire agreed period too.
            result['closes_at'] = deadline_after(now, item['window_seconds'])
            db.execute('INSERT INTO window_starts VALUES (?,?,?)', (ref, now, result['closes_at']))
    return ref, result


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
            classify(item, now)
        return result | dict(space_id=space['space_id'], version=space['version'])

    ref = data['window_id']
    item = lookup(db, actor, ref, now)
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
