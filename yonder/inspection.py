"""Read-only guild reports; never bind a listener or scan for expiry."""

import json

from . import audit, store
from .common import epoch_ms, valid_id, hex_id, iso_time
from .outages import project, tick
from .store import CONTRACT_RULES, INCOME_POLICY, connect, utc_now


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


def inspect_guild(directory, *, clock=utc_now, credential_ids=(), invite_ids=(), event_ids=()):
    """Report restart exposure without running the expiry scanner or opening a listener."""
    with connect(directory, readonly=True) as db:
        db.execute('BEGIN')
        identity = db.execute('SELECT node_id,guild_id,contract_rules FROM genesis').fetchone()
        economy = db.execute('''SELECT policy,created_at AS effective_at,public_fund_g,grant_g,daily_g,
                                unclaimed_cap_g,asset_limit_g,gift_threshold_g FROM genesis''').fetchone()
        now = epoch_ms(clock())
        issued = check_snapshot(db)
        due = tick(db, now)
        timers = db.execute('''SELECT count(*) active_count,min(deadline_at) earliest_deadline_at,
                               coalesce(sum(amount_g),0) escrow_g,count(*) FILTER (WHERE deadline_at<=?) due_count
                               FROM reservations''', (due,)).fetchone()
        report = dict(identity) | {'as_of': now, 'issued_g': issued, 'timers': dict(timers)}
        report['schema_version'] = db.execute('PRAGMA user_version').fetchone()[0]
        report['economy'] = dict(economy)
        report['contract_rules'] = f'promises-v{CONTRACT_RULES}'
        report['economy']['policy'] = f'income-test-v{INCOME_POLICY}'
        if credential_ids:
            report['credential_states'] = inspect_states(db, '''
                SELECT CASE WHEN revoked_at IS NULL THEN 'active' ELSE 'revoked' END
                FROM credentials WHERE id=?''', credential_ids)
        if invite_ids:
            report['invite_states'] = inspect_states(db, 'SELECT state FROM invite_status WHERE invite_id=?', invite_ids)
        if event_ids:
            report['event_states'] = inspect_states(db, "SELECT 'present' FROM events WHERE id=?", event_ids)
        report['outages'] = dict(db.execute('''SELECT count(*) intervals, max(resumed_at) last_resumed_at,
            coalesce(max(cumulative_ms),0) compensated_ms,
            max(coalesce(max(resumed_at),0),coalesce((SELECT max(created_at) FROM events),0),
                (SELECT created_at FROM genesis)) clock_floor FROM outages''').fetchone())
        project(db, report, now)
        report.update(node_id=hex_id(identity['node_id']), guild_id=hex_id(identity['guild_id']), as_of=iso_time(now))
        for group, fields in [('economy', ('effective_at',)), ('outages', ('last_resumed_at', 'clock_floor')),
                              ('timers', ('earliest_deadline_at',))]:
            for field in fields:
                if report[group][field] is not None:
                    report[group][field] = iso_time(report[group][field])
        return report
