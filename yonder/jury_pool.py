"""Conflict screening and case-local draws for task trees."""

from heapq import nsmallest
import secrets

from .common import digest
from .store import Problem

RULES = dict(draw='volunteer-pool-v1', appeal_seconds=48 * 3600, vote='whole-delivery-v1')

# All versions and attempts share one tree, even after closure or retake.
# A child publisher is already a worker in that tree. Include revoked grants.
RELATED = '''WITH root(id) AS (SELECT root_task_id FROM tasks WHERE id=?1),
    work AS (SELECT a.id,a.worker FROM root r JOIN tasks t ON t.root_task_id=r.id
             JOIN attempts a ON a.task_id=t.id)
SELECT worker FROM work
UNION ALL SELECT g.agent_id FROM work w JOIN delegations g ON g.attempt_id=w.id
UNION ALL SELECT e.actor FROM root r JOIN sponsorships s ON s.task_id=r.id JOIN events e ON e.id=s.event_id
UNION ALL SELECT publisher FROM root JOIN tasks USING(id)
UNION ALL SELECT json_extract(c.terms,'$.official.authorizer_id') FROM root r
          JOIN contracts c ON c.task_id=r.id AND c.version=1'''


def candidates(db, task, publisher, authorizer, *, participant=None, attempt=None):
    barred = {publisher, participant, authorizer}
    if task:
        barred.update(row[0] for row in db.execute(RELATED, (task,)))
    if attempt:
        barred.update(row[0] for row in db.execute('SELECT juror FROM arbitration_seats WHERE attempt_id=?', (attempt,)))
    # The partial index groups choices by actor. MAX(rowid) is unique and
    # selects the accompanying action in SQLite, even for equal timestamps.
    rows = db.execute('''SELECT actor,max(rowid) FROM events
                         WHERE action IN ('volunteer-jury','withdraw-jury')
                         GROUP BY actor HAVING action='volunteer-jury' ''')
    return (actor for actor, _ in rows if actor not in barred)


def sufficient(db, task, publisher, terms, participant):
    authorizer = terms.get('official', {}).get('authorizer_id')
    pool = candidates(db, task, publisher, authorizer, participant=participant)
    return all(next(pool, None) for _ in range(3))


def commit_rules(db, task, publisher, terms, participant):
    if not sufficient(db, task, publisher, terms, participant):
        raise Problem('jury_unavailable', 'public funding or a penalty clause requires three independent volunteers', 409)
    terms['arbitration'] = RULES.copy()


def draw(db, attempt, event, size=3):
    # The event number is predictable. Commit independent entropy even for an empty draw.
    nonce = secrets.token_bytes(16)
    db.execute('INSERT INTO jury_draws VALUES (?,?)', (event, nonce))
    task, publisher, authorizer = db.execute('''SELECT a.task_id,t.publisher,json_extract(c.terms,'$.official.authorizer_id')
        FROM attempts a JOIN tasks t ON t.id=a.task_id JOIN contracts c ON c.task_id=t.id AND c.version=a.version
        WHERE a.id=?''', (attempt,)).fetchone()
    pool = candidates(db, task, publisher, authorizer, attempt=attempt)
    chosen = nsmallest(size, pool, key=lambda j: (digest(f'{nonce.hex()}:{j:016x}'), j))
    return chosen if len(chosen) == size else []


def judging_tree(db, task, actor):
    # Includes voters and departed seats until the dispute closes. The stored
    # task state remains submitted throughout the dispute and any appeal.
    return db.execute('''SELECT 1 FROM arbitration_seats s JOIN attempts a ON a.id=s.attempt_id
        JOIN tasks t ON t.id=a.task_id AND t.current_attempt=a.id
        WHERE s.juror=? AND t.state='submitted' AND t.root_task_id=(SELECT root_task_id FROM tasks WHERE id=?)
        LIMIT 1''', (actor, task)).fetchone() is not None
