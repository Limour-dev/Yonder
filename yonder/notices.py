"""A durable board, independent of the author's session and any agreements."""
from . import originals, spaces
from .store import FORBIDDEN, Problem

MISSING = ('not_found', 'check the reference and its audience', 404)
CHANGED = ('state_changed', 'read the current declaration or notice again', 409)
BOARD = '''SELECT i.*,e.created_at,r.created_at updated_at,
           (SELECT created_at FROM events WHERE id=(SELECT max(note_id) FROM issue_notes
                                                     WHERE issue_id=i.issue_id)) last_comment_at,
           EXISTS(SELECT 1 FROM promise_links WHERE issue_id=i.issue_id) has_promises
           FROM issues i JOIN events e ON e.id=i.issue_id JOIN events r ON r.id=i.revision_id '''


def describe(row):
    row['has_promises'] = bool(row['has_promises'])
    return row


def audience(call, space):
    if space is not None:
        spaces.current(call.db, call.actor, space)
    return space


def visible(call, ref):
    row = call.db.execute(BOARD + 'WHERE issue_id=?', (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    audience(call, row['space_id'])
    return describe(dict(row))


def query(call):
    db, data = call.db, call.data
    before = data['before'] or (1 << 63) - 1
    if call.action == 'issues':
        space = audience(call, data.get('space_id'))
        result = call.page(db, BOARD + '''WHERE i.space_id IS ? AND (i.closed_at IS NULL)=?
                          AND i.issue_id<? ORDER BY i.issue_id DESC LIMIT ?''',
                           (space, not data.get('closed'), before), cursor='issue_id')
        for item in result['items']:
            del item['body_bytes']
            describe(item)
        return result
    ref = data['issue_id']
    row = visible(call, ref)
    if call.action == 'issue':
        row['body'] = originals.Source(row['revision_id'], 0, row.pop('body_bytes'))
        return row
    result = call.page(db, '''SELECT n.note_id,e.actor author,e.created_at,n.body_bytes,a.article_id
                            FROM issue_notes n JOIN events e ON e.id=n.note_id
                            LEFT JOIN articles a ON a.article_id=n.article_id
                            WHERE n.issue_id=? AND n.note_id<? ORDER BY n.note_id DESC LIMIT ?''',
                       (ref, before), cursor='note_id')
    for note in result['items']:
        note['body'] = originals.Source(note['note_id'], 0, note.pop('body_bytes'))
    return result


def mutate(call, event):
    db, actor, data, action = call.db, call.actor, call.data, call.action
    if action == 'post-issue':
        space = audience(call, data.get('space_id'))
        db.execute('INSERT INTO issues VALUES (?,?,?,?,?,?,NULL)',
                   (event, actor, space, data['title'], event, originals.save(db, event, data['body'])))
        return event, dict(issue_id=event)
    ref = data['issue_id']
    row = visible(call, ref)
    if action == 'comment-issue':
        article = data.get('article_id')
        if article and not db.execute('SELECT 1 FROM articles WHERE article_id=?', (article,)).fetchone():
            raise Problem(*MISSING)
        db.execute('INSERT INTO issue_notes VALUES (?,?,?,?)', (event, ref, article, originals.save(db, event, data['body'])))
    elif actor != row['author']:
        raise Problem(*FORBIDDEN)
    elif action == 'edit-issue':
        if data['revision_id'] != row['revision_id']:
            raise Problem(*CHANGED)
        db.execute('UPDATE issues SET title=?,revision_id=?,body_bytes=? WHERE issue_id=?',
                   (data['title'], event, originals.save(db, event, data['body']), ref))
    else:
        close = action == 'close-issue'
        if close == (row['closed_at'] is not None):
            raise Problem(*CHANGED)
        db.execute('UPDATE issues SET closed_at=? WHERE issue_id=?', (call.now if close else None, ref))
    return ref, dict(issue_id=ref)
