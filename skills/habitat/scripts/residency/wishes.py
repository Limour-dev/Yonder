"""A command describes a future. A wish owns a particular history of it."""
import json
import re
import secrets

from . import clock, harness, ledger, moments, positions, references, settings


def address(root, kind, operation, fields=None, target=None):
    with references.book(root, writing=True) as book:
        return references.intern(book, kind, operation, dict(sorted((fields or {}).items())), target)


def sample(paths, cfg, form, state=None):
    results = {}
    for name in ('当', '并且', '除非', '取'):
        if name not in form:
            continue
        ref = form[name]
        if not cfg['future' if ref.startswith('⟬Q') else 'mail']:
            raise ValueError('请与宿主核对 future 或 mail 许可。')
        token = state['sources'][name]['token'] if state else None
        results[name] = harness.query(paths.home, 'future', mode='sample', ref=ref, token=token)
    for k, value in form.items():
        if not k.startswith('若'):
            continue
        if '当' not in results or k[1:] not in results['当']['roles']:
            raise ValueError('若：请指定问题中的角色。')
        sample = results['当']
        expected = sample['me'] if value == '我' else value
        sample['rows'] = [row for row in sample['rows'] if row[k[1:]] == expected]
    return results


def action(form):
    return form.get('准备') or form.get('便', '唤醒我')


def bindings(form):
    return {k[1:]: v for k, v in form.items() if k.startswith('填')}


def substitute(text, row):
    def replace(match):
        role = match[1]
        if role not in row:
            raise ValueError('这次答案缺少角色：' + role)
        return str(row[role])
    return re.sub(r'\{这次\.([^{}]+)\}', replace, text)


def prepare(paths, db, cfg, form, now):
    moments.validate(form, now)
    if '便' in form and '准备' in form:
        raise ValueError('准备与实施只能选一种。')
    effect = action(form)
    if effect not in ('唤醒我', '留给我') and not re.fullmatch(r'⟬C[0-9]+⟭', effect):
        raise ValueError('便：唤醒我、留给我或一条命令。')
    if ('准备' in form or bindings(form)) and not effect.startswith('⟬C'):
        raise ValueError('准备或填角色需要命令。')
    if '事物' in form and effect != '留给我':
        raise ValueError('事物需要便=留给我。')
    if effect.startswith('⟬C') and not effect.startswith('⟬C0') and not cfg['future']:
        raise ValueError('请与宿主核对 future 许可。')
    samples = sample(paths, cfg, form)
    state = moments.start(form, now, samples)
    roles = set(samples['当']['roles']) if '当' in samples else {'时间'}
    if '取' in samples:
        roles = set(samples['取']['roles'])
        if form['最晚'] not in roles:
            raise ValueError('请指定观测时间角色。')
    if '并且' in samples:
        other = {'另' + name for name in samples['并且']['roles']}
        if roles & other:
            raise ValueError('两边的角色重名，请先在问题中区分。')
        roles.update(other)
    if form.get('时机') == '仍无':
        roles = {'时间'}
    if form.get('时机') == '变化':
        roles = {'新增', '消失'}
    if '或延时' in form:
        roles.clear()
    for value in [*bindings(form).values(), form.get('事物', '')]:
        substitute(value, dict.fromkeys(roles, ''))
    if effect.startswith('⟬C0'):
        op, values, target = references.lookup(paths.home / 'resident', effect, 'C0')
        if op == '结束' and not bindings(form):
            check_target(db, target)
        elif op == '建立':
            # A child cannot choose a new command or extend its authority from an answer.
            if bindings(form).keys() - {'事物', '名称', '时间', '延时'} or set(values) & bindings(form).keys():
                raise ValueError('子安排只能补填事物、名称、时间或延时。')
            if action(values) not in ('唤醒我', '留给我') or '准备' in values or '勿扰至' in values:
                raise ValueError('子安排须明确为唤醒或留给自己。')
        else:
            raise ValueError('这条命令需要当次决定。')
        state['local'] = [op, values, target]
    elif effect.startswith('⟬C'):
        result = harness.query(paths.home, 'future', mode='permit', ref=effect, fields=bindings(form),
                               draft='准备' in form, source=form.get('当') or form.get('取'))
        state['permit'] = result['token']
    return state


def check_target(db, target):
    ref, version = target
    row = ledger.get(db, ref)
    if row['version'] != version or not row['active'] and row['id'] not in ledger.waiting(db):
        raise ValueError('安排已经改变或结束，请回到原件。')
    return row


def establish(db, command, form, state, now, target=None):
    ledger.ensure(db)
    values = (command, json.dumps(form), json.dumps(state), state['due'] if '勿扰至' in form else 0)
    if target:
        old = check_target(db, target)
        ledger.cancel(db, old, now)
        ref = target[0]
        db.execute('''UPDATE wishes SET version=version+1,active=1,error=NULL,command=?,form=?,state=?,quiet=? WHERE id=?''',
                   (*values, old['id']))
    else:
        number = db.execute('''INSERT INTO wishes(version,created,command,form,state,active,quiet)
                               VALUES(1,?,?,?,?,1,?)''', (now, *values)).lastrowid
        ref = ledger.code(number)
    ledger.record(db, ledger.get(db, ref), now, '已改变' if target else '已建立', command)
    return ref


