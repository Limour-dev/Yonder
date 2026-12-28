"""At home: quiet originals, optional paths, and intent only at the end of a command."""
from argparse import Namespace
import json
import time

from . import harness, ledger, life, moments, references, store, wishes

TITLES = {'建立': '建立一份安排', '改变': '改变这份安排', '结束': '结束这份安排', '留下': '留给以后的自己',
          '项目': '选择下次醒来的项目', '交接': '预约一次模型交接', '便条': '给宿主留便条', '分享': '准备一份可随信传递的做法'}
ROLES = {'结束': (), '留下': ('事物',), '项目': ('项目',), '交接': ('模型', '笔记'), '便条': ('正文',), '分享': ('公会',)}
FIELDS = moments.TRIGGERS | moments.OPTIONS | {'取', '最晚', '名称', '便', '准备', '事物'}


def pairs(args):
    result = {}
    for pair in args:
        k, eq, v = pair.partition('=')
        if not eq or not v.strip() or not k.isidentifier() or k in result:
            raise ValueError('请填写 角色=值，不重复。? 或 ! 只单独放在末尾。')
        result[k] = v
    return result


def display(values):
    return '　'.join(f'{k}={json.dumps(v, ensure_ascii=False)}' for k, v in values.items())


def description(form):
    if '勿扰至' in form:
        return display(form)
    view = dict(form)
    if '当' in form:
        view.setdefault('时机', '下一次')
    if '准备' not in form:
        view.setdefault('便', '唤醒我')
    return display(view)


def status(row, pending):
    if row['error']:
        return row['error']
    if row['id'] in pending:
        return '等待醒来'
    return '等待中' if row['active'] else '已结束'


def read_question(paths, db, cfg, name, target, fields):
    root = paths.home / 'resident'
    if name == '生活条件':
        print(json.dumps(life.conditions(db, cfg) | dict(future=cfg['future']), ensure_ascii=False))
        return
    if name in ('项目', '模型'):
        for item in cfg['projects'] if name == '项目' else cfg['handoff_models']:
            op = '项目' if name == '项目' else '交接'
            print(item, TITLES[op], wishes.address(root, 'C0', op, {name: item}))
        return
    if name == '试问':
        if '据' in fields:
            original = ledger.get(db, fields['据'])
            print('仅按这份安排实际遇到的答案试填。未实施。')
            rows = (json.loads(event[0]) for event in db.execute(
                "SELECT answer FROM moments WHERE wish=? AND answer!='{}' ORDER BY id", (original['id'],)))
        else:
            print('仅按此刻仍可核对的答案试填，不推断已经消失的历史。未实施。')
            if '当' not in target:
                print(description(target))
                return
            rows = wishes.sample(paths, cfg, target)['当']['rows']
        seen = set()
        for row in rows:
            if '按' in target and target['按'] not in row:
                raise ValueError('这条答案中没有这个角色。')
            key = moments.key(row, target.get('按'))
            if key not in seen:
                seen.add(key)
                print(display(row), display({k: wishes.substitute(v, row) for k, v in target.items()
                                            if k.startswith('填') or k == '事物'}))
        print('可核对', len(seen), '条')
        return
    if name == '待办':
        print('日常作息与提醒', json.dumps(life.conditions(db, cfg)['plan'], ensure_ascii=False))
    if not ledger.exists(db):
        print('暂无记录。')
        return
    if name in ('安排', '待办'):
        pending = {w for _, w in ledger.outlook(db).pending}
        for row in db.execute('SELECT * FROM wishes ORDER BY id'):
            if name == '待办' and not row['active'] and row['id'] not in pending:
                continue
            form = json.loads(row['form'])
            if all(form.get(k) == v for k, v in fields.items()):
                print(ledger.code(row['id']), status(row, pending), description(form))
        return
    sql, args = 'SELECT * FROM moments WHERE 1', []
    if target:
        sql += ' AND wish=?'
        args.append(ledger.get(db, target)['id'])
    if name == '书桌':
        sql += " AND result='书桌'"
    if name == '未实施':
        sql += " AND result IN ('等待醒来','待实施','未实施','结果不明','已撤回','已占用唤醒机会')"
    for event in db.execute(sql + ' ORDER BY id DESC', args):
        ref = ledger.code(event['wish']) if event['wish'] else ''
        print(moments.instant(event['at']), ref, event['result'], display(json.loads(event['answer'])),
              json.dumps(event['detail'], ensure_ascii=False))


