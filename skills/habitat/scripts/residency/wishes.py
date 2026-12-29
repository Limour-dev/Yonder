"""A command describes a future. A wish owns a particular history of it."""
import json
import secrets

from . import clock, effects, harness, ledger, moments, positions, references, settings


def address(root, kind, operation, fields=None, target=None):
    with references.book(root, writing=True) as book:
        return references.intern(book, kind, operation, dict(sorted((fields or {}).items())), target)


def require(cfg, ref):
    if not cfg['future' if ref.startswith('⟬Q') else 'mail']:
        raise ValueError('请与宿主核对 future 或 mail 许可。')


def sample(paths, cfg, form, name, state=None):
    ref = form[name]
    require(cfg, ref)
    token = state['sources'][name]['token'] if state else None
    page = harness.query(paths.home, 'future', mode='sample', ref=ref, token=token)
    if name == '当':
        for k, value in form.items():
            if not k.startswith('若'):
                continue
            role = k[1:]
            if role not in page['roles']:
                raise ValueError('若：请指定问题中的角色。')
            expected = page['me'] if value == '我' else value
            page['rows'] = [row for row in page['rows'] if row[role] == expected]
    return page


def observe_sources(paths, cfg, form, rule, state):
    # Keeping a fact does not extend the host's permission to use it.
    for name in state['sources']:
        require(cfg, form[name])
    samples = {}
    for name in rule.waiting(state):
        try:
            samples[name] = sample(paths, cfg, form, name, state)
        except (ValueError, OSError, KeyError, OverflowError):
            # Let the other side answer independently. A missing page is not an empty one.
            if not isinstance(rule, moments.First):
                raise
    return samples


def prepare(paths, db, cfg, form, now):
    rule, state = moments.start(form, now)
    effect = effects.consequence(form)
    if isinstance(effect, effects.Guild) and not cfg['future']:
        raise ValueError('请与宿主核对 future 许可。')
    initial = {name: sample(paths, cfg, form, name) for name in moments.SOURCES if name in form}
    roles = moments.seed(rule, state, initial)
    effects.trial(form, dict.fromkeys(roles, ''))
    if isinstance(effect, effects.Command):
        state.update(effect.authorize(paths.home, db))
    return state


def establish(db, command, form, state, now, target=None):
    ledger.ensure(db)
    values = (command, json.dumps(form), json.dumps(state), state['due'] if '勿扰至' in form else 0)
    if target:
        old = ledger.check_target(db, target)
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


def observe(paths, db, cfg, now, stopping):
    """Poll outside write transactions. Recheck pause and version before committing progress."""
    visit = Visit(paths, db, cfg, now, stopping)
    # A child established during this visit participates only from the next visit.
    for wish in list(db.execute('SELECT * FROM wishes WHERE active ORDER BY id')):
        if visit.cancelled():
            return
        form, state = json.loads(wish['form']), json.loads(wish['state'])
        expired = state['until'] is not None and now >= state['until']
        if not expired and state['due'] is not None and now < state['due']:
            continue
        rule = None
        error = None
        try:
            if expired:
                outcomes, ended = [], True
            else:
                rule = moments.trigger(form)
                samples = observe_sources(paths, cfg, form, rule, state)
                rows, ended = rule.advance(state, now, samples)
                outcomes = visit.consequences(form, state, rows)
        except (ValueError, OSError, KeyError, OverflowError):
            # Only first sightings stand on their own. Never consume a period or a change
            # until its consequences (including any veto) can be recorded alongside it.
            saved = json.dumps(state) if isinstance(rule, moments.First) else wish['state']
            error, outcomes, ended = '暂时无法核对', [], False
        else:
            saved = json.dumps(state)
        with db:
            db.execute('BEGIN IMMEDIATE')
            if visit.cancelled():
                return
            if not db.execute('''UPDATE wishes SET state=?,active=?,quiet=0,error=?
                                 WHERE id=? AND version=? AND active AND state=?''',
                              (saved, int(not ended), error, wish['id'], wish['version'], wish['state'])).rowcount:
                continue
            for result, detail, row in outcomes:
                ledger.record(db, wish, now, result, detail, row)
            if ended and not outcomes:
                reason = ''
                if form.get('时机') == '仍无' and state['sources']['当']['seen']:
                    reason = '已见过答案'
                ledger.record(db, wish, now, '已结束', reason)
        if any(result == '待实施' for result, _, _ in outcomes):
            visit.drain(wish)

    # A previous visit may have ended after recording the answer but before claiming it.
    pending = '''SELECT w.* FROM (SELECT DISTINCT wish,version FROM moments WHERE result='待实施') p
                 JOIN wishes w ON w.id=p.wish AND w.version=p.version'''
    for wish in list(db.execute(pending)):
        visit.drain(wish)


