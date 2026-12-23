"""Read-only guild reports; never bind a listener or scan for expiry."""

import json

from . import audit, store
from .attempts import inspect_attempt
from .common import epoch_ms, valid_id, hex_id, iso_time
from .opportunities import open_clock_ok, priority_active
from .outages import project, tick
from .store import CONTRACT_RULES, INCOME_POLICY, connect, utc_now
from .transitions import ACTIVE


def check_snapshot(db):
    """Check structure and money on the caller's read snapshot, without exposing raw records."""
    store.check_database(db)
    try:
        return audit.verify(db)
    except audit.AuditError as err:
        raise ValueError(f'ledger audit failed: {err}') from None
    except Exception:
        # SQLite decoding errors and projection exceptions may contain private data.
        raise ValueError('ledger audit could not complete') from None


def checked_ids(ids):
    for identifier in ids:
        if not valid_id(identifier):
            raise ValueError('expected a 16-character lowercase hex ID, not a member key or invitation code')
        yield identifier


def inspect_states(db, query, ids):
    states = {}
    for identifier in checked_ids(ids):
        row = db.execute(query, (int(identifier, 16),)).fetchone()
        states[identifier] = row[0] if row else 'missing'
    return states


def inspect_task(db, task_id, now):
    row = db.execute('''SELECT t.id task_id,t.created_at,t.state,t.version,t.cancellable,t.current_attempt attempt_id,a.deadline_at,
                               c.reward_g,c.terms,coalesce(r.amount_g,0) publisher_refund_g
                        FROM effective_tasks t JOIN contracts c ON c.task_id=t.id AND c.version=t.version
                        LEFT JOIN effective_attempts a ON a.id=t.current_attempt
                        LEFT JOIN transfers r ON r.kind=1 AND r.reference=t.id
                        WHERE t.id=?''', (task_id,)).fetchone()
    if not row:
        return {'state': 'missing'}
    state = row['state']
    if state == 'working' and row['deadline_at'] <= tick(db, now):
        state = 'pending_timeout'
    # Report the window independently of task state. Never export the member filter.
    terms = json.loads(row['terms'])
    if 'priority_declined_at' in terms:
        priority = 'declined'
    elif 'priority_until' in terms:
        priority = 'active' if priority_active(db, terms, now) else 'expired'
    else:
        priority = 'none'
    return dict(state=state, version=row['version'], can_cancel=bool(row['cancellable']) and open_clock_ok(db, row, terms, now),
                attempt_id=row['attempt_id'], reward_g=row['reward_g'], publisher_refund_g=row['publisher_refund_g'],
                priority_state=priority, priority_until=terms.get('priority_until'),
                priority_declined_at=terms.get('priority_declined_at'))


# Confirm outstanding reviews before the startup scan can refer or settle them.
REVIEW_WINDOWS = '''SELECT s.review_until FROM effective_tasks t
                    JOIN submissions s ON s.attempt_id=t.current_attempt
                    WHERE t.base_state=2 AND t.state='submitted' '''
ARBITRATION_TIMERS = '''SELECT initial_until AS deadline FROM pending_releases WHERE initial_until IS NOT NULL
                        UNION ALL SELECT release_at FROM pending_releases'''


