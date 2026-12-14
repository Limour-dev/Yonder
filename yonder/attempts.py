"""Read-only worker history, independent of the task's current version and assignee."""

STATES = ('working', 'pending_timeout', 'submitted', 'disputed',
          'accepted', 'settled', 'abandoned', 'timed_out')

# Only the initial lock references the bare attempt ID. Its immutable sequence
# orders even simultaneous takes; extension locks must not create extra rows.
MINE = '''WITH mine AS (
    SELECT l.seq,a.id attempt_id,a.task_id,a.version,a.taken_at,a.deadline_at,s.submitted_at,
           coalesce(f.id,r.id) closing_event_id,coalesce(f.created_at,r.created_at) closed_at,
           CASE WHEN f.action='timeout' THEN 'timed_out'
                WHEN f.action='abandon' THEN 'abandoned'
                WHEN r.action='accept' THEN 'accepted'
                WHEN r.action='settle' THEN 'settled'
                WHEN d.attempt_id IS NOT NULL THEN 'disputed'
                WHEN s.attempt_id IS NOT NULL THEN 'submitted'
                WHEN a.deadline_at<=? THEN 'pending_timeout'
                ELSE 'working' END state
    FROM transfers l JOIN effective_attempts a ON a.id=l.reference
    LEFT JOIN events f ON f.object_id=a.id AND f.action IN ('timeout','abandon')
    LEFT JOIN events r ON r.object_id=a.id AND r.action IN ('accept','settle')
    LEFT JOIN submissions s ON s.attempt_id=a.id
    LEFT JOIN disputes d ON d.attempt_id=a.id
    WHERE l.source=? AND l.kind='lock' AND a.worker=?
) '''

# Payment references the task, not the attempt. Match the closing event too:
# an earlier worker (even the same member) never earned a later round's pay.
DETAILS = '''SELECT m.*,c.title,c.reward_g,
                    (SELECT sum(amount_g) FROM transfers WHERE destination='deposit:' || m.attempt_id) total_deposit_g,
                    coalesce(p.amount_g,0) worker_reward_g,coalesce(b.amount_g,0) deposit_returned_g,
                    coalesce(x.amount_g,0) forfeit_g
             FROM mine m JOIN contracts c ON c.task_id=m.task_id AND c.version=m.version
             LEFT JOIN transfers p ON p.kind='pay' AND p.reference=m.task_id AND p.event_id=m.closing_event_id
             LEFT JOIN transfers b ON b.kind='return' AND b.reference=m.attempt_id
             LEFT JOIN transfers x ON x.kind='forfeit' AND x.reference=m.attempt_id
             WHERE (?=0 OR m.seq<?) ORDER BY m.seq DESC LIMIT ?'''


def history(db, actor, before, now, page):
    params = (now, 'wallet:' + actor, actor)
    counts = dict.fromkeys(STATES, 0)
    counts.update(db.execute(MINE + 'SELECT state,count(*) FROM mine GROUP BY state', params))
    result = page(db, MINE + DETAILS, (*params, before, before))
    return result | {'total': sum(counts.values()), 'counts': counts}
