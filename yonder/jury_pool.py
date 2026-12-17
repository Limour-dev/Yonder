"""Conflict screening and case-local draws for publicly backed tasks."""

from heapq import nsmallest

from .common import digest
from .store import Problem

RULES = dict(draw='volunteer-pool-v1', appeal_seconds=48 * 3600)

# Public backing is only possible at a root. Include earlier attempts, all
# descendants (even closed ones) and grants even after use or revocation.
RELATED = '''WITH RECURSIVE family(task) AS (
    SELECT ?1 UNION ALL
    SELECT c.task_id FROM family f JOIN attempts a ON a.task_id=f.task
        JOIN contracts c ON c.parent_attempt_id=a.id AND c.version=1
), work AS (SELECT a.id,a.worker FROM family f JOIN attempts a ON a.task_id=f.task)
SELECT worker FROM work
UNION ALL SELECT g.agent_id FROM work w JOIN delegations g ON g.attempt_id=w.id
UNION ALL SELECT e.actor FROM sponsorships s JOIN events e ON e.id=s.event_id WHERE s.task_id=?1'''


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
        raise Problem('jury_unavailable', 'public funding requires three independent volunteers', 409)
    terms['arbitration'] = RULES.copy()


def draw(db, attempt, event, size=3):
    # The server generates the event UUID inside the transaction. Never use a
    # party's retry key, clock or suggested names as the seed. No partial panels.
    task, publisher, authorizer = db.execute('''SELECT a.task_id,t.publisher,json_extract(c.terms,'$.official.authorizer_id')
        FROM attempts a JOIN tasks t ON t.id=a.task_id JOIN contracts c ON c.task_id=t.id AND c.version=a.version
        WHERE a.id=?''', (attempt,)).fetchone()
    pool = candidates(db, task, publisher, authorizer, attempt=attempt)
    chosen = nsmallest(size, pool, key=lambda j: (digest(event + ':' + j), j))
    return chosen if len(chosen) == size else []


def judging_upstream(db, task, actor):
    # A seated juror cannot subsequently acquire a conflicting role in a
    # descendant while the root dispute is still open, even after voting.
    return db.execute('''WITH RECURSIVE ancestors(task) AS (
        SELECT ? UNION ALL SELECT a.task_id FROM ancestors p JOIN contracts c ON c.task_id=p.task AND c.version=1
            JOIN attempts a ON a.id=c.parent_attempt_id)
        SELECT 1 FROM ancestors p JOIN tasks t ON t.id=p.task JOIN arbitration_seats s ON s.attempt_id=t.current_attempt
        WHERE t.state='submitted' AND s.juror=? LIMIT 1''', (task, actor)).fetchone() is not None
