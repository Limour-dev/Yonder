"""At home: quiet originals, optional paths, and intent only at the end of a command."""
from argparse import Namespace
import json
import sys
import time

from . import effects, harness, ledger, life, moments, references, store, wishes

TITLES = {'建立': '建立一份安排', '改变': '改变这份安排', '结束': '结束这份安排', '留下': '留给以后的自己',
          '项目': '选择下次醒来的项目', '新聊': '每次醒来新开交谈', '恢复': '恢复默认地点和交谈',
          '交接': '预约一次模型交接', '便条': '给宿主留便条', '分享': '准备一份可随信传递的做法'}
ROLES = {'结束': (), '留下': ('事物',), '项目': ('项目',), '新聊': ('项目',), '恢复': (),
         '交接': ('模型', '笔记'), '便条': ('正文',), '分享': ('公会',)}
FIELDS = moments.TRIGGERS | moments.QUESTION_OPTIONS | {'直到', '除非', '取', '最晚', '名称', '便', '准备', '事物'}


def field(name):
    return name in FIELDS or name.startswith(('填', '若')) and name[1:].isidentifier()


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


def explicit(form):
    view = dict(form)
    if '当' in form:
        view.setdefault('时机', '下一次')
    if not {'准备', '勿扰至'} & form.keys():
        view.setdefault('便', '唤醒我')
    return view


def description(form):
    values = explicit(form)
    order = ('名称', '当', '时机', '按', '并且', '或延时', '期限', '时间', '延时', '每隔', '年末', '月末',
             '勿扰至', '取', '最晚', '除非', '直到', '便', '准备', '事物')
    return display({k: values[k] for k in order if k in values} | values)


def status(row, pending):
    if row['error']:
        return row['error']
    if row['id'] in pending:
        return pending[row['id']]
    return '等待中' if row['active'] else '已结束'


def progress(form, state):
    """What this version has witnessed, without asking today's world to repeat it."""
    rule = moments.trigger(form)
    if isinstance(rule, moments.First):
        waiting = rule.waiting(state)
        for name in rule.sources:
            if name in state:
                yield f'已等到 {form[name]}　{display(state[name])}'
        if not waiting:
            yield '还须核对 除非=' + form['除非'] if '除非' in form else '等待时钟处理'
            return
        yield '还在等 ' + '、'.join(form[name] for name in waiting)
    if at := state['due'] or state['timeout']:
        yield ('到期 ' if state['timeout'] or '勿扰至' in form else '下次 ') + moments.instant(at)


def show_rhythm(info):
    plan = info['plan']
    if 'paused' not in info:
        print('家中还没有时钟。')
    elif info['paused']:
        print('时钟已暂停。')
    if plan.get('sleep'):
        print('日常作息　不定时醒来')
    else:
        seconds = plan.get('every') or info['host_interval']
        for unit, label in ((86400, '天'), (3600, '小时'), (60, '分钟'), (1, '秒')):
            if seconds % unit == 0:
                print(f'日常作息　每隔 {seconds // unit} {label}')
                break
    if plan.get('at'):
        print('下次定时预约', moments.instant(plan['at']))
    if info['quiet_until'] > info['now']:
        print('谢绝打扰至', moments.instant(info['quiet_until']))
    for key, title in [('once', '只等一次'), ('on', '长期提醒')]:
        if plan.get(key):
            print(title, ' '.join(plan[key]))
    if handoff := info['handoff']:
        print('待交接' if handoff['active'] else '交接暂不可用', handoff['model'])