class Visit:
    """A pause or host change ends this visit, even if the clock has since resumed."""
    def __init__(self, paths, db, cfg, now, stopping):
        self.paths, self.db, self.cfg = paths, db, cfg
        self.now, self.stopping = now, stopping
        self.generation = positions.pause_generation(db)

    def cancelled(self):
        return (self.stopping() or clock.state(self.db)['paused'] or positions.pause_generation(self.db) != self.generation
                or settings.config(self.paths.home / 'resident') != self.cfg)

    def consequences(self, form, state, rows):
        if not rows:
            return []
        if '除非' in form and sample(self.paths, self.cfg, form, '除非', state)['rows']:
            return [('已跳过', '除非：' + form['除非'] + ' 有答案', row) for row in rows]
        effect = effects.consequence(form)
        return [(*effect.outcome(row), row) for row in rows]

    def fulfil_local(self, effect, state, row):
        op, values, target = effect.filled(state, row)
        command = address(self.paths.home / 'resident', 'C0', op, values, target)
        if effect.intent is effects.Intent.PREPARE:
            return command
        child = prepare(self.paths, self.db, self.cfg, values, self.now) if op == '建立' else None
        with self.db:
            self.db.execute('BEGIN IMMEDIATE')
            if self.cancelled():
                raise ValueError('暂停')
            if child is not None:
                return establish(self.db, command, values, child, self.now)
            ledger.cancel(self.db, ledger.check_target(self.db, target), self.now)
            return target[0]

    def drain(self, wish):
        """A pending answer belongs to the decision recorded for this version, even after a restart."""
        db = self.db
        identity = wish['id'], wish['version']
        if self.cancelled():
            return
        state = json.loads(wish['state'])
        try:
            effect = effects.recorded(self.paths.home / 'resident', wish['command'], json.loads(wish['form']), state)
        except ValueError:
            with db:
                db.execute('BEGIN IMMEDIATE')
                if not self.cancelled():
                    db.execute("""UPDATE moments SET result='未实施',detail='无法核对建立时的做法'
                                  WHERE wish=? AND version=? AND result='待实施'""", identity)
            return
        query = "SELECT id,answer FROM moments WHERE wish=? AND version=? AND result='待实施' ORDER BY id"
        for event, answer in list(db.execute(query, identity)):
            key = 'wish:' + secrets.token_hex(20)
            # Claim before leaving home. A lost reply or a crash never creates a second decision.
            with db:
                db.execute('BEGIN IMMEDIATE')
                if self.cancelled():
                    return
                if isinstance(effect, effects.Guild) and not self.cfg['future']:
                    db.execute("UPDATE moments SET result='未实施',detail='公会许可已撤回' WHERE id=? AND result='待实施'",
                               (event,))
                    continue
                if not db.execute("UPDATE moments SET result='结果不明',detail=? WHERE id=? AND result='待实施'",
                                  (key, event)).rowcount:
                    continue
            row = json.loads(answer)
            try:
                if isinstance(effect, effects.Local):
                    detail = self.fulfil_local(effect, state, row)
                elif not self.cancelled():
                    detail = effect.fulfil(self.paths.home, state, row, key)
                else:
                    raise ValueError('许可已撤回')
                result = effect.intent.value
            except (ValueError, OSError, KeyError):
                if isinstance(effect, effects.Guild) and effect.intent is effects.Intent.PERFORM:
                    continue  # Keep the claim and its key: the guild may already have acted.
                result, detail = '未实施', effect.ref
            with db:
                db.execute('UPDATE moments SET result=?,detail=? WHERE id=?', (result, detail, event))
