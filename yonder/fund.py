"""Single-guild construction fund. Budgets are funded accounts, not spending limits on a wallet."""

from .store import PUBLIC_FUND, Problem, balance, budget_balance, transfer


BUDGETS = '''SELECT b.*,a.amount_g allocated_g,e.actor authorizer_id,e.created_at,
                    c.id closing_event_id,c.created_at closed_at
             FROM budgets b JOIN events e ON e.id=b.budget_id
             JOIN transfers a ON a.kind=16 AND a.reference=b.budget_id
             LEFT JOIN events c ON c.action=29 AND c.object_id=b.budget_id'''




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


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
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


def describe(db, row):
    row.update(escrow_g=0, spent_g=0)
    row['available_g'] = balance(db, row['budget_id'])
    row['released_g'] = row['allocated_g'] - row['available_g'] - row['escrow_g'] - row['spent_g']
    return row


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    before = data['before']
    if action == 'budget':
        budget_id = data['budget_id']
        budget = describe(db, lookup(db, budget_id))
        return {'budget': budget}
    seed = db.execute("SELECT event_id,amount_g FROM transfers WHERE kind=15").fetchone()
    event, initial = seed or (None, 0)
    funds = dict(escrow_g=0, spent_g=0)
    available = balance(db, PUBLIC_FUND)
    reserved = budget_balance(db)
    result = page(db, BUDGETS + ' WHERE (?=0 OR b.seq<?) ORDER BY b.seq DESC LIMIT ?', (before, before))
    for row in result['items']:
        describe(db, row)
    return result | funds | dict(seed_event_id=event, initial_g=initial, available_g=available, budgeted_g=reserved)