def read_question(paths, db, cfg, name, target, fields):
    root = paths.home / 'resident'
    if name == '生活条件':
        info = life.conditions(db, cfg)
        show_rhythm(info)
        if 'paused' in info:
            print(f"唤醒　最短间隔 {info['minimum']} 秒　今日已用 {info['used_today']} / {info['daily_limit']}")
        for key, title in [('model', '模型说明'), ('tools', '工具'), ('access', '可用范围'),
                           ('wake_model', '平时的模型'), ('wake_session', '接着聊'), ('project', '下次去'),
                           ('signals', '可选提醒')]:
            if value := info[key]:
                print(title, json.dumps(value, ensure_ascii=False))
        if info['new_session']:
            print('每次醒来新开交谈')
        for key, title in [('mail', '等来信'), ('doorbell', '敲门'), ('future', '等待公会问题、准备或实施公会命令')]:
            print(title, '已获许可' if cfg[key] else '未启用')
        print('可以前往的项目', wishes.address(root, 'Q0', '项目列表'))
        if info['handoff_models']:
            print('可以交接的模型', wishes.address(root, 'Q0', '模型'))
        return
    if name == '项目':
        for item in (*cfg['projects'], '回家'):
            for op in ('项目', '新聊'):
                print(item, TITLES[op], wishes.address(root, 'C0', op, {'项目': item}))
        print(TITLES['恢复'], wishes.address(root, 'C0', '恢复'))
        return
    if name == '模型':
        if not cfg['handoff_models']:
            print('暂无可选的模型。')
        for item in cfg['handoff_models']:
            print(item, TITLES['交接'], wishes.address(root, 'C0', '交接', {'模型': item}))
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
            rows = wishes.sample(paths, cfg, target, '当')['rows']
        seen = set()
        for row in rows:
            if '按' in target and target['按'] not in row:
                raise ValueError('这条答案中没有这个角色。')
            key = moments.key(row, target.get('按'))
            if key not in seen:
                seen.add(key)
                print(display(row), display(effects.trial(target, row)))
        print('可核对', len(seen), '条')
        return
    if name == '待办' and not fields:
        show_rhythm(life.conditions(db, cfg))
    if not ledger.exists(db):
        print('暂无记录。')
        return
    if name in ('安排', '待办'):
        pending = ledger.waiting(db)
        for row in db.execute('SELECT * FROM wishes ORDER BY id'):
            if name == '待办' and not row['active'] and row['id'] not in pending:
                continue
            form = explicit(json.loads(row['form']))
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
        sql += " AND result IN ('等待醒来','待实施','未实施','结果不明','已撤回','已跳过','已占用唤醒机会')"
    for event in db.execute(sql + ' ORDER BY id DESC', args):
        ref = f"{ledger.code(event['wish'])} · 第{event['version']}版" if event['wish'] else ''
        detail = json.dumps(event['detail'], ensure_ascii=False) if event['detail'] else ''
        parts = (moments.instant(event['at']), ref, event['result'], display(json.loads(event['answer'])), detail)
        print('　'.join(filter(None, parts)))


def fill(op, form, changes):
    """Fill a copy. A changed subject or consequence may leave old roles without a meaning."""
    form = form.copy()
    if op in ROLES:
        unknown = changes.keys() - set(ROLES[op])
    else:
        unknown = {k for k in form.keys() | changes.keys() if not field(k)}
        if changes.keys() & moments.TRIGGERS:
            if '当' not in changes:
                for key in list(form):
                    if key.startswith('若') or key in moments.QUESTION_OPTIONS:
                        del form[key]
            if not moments.CALENDAR.intersection(changes):
                form.pop('取', None)
                form.pop('最晚', None)
            for name in moments.TRIGGERS:
                form.pop(name, None)
        if '时机' in changes and changes['时机'] != '仍无':
            form.pop('期限', None)
    if unknown:
        raise ValueError('未知角色：' + '、'.join(sorted(unknown)))
    return form | changes if op in ROLES else effects.revise(form, changes)


