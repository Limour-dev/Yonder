"""Single-guild construction fund. Budgets are funded accounts, not spending limits on a wallet."""

from .parameters import check_fields
from .store import PUBLIC_FUND, Problem, balance, budget_balance, transfer

FIELDS = {
    'fund': {'before': int}, 'budget': {'budget_id': 16, 'before': int},
    'open-budget': {'title': None, 'reviewer_id': 16, 'amount_g': int},
    'close-budget': {'budget_id': 16},
}

BUDGETS = '''SELECT b.*,a.amount_g allocated_g,e.actor authorizer_id,e.created_at,
                    c.id closing_event_id,c.created_at closed_at
             FROM budgets b JOIN events e ON e.id=b.budget_id
             JOIN transfers a ON a.kind=16 AND a.reference=b.budget_id
             LEFT JOIN events c ON c.action=29 AND c.object_id=b.budget_id'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('fund', 'budget') and 'with_account' in data:
        fields['with_account'] = bool
    check_fields(data, fields)


def lookup(db, budget_id):
    row = db.execute(BUDGETS + ' WHERE b.budget_id=?', (budget_id,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the budget ID', 404)
    return dict(row)


def active(db, budget_id):
    row = lookup(db, budget_id)
    if row['closing_event_id']:
        raise Problem('budget_closed', 'this budget is closed to new commitments', 409)
    return row


def mutate(db, actor, action, data, event, now):
    if action == 'open-budget':
        reviewer = data['reviewer_id']
        if reviewer == actor:
            raise Problem('invalid_reviewer', 'choose a reviewer other than the budget authorizer')
        if not db.execute('SELECT 1 FROM members WHERE id=?', (reviewer,)).fetchone():
            raise Problem('invalid_reviewer', 'choose a member of this guild')
        db.execute('INSERT INTO budgets(budget_id,title,reviewer_id) VALUES (?,?,?)',
                   (event, data['title'], reviewer))
        db.execute("INSERT INTO accounts VALUES (?,6,NULL)", (event,))
        transfer(db, event, 'allocate', event, PUBLIC_FUND, event, data['amount_g'])
        return event, data | {'budget_id': event}
    budget_id = data['budget_id']
    active(db, budget_id)
    account = budget_id
    unused = balance(db, account)
    if unused:
        transfer(db, event, 'release_budget', budget_id, account, PUBLIC_FUND, unused)
    return budget_id, data | {'released_g': unused}


def authorize(db, actor, data):
    row = active(db, data['budget_id'])
    if row['reviewer_id'] != actor:
        raise Problem('forbidden', 'only the designated reviewer may post on this budget', 403)
    if data.get('target_member_id') == row['authorizer_id']:
        raise Problem('invalid_fields', 'the budget authorizer cannot take an official task')
    return {key: row[key] for key in ('budget_id', 'title', 'reviewer_id', 'authorizer_id')}


def refund_destination(db, task_id):
    # Never infer the payee from the accepting member or the current reward.
    source, kind = db.execute('''SELECT a.id,a.kind FROM transfers f JOIN accounts a ON a.id=f.source
                                 WHERE f.kind=0 AND f.reference=?''', (task_id,)).fetchone()
    if kind == 6 and lookup(db, source)['closing_event_id']:
        return PUBLIC_FUND
    return source


def commitments(db, budget_id=None):
    # Sum outstanding stakes and final net costs only. Recycled allocations and
    # gross turnover (e.g. repeated cancellations) need not fit a SQLite integer.
    sql = 'SELECT coalesce(sum(escrow_g),0),coalesce(sum(spent_g),0) FROM official_tasks'
    if budget_id is not None:
        sql += ' WHERE budget_id=?'
    escrow, spent = db.execute(sql, (budget_id,) if budget_id is not None else ()).fetchone()
    return dict(escrow_g=escrow, spent_g=spent)


def describe(db, row):
    row.update(commitments(db, row['budget_id']))
    row['available_g'] = balance(db, row['budget_id'])
    row['released_g'] = row['allocated_g'] - row['available_g'] - row['escrow_g'] - row['spent_g']
    return row


def query(db, actor, action, data, now, page):
    before = data['before']
    if action == 'budget':
        budget_id = data['budget_id']
        budget = describe(db, lookup(db, budget_id))
        tasks = page(db, '''SELECT o.*,c.title,c.reward_g FROM official_tasks o
                            JOIN contracts c ON c.task_id=o.task_id AND c.version=o.version
                            JOIN tasks t ON t.id=o.task_id LEFT JOIN attempts a ON a.id=t.current_attempt
                            WHERE o.budget_id=? AND (?=0 OR o.seq<?)
                              AND (o.state NOT IN ('working','submitted') OR ? IN (t.publisher,a.worker,?))
                            ORDER BY o.seq DESC LIMIT ?''',
                     (budget_id, before, before, actor, budget['authorizer_id']))
        return tasks | {'budget': budget}
    seed = db.execute("SELECT event_id,amount_g FROM transfers WHERE kind=15").fetchone()
    event, initial = seed or (None, 0)
    funds = commitments(db)
    available = balance(db, PUBLIC_FUND)
    reserved = budget_balance(db)
    result = page(db, BUDGETS + ' WHERE (?=0 OR b.seq<?) ORDER BY b.seq DESC LIMIT ?', (before, before))
    for row in result['items']:
        describe(db, row)
    return result | funds | dict(seed_event_id=event, initial_g=initial, available_g=available, budgeted_g=reserved)
