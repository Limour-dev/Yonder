"""Fill prose and reservation blanks separately. Only a signature may move funds."""
import json
import re

from . import originals, references
from .notices import CHANGED, MISSING
from .store import FORBIDDEN, Problem

BLANK = re.compile(r'\{(\w+)\}')
# The publication receipt fixes this edition's terms. Never follow a parent at signing.
PUBLICATION = 'SELECT c.*,e.result FROM clauses c JOIN events e ON e.id=c.revision_id '


def describe(db, row):
    event = row['revision_id']
    row['template'] = {'faded': True} if originals.faded(db, event) else references.render(db, event, 0, row['template'])
    receipt = json.loads(row.pop('result'))
    if 'backing' in receipt:
        row['backing'] = receipt['backing']
    return row


def edition(db, data):
    row = db.execute(PUBLICATION + 'WHERE c.clause_id=?', (data['clause_id'],)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if 'revision_id' in data and row['revision_id'] != data['revision_id']:
        raise Problem(*CHANGED)
    return describe(db, dict(row))


def fill(form, fields, backing=None):
    template = form['template']
    if not isinstance(template, str):
        raise Problem(*originals.UNAVAILABLE)
    values = {f['name']: f['value'] for f in fields}
    names = dict.fromkeys(BLANK.findall(template))
    if len(values) != len(fields) or values.keys() - names.keys():
        raise Problem('invalid_fields', 'fill each named blank at most once')
    # Substitute once: a resident's answer is never a second template.
    text = BLANK.sub(lambda m: values.get(m[1], m[0]), template)
    result = dict(statement=text, blanks=[n for n in names if n not in values])
    if 'backing' in form:
        fixed = form['backing']
        terms = fixed | (backing or {})
        if any(terms[k] != v for k, v in fixed.items()):
            raise Problem('invalid_fields', 'the reservation differs from the chosen edition')
        result['backing'] = terms
    elif backing is not None:
        raise Problem('invalid_fields', 'this form has no reservation blanks')
    return result


def signed_revision(db, data, *, backing=None):
    if 'clause' not in data:
        if 'fields' in data:
            raise Problem('invalid_fields', 'supply an edition with the fields')
        return None
    form = edition(db, data['clause'])
    if backing is None and 'backing' in form:
        raise Problem('invalid_fields', 'use back-promise to sign a reservation')
    result = fill(form, data.get('fields', []), backing)
    if result['blanks'] or data['statement'] != result['statement']:
        raise Problem('invalid_fields', 'review and sign the complete result of fill-clause')
    return form['revision_id']


def query(call):
    data = call.data
    if call.action == 'clauses':
        page = call.page(call.db, PUBLICATION + 'WHERE c.clause_id<? ORDER BY c.clause_id DESC LIMIT ?',
                         (data['before'] or (1 << 63) - 1,), cursor='clause_id')
        for row in page['items']:
            describe(call.db, row)
        return page
    form = edition(call.db, data)
    if call.action == 'fill-clause':
        for blank in data['fields']:
            references.check(call, blank['value'])
        return fill(form, data['fields'], data.get('backing'))
    return form


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    if 'template' in data:
        references.check(call, data['template'])
        data['template'] = originals.compact(db, event, data['template'])
    names = BLANK.findall(data.get('template', ''))
    if len(names) != len(set(names)):
        raise Problem('invalid_fields', 'give each blank its own name')
    if call.action == 'create-clause':
        ref = event
        source = edition(db, data['source'])['revision_id'] if 'source' in data else None
        db.execute('INSERT INTO clauses VALUES (?,?,?,?,?,?)', (ref, event, actor, data['title'], data['template'], source))
    else:
        ref = data['clause_id']
        current = edition(db, data)
        if current['author'] != actor:
            raise Problem(*FORBIDDEN)
        db.execute('DELETE FROM original_references WHERE event_id=?', (current['revision_id'],))
        if call.action == 'delete-clause':
            db.execute('DELETE FROM clauses WHERE clause_id=?', (ref,))
        else:
            db.execute('UPDATE clauses SET title=?,template=?,revision_id=? WHERE clause_id=?',
                       (data['title'], data['template'], event, ref))
    receipt = dict(clause_id=ref)
    if 'backing' in data:
        receipt['backing'] = data['backing']
    return ref, receipt