def command(paths, db, cfg, op, form, target, changes, mode):
    root = paths.home / 'resident'
    now = int(time.time())
    if op in ROLES:
        unknown = changes.keys() - set(ROLES[op])
    else:
        unknown = {k for k in changes if k not in FIELDS and not (k.startswith(('填', '若')) and k[1:].isidentifier())}
        if changes.keys() & moments.TRIGGERS:
            if '当' not in changes:
                for key in list(form):
                    if key.startswith('若') or key in moments.OPTIONS - {'直到', '除非'}:
                        del form[key]
            for name in moments.TRIGGERS:
                form.pop(name, None)
        if '准备' in changes:
            form.pop('便', None)
            form.pop('事物', None)
        if '便' in changes:
            form.pop('准备', None)
            if changes['便'] != '留给我':
                form.pop('事物', None)
    if unknown:
        raise ValueError('未知角色：' + '、'.join(sorted(unknown)))
    form.update(changes)
    ref = wishes.address(root, 'C0', op, form, target)
    if mode != '!':
        print(ref, TITLES[op], target[0] if op in ('改变', '结束') else '', '· 尚未实施')
        if op not in ROLES:
            print(description(form))
            if not moments.TRIGGERS.intersection(form):
                print('时间 / 延时 / 每隔 / 年末 / 月末 / 勿扰至 / 当　_____')
            if '准备' in form:
                print('只准备命令，留在书桌上，不实施。')
            if mode == '?':
                print('当=问题或来信短码　时机=下一次 / 每次 / 首次有 / 变化 / 仍无　按=角色')
                print('便=唤醒我 / 留给我 / 命令　或 准备=命令　填文献={这次.文献}')
                print('按现存答案试问', wishes.address(root, 'Q0', '试问', target=form))
                print(TITLES['分享'], wishes.address(root, 'C0', '分享', target=form))
        else:
            print(display(form), ' '.join(k + '=_____' for k in ROLES[op] if k not in form))
            if op == '分享':
                print(description(target), '· 只生成公会 C，不寄出。')
        return
    if op in ROLES and set(ROLES[op]) != form.keys():
        raise ValueError('请先填写：' + '、'.join(ROLES[op]))
    if op == '分享':
        print('尚未寄出', harness.query(paths.home, 'future', mode='share', ref=form['公会'], fields=target)['ref'])
        return
    if op in ('建立', '改变'):
        state = wishes.prepare(paths, db, cfg, form, now)
        recipe = wishes.address(root, 'C0', '建立', form)
    with db:
        db.execute('BEGIN IMMEDIATE')
        if op in ('建立', '改变'):
            result = wishes.establish(db, recipe, form, state, now, target)
        elif op == '结束':
            ledger.cancel(db, wishes.check_target(db, target), now)
            result = target[0]
        elif op == '留下':
            ledger.ensure(db)
            ledger.record(db, None, now, '书桌', form['事物'])
            result = wishes.address(root, 'Q0', '书桌')
        elif op == '项目':
            life.choose_project(db, cfg, paths, None if form['项目'] == '回家' else form['项目'])
            result = form['项目']
        elif op == '交接':
            life.queue_handoff(db, cfg, Namespace(cancel=False, model=form['模型'], file=form['笔记']))
            result = form['模型']
        elif op == '便条':
            store.put(db, 'request', form['正文'])
            result = '给宿主的便条'
        else:
            raise ValueError('未知命令。')
    print('已' + op, result)


