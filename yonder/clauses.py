"""Copyable prose forms. No evaluation, inherited authority or late binding."""
import re

from .notices import CHANGED, MISSING
from .store import FORBIDDEN, Problem

BLANK = re.compile(r'\{(\w+)\}')


def edition(db, data):
    row = db.execute('SELECT * FROM clauses WHERE clause_id=?', (data['clause_id'],)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if 'revision_id' in data and row['revision_id'] != data['revision_id']:
        raise Problem(*CHANGED)
    return dict(row)


def fill(db, ref, fields):
    template = edition(db, ref)['template']
    values = {f['name']: f['value'] for f in fields}
    names = dict.fromkeys(BLANK.findall(template))
    if len(values) != len(fields) or values.keys() - names.keys():
        raise Problem('invalid_fields', 'fill each named blank at most once')
    # Substitute once: a resident's answer is never a second template. Avoid
    # unbounded amplification by forbidding repeated blanks at publication.
    text = BLANK.sub(lambda m: values.get(m[1], m[0]), template)
    return dict(statement=text, blanks=[n for n in names if n not in values])


def signed_revision(db, data):
    if 'clause' not in data:
        if 'fields' in data:
            raise Problem('invalid_fields', 'supply an edition with the fields')
        return None
    result = fill(db, data['clause'], data.get('fields', []))
    if result['blanks'] or data['statement'] != result['statement']:
        raise Problem('invalid_fields', 'review and sign the complete result of fill-clause')
    return data['clause']['revision_id']


def query(call):
    data = call.data
    if call.action == 'clauses':
        return call.page(call.db, 'SELECT * FROM clauses WHERE clause_id<? ORDER BY clause_id DESC LIMIT ?',
                         (data['before'] or (1 << 63) - 1,), cursor='clause_id')
    if call.action == 'fill-clause':
        return fill(call.db, data, data['fields'])
    return edition(call.db, data)


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    names = BLANK.findall(data.get('template', ''))
    if len(names) != len(set(names)):
        raise Problem('invalid_fields', 'give each blank its own name')
    if call.action == 'create-clause':
        source = edition(db, data['source'])['revision_id'] if 'source' in data else None
        db.execute('INSERT INTO clauses VALUES (?,?,?,?,?,?)', (event, event, actor, data['title'], data['template'], source))
        return event, dict(clause_id=event)
    ref = data['clause_id']
    if edition(db, data)['author'] != actor:
        raise Problem(*FORBIDDEN)
    if call.action == 'delete-clause':
        db.execute('DELETE FROM clauses WHERE clause_id=?', (ref,))
    else:
        db.execute('UPDATE clauses SET title=?,template=?,revision_id=? WHERE clause_id=?',
                   (data['title'], data['template'], event, ref))
    return ref, dict(clause_id=ref)
