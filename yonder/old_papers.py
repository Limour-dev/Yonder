"""Read-only access to private originals from retired two-party exchanges."""

from . import originals
from .codes import DECISION, REVIEW, label
from .parameters import check_fields, cursor_field
from .store import Problem

FIELDS = {'old-papers': {'before': int}, 'old-paper': {'paper_id': 16}}
MISSING = ('not_found', 'check the ID in old-papers', 404)

# Both kinds use the opening event as their globally unique ID. A list never
# discloses any text, source, acknowledgement or private reminder.
VISIBLE = '''SELECT request_id paper_id,'review' kind,requester_id author_id,recipient_id,opened_at
             FROM review_requests WHERE requester_id=? OR recipient_id=?
             UNION ALL
             SELECT handoff_id,'handoff',author_id,recipient_id,opened_at
             FROM handoffs WHERE author_id=? OR recipient_id=?'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'old-paper' and 'body_offset' in data:
        fields.update(body_offset=int, body_field=6)
    cursor_field(action, data, fields)
    check_fields(data, fields)


def review(db, item):
    ref = item['paper_id']
    row = db.execute(f'''SELECT r.message_id,r.body_bytes,r.respond_by,a.accepted_at,e.ended_at,
                                {label('e.outcome', REVIEW)} outcome,e.event_id,e.body_bytes report_bytes
                         FROM review_requests r LEFT JOIN review_acceptances a USING(request_id)
                         LEFT JOIN review_endings e USING(request_id) WHERE r.request_id=?''', (ref,)).fetchone()
    item.update(message_id=row['message_id'], respond_by=row['respond_by'], accepted_at=row['accepted_at'],
                ended_at=row['ended_at'], outcome=row['outcome'])
    fields = {'body': (ref, 0, row['body_bytes'])}
    if row['report_bytes']:
        fields['report'] = (row['event_id'], 0, row['report_bytes'])
    return fields


def handoff(db, item, actor, now):
    ref = item['paper_id']
    row = db.execute(f'''SELECT h.expires_at,h.attempt_id,h.cover_bytes,h.body_bytes,d.decided_at,
                                {label('d.decision', DECISION)} decision
                         FROM handoffs h LEFT JOIN handoff_decisions d USING(handoff_id)
                         WHERE h.handoff_id=?''', (ref,)).fetchone()
    item.update(expires_at=row['expires_at'], decision=row['decision'], decided_at=row['decided_at'])
    # Recheck the original deadline even for the author, including on every chunk.
    if now >= row['expires_at'] or row['decision'] not in (None, 'accepted'):
        return {}
    cover = row['cover_bytes']
    fields = {'cover': (ref, 0, cover)} if cover else {}
    if actor == item['author_id'] or row['decision'] == 'accepted':
        fields['body'] = (ref, cover, cover + row['body_bytes'])
        item['attempt_id'] = row['attempt_id']
    return fields


def query(db, actor, action, data, now, page):
    sql = f'SELECT * FROM ({VISIBLE})'
    params = (actor,) * 4
    ref = data.get('paper_id') or data.get('before')
    if ref:
        row = db.execute(sql + ' WHERE paper_id=?', params + (ref,)).fetchone()
        if not row:
            raise Problem(*MISSING)
        if action == 'old-paper':
            item = dict(row)
            fields = review(db, item) if item['kind'] == 'review' else handoff(db, item, actor, now)
            return originals.named(db, item, 'paper_id', data, fields)
        sql += ' WHERE (opened_at,paper_id)<(?,?)'
        params += (row['opened_at'], ref)
    return page(db, sql + ' ORDER BY opened_at DESC,paper_id DESC LIMIT ?', params, cursor='paper_id')