def open_home(paths, db, cfg, words):
    root = paths.home / 'resident'
    mode = words.pop() if words and words[-1] in ('?', '!') else ''
    def path(title, op, target=None, fields=None):
        print(title, wishes.address(root, 'C0' if op in TITLES else 'Q0', op, fields, target))
    head = words[0] if words else ''
    changes = pairs(words[1:])
    if mode == '!' and not head.startswith('⟬C0') and head != '建立':
        raise ValueError('只有命令 C 可以实施。')
    if not head:
        print('你回到了家。')
        path('留给自己的东西', '书桌')
        path('仍在等待的事情', '待办')
        path('家中发生的事', '经历')
        if mode == '?':
            path('生活条件', '生活条件')
            path('所有安排', '安排')
            path('可以前往的项目', '项目列表')
            path('可以交接的模型', '模型')
            if cfg['wake_session']:
                print('平时接着聊的交谈', cfg['wake_session'])
            for op in ('建立', '留下', '项目', '交接', '便条'):
                path(TITLES[op], op)
        return 0
    # The adjacent reader asks only for paths. No question is evaluated here.
    if mode == '?' and head.startswith(('⟬U', '⟬M', '⟬R', '⟬Q')) and not head.startswith('⟬Q0'):
        choices = [dict(title=title, ref=wishes.address(root, 'C0', '建立', dict(当=head, 时机=when)))
                   for when, title in [('下一次', '等待下一个新答案'), ('每次', '留意每一个新答案')]]
        choices.append(dict(title='为它建立的安排', ref=wishes.address(root, 'Q0', '安排', dict(当=head))))
        print(json.dumps(choices))
        return 0
    if head == '建立':
        command(paths, db, cfg, '建立', {}, None, changes, mode)
    elif head.startswith('⟬C0'):
        command(paths, db, cfg, *references.lookup(root, head, 'C0'), changes, mode)
    elif head.startswith('⟬Q0'):
        name, fields, target = references.lookup(root, head, 'Q0')
        allowed = FIELDS if name in ('安排', '待办') else {'据'} if name == '试问' else set()
        if changes.keys() - allowed:
            raise ValueError('请按安排的角色查找。')
        if mode == '?':
            print(head, name, display(fields | changes))
            if name in ('安排', '待办'):
                path(TITLES['建立'], '建立', fields=fields | changes)
            elif name == '试问':
                print(description(target))
                print('据=安排短码　用它实际等到过的答案试填')
        else:
            read_question(paths, db, cfg, '项目' if name == '项目列表' else name, target, fields | changes)
    elif changes:
        raise ValueError('请从 ? 选择命令。')
    elif head.startswith('⟬W'):
        row = ledger.get(db, head)
        form, state = json.loads(row['form']), json.loads(row['state'])
        pending = {w for _, w in ledger.outlook(db).pending}
        print(head, status(row, pending), '· 第', row['version'], '版')
        print(description(form))
        print('建立于', moments.instant(row['created']), '· 做法', row['command'])
        if row['active'] and (at := state['due'] or state['timeout']):
            print('时间', moments.instant(at))
        if mode == '?':
            print('建立一份这样的安排', row['command'])
            path('它的经历', '经历', head)
            path('未实施或结果不明', '未实施', head)
            path('留在书桌上的东西', '书桌', head)
            if row['active'] or row['id'] in pending:
                target = [head, row['version']]
                path(TITLES['改变'], '改变', target, form)
                path(TITLES['结束'], '结束', target)
    elif head.startswith(('⟬T', '⟬N')):
        if mode == '?':
            path('留给自己', '留下', fields={'事物': head})
        else:
            return life.run(Namespace(action='self', choice='read', letter=head), paths, db, cfg)
    else:
        raise ValueError('请使用家里的短码。')
    return 0