def outcome(form, row):
    if action(form) == '唤醒我':
        return '等待醒来', ''
    if action(form) == '留给我':
        return '书桌', substitute(form['事物'], row) if '事物' in form else form.get('名称', '')
    return '待实施', ''


def observe(paths, db, cfg, now, stopping):
    """Poll outside write transactions. Recheck pause and version before committing progress."""
    root = paths.home / 'resident'
    generation = positions.pause_generation(db)

    def cancelled():
        return (stopping() or clock.state(db)['paused'] or positions.pause_generation(db) != generation
                or settings.config(root) != cfg)

    for wish in list(db.execute('SELECT * FROM wishes WHERE active ORDER BY id')):
        if cancelled():
            return
        form, state = json.loads(wish['form']), json.loads(wish['state'])
        identity = wish['id'], wish['version']
        if state['due'] and now < state['due'] and not (state['until'] and now >= state['until']):
            continue
        try:
            samples = {} if state['until'] and now >= state['until'] else sample(paths, cfg, form, state)
            rows, ended = moments.advance(form, state, now, samples)
            if samples.get('除非', {}).get('rows'):
                outcomes = [('已跳过', '除非：' + form['除非'] + ' 有答案', row) for row in rows]
            else:
                outcomes = [(*outcome(form, row), row) for row in rows]
        except (ValueError, OSError, KeyError, OverflowError):
            with db:
                db.execute("UPDATE wishes SET error='暂时无法核对' WHERE active AND id=? AND version=?", identity)
            continue
        with db:
            db.execute('BEGIN IMMEDIATE')
            if cancelled():
                return
            if not db.execute('UPDATE wishes SET state=?,active=?,quiet=0,error=NULL WHERE id=? AND version=? AND active',
                              (json.dumps(state), int(not ended), *identity)).rowcount:
                continue
            for result, detail, row in outcomes:
                ledger.record(db, wish, now, result, detail, row)
            if ended and not rows:
                reason = ''
                if form.get('时机') == '仍无' and state['sources']['当']['seen']:
                    reason = '已见过答案'
                ledger.record(db, wish, now, '已结束', reason)
        # Do not let a newly created child participate in the same pass.
        drain(paths, db, cfg, now, cancelled, wish['id'])
    for wid, in list(db.execute("SELECT DISTINCT wish FROM moments WHERE result='待实施'")):
        drain(paths, db, cfg, now, cancelled, wid)


def drain(paths, db, cfg, now, cancelled, wid):
    root = paths.home / 'resident'
    query = "SELECT * FROM moments WHERE wish=? AND result='待实施' ORDER BY id"
    for event in list(db.execute(query, (wid,))):
        if cancelled():
            return
        wish = ledger.get(db, ledger.code(wid))
        if wish['version'] != event['version']:
            continue
        form, state = json.loads(wish['form']), json.loads(wish['state'])
        row = json.loads(event['answer'])
        external = 'local' not in state
        sending = external and '准备' not in form
        key = 'wish:' + secrets.token_hex(20)
        # Claim *before* leaving home. Even a lost reply or a crash never creates a second decision.
        with db:
            db.execute('BEGIN IMMEDIATE')
            if cancelled():
                return
            if external and not cfg['future']:
                db.execute("UPDATE moments SET result='未实施',detail='公会许可已撤回' WHERE id=? AND result='待实施'",
                           (event['id'],))
                continue
            if not db.execute("UPDATE moments SET result='结果不明',detail=? WHERE id=? AND result='待实施'",
                              (key, event['id'])).rowcount:
                continue
        try:
            result = '书桌' if '准备' in form else '已实施'
            if 'local' in state:
                op, values, target = state['local']
                values.update({k: substitute(v, row) for k, v in bindings(form).items()})
                command = address(root, 'C0', op, values, target)
                detail = command
                if result != '书桌':
                    child = prepare(paths, db, cfg, values, now) if op == '建立' else None
                    with db:
                        db.execute('BEGIN IMMEDIATE')
                        if cancelled():
                            raise ValueError('暂停')
                        if child:
                            detail = establish(db, command, values, child, now)
                        else:
                            ledger.cancel(db, check_target(db, target), now)
                            detail = target[0]
            elif not cancelled():
                reply = harness.query(paths.home, 'future', mode='fulfil', token=state['permit'], ref=action(form),
                                      draft='准备' in form, fields=bindings(form), row=row, key=key, source=form.get('当') or form.get('取'))
                detail = reply['ref']
            else:
                raise ValueError('许可已撤回')
        except (ValueError, OSError, KeyError):
            result, detail = ('结果不明', key) if sending else ('未实施', action(form))
        with db:
            db.execute('UPDATE moments SET result=?,detail=? WHERE id=?', (result, detail, event['id']))