def inspect_guild(directory, *, clock=utc_now, credential_ids=(), invite_ids=(), event_ids=(),
                  attempt_ids=(), task_ids=()):
    """Report restart exposure without running the expiry scanner or opening a listener."""
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        identity = db.execute('SELECT node_id,guild_id,contract_rules FROM genesis').fetchone()
        economy = db.execute('''SELECT policy,created_at AS effective_at,public_fund_g,grant_g,daily_g,
                                unclaimed_cap_g,asset_limit_g,gift_threshold_g FROM genesis''').fetchone()
        now = epoch_ms(clock())
        issued = check_snapshot(db)
        due = tick(db, now)
        timers = db.execute(f'''
            SELECT count(*) AS active_count, min(deadline_at) AS earliest_deadline_at,
                   coalesce(sum(deposit_g), 0) AS active_deposit_g,
                   count(*) FILTER (WHERE deadline_at <= :now) AS due_count,
                   coalesce(sum(deposit_g) FILTER (WHERE deadline_at <= :now), 0) AS due_deposit_g
            FROM ({ACTIVE})''', {'now': due}).fetchone()
        report = dict(identity) | {'as_of': now, 'issued_g': issued, 'timers': dict(timers)}
        report['schema_version'] = db.execute('PRAGMA user_version').fetchone()[0]
        report['economy'] = dict(economy)
        report['contract_rules'] = f'settlement-v{CONTRACT_RULES}'
        report['economy']['policy'] = f'income-test-v{INCOME_POLICY}'
        report['waiting_timers'] = dict(db.execute('''
            SELECT count(*) active_count,min(t.open_until) earliest_open_until,coalesce(sum(c.reward_g),0) escrow_g,
                   count(*) FILTER (WHERE t.open_until<=:now) due_count,
                   coalesce(sum(c.reward_g) FILTER (WHERE t.open_until<=:now),0) due_refund_g
            FROM tasks t JOIN contracts c ON t.id=c.task_id AND t.version=c.version WHERE t.state=0 ''',
            {'now': due}).fetchone())
        report['bounty_timers'] = dict(db.execute('''
            SELECT count(*) active_count,coalesce(sum(reward_g),0) escrow_g,
                   min(entry_until) earliest_entry_until,min(review_until) earliest_review_until,
                   count(*) FILTER (WHERE entry_until<=:now) entries_closed_count,
                   count(*) FILTER (WHERE review_until<=:now) due_count,
                   coalesce(sum(reward_g) FILTER (WHERE review_until<=:now),0) due_refund_g
            FROM bounty_timers JOIN bounties USING(bounty_id)''', {'now': due}).fetchone())
        report['reviews'] = dict(db.execute(f'''
            SELECT count(*) active_count,min(review_until) earliest_review_until,
                   count(*) FILTER (WHERE review_until<=?) due_count
            FROM ({REVIEW_WINDOWS})''', (due,)).fetchone())
        report['arbitration_timers'] = dict(db.execute(f'''
            SELECT count(*) active_count,min(deadline) earliest_deadline_at,
                   count(*) FILTER (WHERE deadline<=?) due_count
            FROM ({ARBITRATION_TIMERS})''', (due,)).fetchone())
        if credential_ids:
            report['credential_states'] = inspect_states(db, '''
                SELECT CASE WHEN revoked_at IS NULL THEN 'active' ELSE 'revoked' END
                FROM credentials WHERE id=?''', credential_ids)
        if invite_ids:
            report['invite_states'] = inspect_states(db, 'SELECT state FROM invite_status WHERE invite_id=?', invite_ids)
        if event_ids:
            report['event_states'] = inspect_states(db, "SELECT 'present' FROM events WHERE id=?", event_ids)
        if attempt_ids:
            report['attempt_states'] = {i: inspect_attempt(db, int(i, 16), now) for i in checked_ids(attempt_ids)}
        if task_ids:
            report['task_states'] = {i: inspect_task(db, int(i, 16), now) for i in checked_ids(task_ids)}
        report['outages'] = dict(db.execute('''SELECT count(*) intervals, max(resumed_at) last_resumed_at,
            coalesce(max(cumulative_ms),0) compensated_ms,
            max(coalesce(max(resumed_at),0),coalesce((SELECT max(created_at) FROM events),0),
                (SELECT created_at FROM genesis)) clock_floor FROM outages''').fetchone())
        project(db, report, now)
        report.update(node_id=hex_id(identity['node_id']), guild_id=hex_id(identity['guild_id']), as_of=iso_time(now))
        for group, fields in [('economy', ('effective_at',)), ('outages', ('last_resumed_at', 'clock_floor')),
                              ('timers', ('earliest_deadline_at',)), ('reviews', ('earliest_review_until',)),
                              ('arbitration_timers', ('earliest_deadline_at',)), ('waiting_timers', ('earliest_open_until',)),
                              ('bounty_timers', ('earliest_entry_until', 'earliest_review_until'))]:
            for field in fields:
                if report[group][field] is not None:
                    report[group][field] = iso_time(report[group][field])
        for state in report.get('task_states', {}).values():
            if state.get('attempt_id'):
                state['attempt_id'] = hex_id(state['attempt_id'])
            for field in ('priority_until', 'priority_declined_at'):
                if state.get(field):
                    state[field] = iso_time(state[field])
        for state in report.get('attempt_states', {}).values():
            if state.get('parent_attempt_id'):
                state['parent_attempt_id'] = hex_id(state['parent_attempt_id'])
            if state.get('deadline_at') is not None:
                state['deadline_at'] = iso_time(state['deadline_at'])
        return report