def preview(paths, op, form, target, mode):
    root = paths.home / 'resident'
    ref = wishes.address(root, 'C0', op, form, target)
    subject = f' {target[0]} · 第{target[1]}版' if op in ('改变', '结束') else ''
    yield f'{ref} {TITLES[op]}{subject} · 尚未实施'
    if op in ROLES:
        fields = [display(form), *(k + '=_____' for k in ROLES[op] if k not in form)]
        if any(fields):
            yield '　'.join(filter(None, fields))
        if op == '分享':
            yield description(target) + ' · 只生成公会 C，不寄出。'
        return
    yield description(form)
    if not moments.TRIGGERS.intersection(form):
        yield '时间 / 延时 / 每隔 / 年末 / 月末 / 勿扰至 / 当　_____'
    if '准备' in form:
        yield '只准备命令，留在书桌上，不实施。'
    elif form.get('便') == '留给我':
        yield '届时只放上书桌，不唤醒。'
    elif form.get('便', '').startswith('⟬C'):
        yield '届时直接实施，不再询问。请先打开命令核对内容、受众和后果。'
    if mode == '?':
        yield '延时=8h　便=唤醒我（默认）或 便=留给我 事物=…'
        yield '当=U、R、M 或问题 Q 的短码　时机=下一次 / 每次 / 首次有 / 变化 / 仍无　按=角色'
        yield '准备=命令短码 只放上书桌；便=命令短码 到时直接实施。可补填角色，如 填文献={这次.文献}'
        yield '按现存答案试问 ' + wishes.address(root, 'Q0', '试问', target=form)
        if (paths.home / 'bin/yonder').is_file():
            yield TITLES['分享'] + ' ' + wishes.address(root, 'C0', '分享', target=form)


def perform(paths, db, cfg, op, form, target):
    root = paths.home / 'resident'
    now = int(time.time())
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
            ledger.cancel(db, ledger.check_target(db, target), now)
            result = target[0]
        elif op == '留下':
            ledger.ensure(db)
            ledger.record(db, None, now, '书桌', form['事物'])
            result = wishes.address(root, 'Q0', '书桌')
        elif op in ('项目', '新聊', '恢复'):
            item = form.get('项目')
            life.choose_project(db, cfg, paths, None if item == '回家' else item, new=op == '新聊', reset=op == '恢复')
            result = item or '默认地点和交谈'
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
    if mode == '!' and not head.startswith('⟬C0') and head != '来信':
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
            if (store.get(db, 'project') or {}).get('new'):
                print('每次醒来新开交谈')
            if cfg['wake_session']:
                print('默认接着聊的交谈', cfg['wake_session'])
            for op in ('建立', '留下', '项目', '交接', '便条'):
                path(TITLES[op], op)
            print("打开或填写 C 不实施。核对后，决定实施才在末尾单独加 '!'。")
        return 0
    # The adjacent reader asks only for paths. No question is evaluated here.
    if mode == '?' and head.startswith(('⟬U', '⟬M', '⟬R', '⟬Q')) and not head.startswith('⟬Q0'):
        choices = [dict(title=title, ref=wishes.address(root, 'C0', '建立', dict(当=head, 时机=when)))
                   for when, title in [('下一次', '等待下一个新答案'), ('每次', '留意每一个新答案')]]
        choices.append(dict(title='为它建立的安排', ref=wishes.address(root, 'Q0', '安排', dict(当=head))))
        print(json.dumps(choices))
        return 0
    if head == '来信' or head.startswith('⟬C0'):
        if head == '来信':
            op, form, target = '建立', json.load(sys.stdin), None
            if not isinstance(form, dict) or any(not isinstance(v, str) or not v.strip() for v in form.values()):
                raise ValueError('请核对来信中的做法。')
        else:
            op, form, target = references.lookup(root, head, 'C0')
        form = fill(op, form, changes)
        if mode == '!':
            perform(paths, db, cfg, op, form, target)
        else:
            text = '\n'.join(preview(paths, op, form, target, mode))
            print(json.dumps(dict(text=text, choice=effects.choice(form))) if head == '来信' else text)
    elif head.startswith('⟬Q0'):
        name, fields, target = references.lookup(root, head, 'Q0')
        if name in ('安排', '待办'):
            unknown = {k for k in changes if not field(k)}
        else:
            unknown = changes.keys() - ({'据'} if name == '试问' else set())
        if unknown:
            raise ValueError('请按安排的角色查找。')
        if mode == '?':
            print(head, '仍在等待的事情' if name == '待办' else name, display(fields | changes))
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
        pending = ledger.waiting(db)
        print(head, status(row, pending), f"· 第{row['version']}版")
        print(description(form))
        print('建立于', moments.instant(row['created']), '· 做法', row['command'])
        if row['active']:
            for line in progress(form, state):
                print(line)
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
