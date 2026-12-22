"""Space-local experiment journal. A review adds evidence, never a verdict."""

from . import originals, spaces
from .codes import label
from .common import BASES, EXPERIMENT_FOCUS, FINDINGS
from .parameters import PAGE_SIZE, check_fields, cursor_field
from .store import Problem

TARGET = {'space_id': 16, 'experiment_id': 16}
SHARE = {'version': int, 'share_with_future': bool, 'body': originals.validate}
FIELDS = {
    'experiments': {'space_id': 16, 'before': int},
    'experiment': TARGET,
    'experiment-reviews': {**TARGET, 'before': int},
    'record-experiment': {'space_id': 16, **SHARE},
    'review-experiment': {**TARGET, **SHARE, 'finding': 16, 'basis': 10},
}
MISSING = ('not_found', 'refresh experiments in this space', 404)
BYLINE = 'e.actor AS author_id,e.created_at AS recorded_at'
FLAGS = '''EXISTS (SELECT 1 FROM experiment_reviews r WHERE r.experiment_id=x.experiment_id) AS has_reviews,
           EXISTS (SELECT 1 FROM experiment_reviews r WHERE r.experiment_id=x.experiment_id
                   AND r.finding=1) AS has_counterexample'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('experiments', 'record-experiment') and 'work_id' in data:
        fields['work_id'] = 16
    if action == 'record-experiment' and 'failed_attempts' in data:
        fields['failed_attempts'] = bool
    if action == 'experiment' and 'body_offset' in data:
        fields['body_offset'] = int
    if action == 'experiment-reviews' and 'body_offset' in data:
        return check_fields(data, {**TARGET, 'review_id': 16, 'body_offset': int})
    if action == 'experiments':
        if 'negative' in data:
            fields['negative'] = bool
        if 'focus' in data:
            if data['focus'] not in EXPERIMENT_FOCUS:
                raise Problem('invalid_fields', 'choose ' + ', '.join(EXPERIMENT_FOCUS))
            fields['focus'] = 16
        if 'keyword' in data:
            fields['keyword'] = None
    cursor_field(action, data, fields)
    check_fields(data, fields)


def check_work(db, data):
    # Membership is checked by the caller. A link is to the question, not a lease or revision.
    if 'work_id' in data and not db.execute('SELECT 1 FROM space_work WHERE space_id=? AND work_id=?',
                                            (data['space_id'], data['work_id'])).fetchone():
        raise Problem(*MISSING)


def original(db, data):
    row = db.execute(f'''SELECT x.experiment_id,x.work_id,{BYLINE},{FLAGS},x.failed_attempts,x.body_bytes
                         FROM experiments x JOIN events e ON e.id=x.experiment_id
                         WHERE x.space_id=? AND x.experiment_id=?''',
                     (data['space_id'], data['experiment_id'])).fetchone()
    if not row:
        raise Problem(*MISSING)
    return dict(row)


def mutate(db, actor, action, data, event, now):
    ref = data['space_id']
    if spaces.current(db, actor, ref)['version'] != data['version']:
        raise Problem(*spaces.CHANGED)
    if action == 'record-experiment':
        check_work(db, data)
        db.execute('''INSERT INTO experiments(experiment_id,space_id,work_id,failed_attempts,body_bytes)
                      VALUES (?,?,?,?,?)''', (event, ref, data.get('work_id'), data.get('failed_attempts', False),
                                              originals.save(db, event, data['body'])))
        return ref, dict(space_id=ref, experiment_id=event)

    if actor == original(db, data)['author_id']:
        raise Problem('forbidden', 'another member must review this experiment', 403)
    if data['finding'] not in FINDINGS or data['basis'] not in BASES:
        raise Problem('invalid_fields', 'check finding and basis in review-experiment')
    db.execute('''INSERT INTO experiment_reviews(review_id,experiment_id,finding,basis,body_bytes)
                  VALUES (?,?,?,?,?)''', (event, data['experiment_id'], FINDINGS.index(data['finding']),
                                          BASES.index(data['basis']), originals.save(db, event, data['body'])))
    return ref, dict(space_id=ref, experiment_id=data['experiment_id'], review_id=event)


def excerpt(db, experiment, keyword):
    hit = originals.find(db, experiment, keyword, excerpt='body')
    if hit is not None:
        return hit
    for review, in db.execute('SELECT review_id FROM experiment_reviews WHERE experiment_id=? ORDER BY seq DESC',
                              (experiment,)):
        hit = originals.find(db, review, keyword, excerpt='body')
        if hit is not None:
            return hit | dict(matched_review_id=review)


def query(db, actor, action, data, now, page):
    ref = data['space_id']
    result = dict(space_id=ref, version=spaces.current(db, actor, ref)['version'])
    if action == 'experiment':
        return result | originals.detail(db, original(db, data), data.get('body_offset'), ref='experiment_id')
    if action == 'experiment-reviews':
        parent = original(db, data)['experiment_id']
        if 'body_offset' in data:
            row = db.execute('SELECT review_id,body_bytes FROM experiment_reviews WHERE experiment_id=? AND review_id=?',
                             (parent, data['review_id'])).fetchone()
            if not row:
                raise Problem(*MISSING)
            return originals.detail(db, row, data['body_offset'], ref='review_id')
        sql = f'''SELECT r.review_id,{BYLINE},{label('r.finding', FINDINGS)} finding,
                         {label('r.basis', BASES)} basis,r.body_bytes
                  FROM experiment_reviews r JOIN events e ON e.id=r.review_id WHERE r.experiment_id=?'''
        params = (parent,)
        if before := data['before']:
            anchor = db.execute('SELECT seq FROM experiment_reviews WHERE experiment_id=? AND review_id=?',
                                (parent, before)).fetchone()
            if not anchor:
                raise Problem(*MISSING)
            sql += ' AND r.seq<?'
            params += (anchor[0],)
        result['experiment_id'] = parent
        result.update(page(db, sql + ' ORDER BY r.seq DESC LIMIT ?', params, cursor='review_id'))
        originals.fill(db, result['items'], ref='review_id')
        return result

    check_work(db, data)
    focus = data.get('focus')
    if focus:
        result['focus'] = focus
    changes = focus in ('reviews', 'counterexamples')
    columns = joins = ''
    if changes:
        # Pick one event per visible experiment before paging. A later reproduction
        # must not move an older counterexample up the counterexamples list.
        finding = ' AND r.finding=1' if focus == 'counterexamples' else ''
        columns = f''',latest.review_id,{label('latest.finding', FINDINGS)} finding,{label('latest.basis', BASES)} basis,
                      v.actor AS reviewer_id,v.created_at AS reviewed_at'''
        joins = f'''JOIN experiment_reviews latest ON latest.seq=(
                        SELECT r.seq FROM experiment_reviews r WHERE r.experiment_id=x.experiment_id{finding}
                        ORDER BY r.seq DESC LIMIT 1)
                    JOIN events v ON v.id=latest.review_id'''
    sql = f'''SELECT x.experiment_id,{BYLINE},{FLAGS},x.failed_attempts{columns}
              FROM experiments x JOIN events e ON e.id=x.experiment_id {joins} WHERE x.space_id=?'''
    params = (ref,)
    if work := data.get('work_id'):
        result['work_id'] = work
        sql += ' AND x.work_id=?'
        params += (work,)
    if data.get('negative'):
        sql += ' AND (x.failed_attempts OR has_counterexample)'
    if focus == 'needs-firsthand':
        sql += """ AND NOT EXISTS (SELECT 1 FROM experiment_reviews r
                                   WHERE r.experiment_id=x.experiment_id AND r.basis=0)"""
    order, cursor = ('latest.seq', 'review_id') if changes else ('x.seq', 'experiment_id')
    if before := data['before']:
        # Resolve the immutable event, even if this experiment was reviewed again.
        if changes:
            lookup = f'''SELECT r.seq FROM experiment_reviews r JOIN experiments x USING(experiment_id)
                         WHERE x.space_id=? AND r.review_id=?{finding}'''
        else:
            lookup = 'SELECT x.seq FROM experiments x WHERE x.space_id=? AND x.experiment_id=?'
        if work:
            lookup += ' AND x.work_id=?'
        anchor = db.execute(lookup, (ref, before, work) if work else (ref, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += f' AND {order}<?'
        params += (anchor[0],)
    items = []
    for row in db.execute(sql + f' ORDER BY {order} DESC', params):
        hit = excerpt(db, row['experiment_id'], data.get('keyword', ''))
        if hit is None:
            continue
        if len(items) == PAGE_SIZE:
            return result | dict(items=items, next_before=items[-1][cursor])
        items.append(dict(row) | hit)
    return result | dict(items=items, next_before=None)
