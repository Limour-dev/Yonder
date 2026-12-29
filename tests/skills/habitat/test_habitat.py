"""A standalone Habitat installation does not require a guild or third-party packages."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
import time
import unittest
from unittest.mock import patch
from urllib.parse import quote

from skills.habitat.scripts.backends.pi_web import PiWeb
from skills.habitat.scripts.residency.settings import SKILL
from tests.skills.habitat.web import pi_web

MODELS = '''handoff_models = ["deep"]
[models.daily]
provider = "local"
id = "small"
[models.deep]
provider = "remote"
id = "reasoning/v2"
thinking = "high"
'''


@unittest.skipUnless(hasattr(os, 'WNOWAIT') and hasattr(os, 'waitid'), 'requires POSIX waitid')
class Habitat(unittest.TestCase):
    def setUp(self):
        self.root = root = Path(self.enterContext(TemporaryDirectory()))
        installed = root / 'skills' / 'habitat'
        shutil.copytree(SKILL, installed, ignore=shutil.ignore_patterns('__pycache__'))
        self.project = root / 'project'
        self.project.mkdir()
        self.env = dict(HOME=str(root), PATH=os.pathsep.join([str(root), str(Path(sys.executable).parent), os.defpath]))
        self.entry = installed / 'habitat'

    def cli(self, *args, success=True, body=b''):
        named = args[0] in ('settle', 'visit') or args[:2] == ('list', 'residents') or (
            args[:2] == ('list', 'sessions') and len(args) > 2 and not args[2].startswith('-'))
        if args[0] == 'self':
            cmd = [self.home / 'bin/habitat', *args]
        elif named or args[0].startswith('--'):
            cmd = [self.entry, *args]
        else:
            cmd = [self.entry, '--home', self.home, *args]
        result = subprocess.run(cmd, cwd=self.project, env=self.env, input=body,
                                capture_output=True, timeout=15)
        self.assertEqual(result.returncode == 0, success, result.stderr)
        return result.stdout.strip()

    def settle(self, name, grants=''):
        home = Path(self.cli('settle', name).decode())
        self.home = home
        self.cli('init')
        with (home / 'resident/resident.toml').open('a') as cfg:
            cfg.write(grants)
        return home

    def test_home_language(self):
        import re
        home = self.settle('spring')
        self.cli('self', 'plan', '--sleep')

        def open_home(*args, success=True):
            result = subprocess.run([home / 'bin/habitat', *args], cwd=self.project, env=self.env,
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode == 0, success, result.stderr)
            return result.stdout

        def pick(label, text):
            return re.search(label + r'.*?(⟬[A-Z][0-9]+⟭)', text)[1]

        help_text = open_home('--help')
        self.assertIn('self', help_text)
        self.assertIn('书桌', help_text)
        self.assertNotIn('settle', help_text)
        self.assertNotIn('--home', help_text)

        projects = open_home(pick('可以前往的项目', open_home('?')))
        fresh = pick('回家 每次醒来新开交谈', projects)
        self.assertIn('尚未实施', open_home(fresh))
        self.assertFalse(json.loads(self.cli('self', 'conditions'))['new_session'])
        open_home(fresh, '!')
        self.assertTrue(json.loads(self.cli('self', 'conditions'))['new_session'])
        open_home(pick('恢复默认地点和交谈', projects), '!')
        self.assertFalse(json.loads(self.cli('self', 'conditions'))['new_session'])
        desk = pick('留给自己的东西', open_home())
        create = pick('建立一份安排', open_home('?'))
        pending = pick('仍在等待', open_home())
        form = pick('', open_home(create, '延时=2d', '事物=燕子', '便=留给我'))
        self.assertNotIn('燕子', open_home(pending))
        first, second = [pick('已建立', open_home(form, '!')) for _ in range(2)]
        self.assertNotEqual(first, second)
        change = pick('改变这份', open_home(first, '?'))
        stale = pick('结束这份', open_home(first, '?'))
        self.assertIn(first, open_home(change, '延时=1s', '!'))
        self.assertIn(first, open_home(pending, '便=留给我'))
        self.assertNotIn(first, open_home(pending, '便=唤醒我'))
        open_home(stale, '!', success=False)
        open_home(second, '!', success=False)
        open_home(create, '延时=1s', '每隔=2d', '!', success=False)
        open_home(create, '时间=明天', '!', success=False)
        stop = pick('结束这份', open_home(second, '?'))
        open_home(stop, '!')
        self.assertIn('已结束', open_home(second))
        time.sleep(1)
        self.cli('tick')
        self.assertNotIn('燕子', open_home(desk))
        self.cli('resume')
        self.assertEqual(self.cli('tick'), b'idle')
        self.cli('tick')
        self.assertEqual(open_home(desk).count('燕子'), 1)
        self.assertNotIn(first, open_home(pending))
        self.assertIn('已改变', open_home(pick('它的经历', open_home(first, '?'))))
        replay = pick('按现存答案试问', open_home(form, '?'))
        self.assertIn('可核对 1 条', open_home(replay, '据=' + first))
        self.assertEqual(open_home(desk).count('燕子'), 1)
        self.assertIn('第2版', open_home(desk))

    def test_waiting_is_not_authority_to_wake(self):
        from skills.habitat.scripts.residency import ledger, life, settings, store, wishes
        home = self.settle('autumn')
        self.cli('self', 'plan', '--sleep')
        self.cli('resume')
        now = int(time.time())
        root = home / 'resident'
        cfg = settings.config(root)
        paths = settings.Paths(home)
        with store.open_home(root) as db:
            for form in ({'延时': '1s'}, {'延时': '2s'}, {'勿扰至': str(now + 1000)}):
                with db:
                    wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                     wishes.prepare(paths, db, cfg, form, now), now)
            wishes.observe(paths, db, cfg, now + 10, lambda: False)
            self.assertEqual(len(ledger.outlook(db).pending), 2)
            self.assertEqual(self.cli('tick'), b'idle')
            self.assertEqual(life.conditions(db, cfg)['used_today'], 0)
            self.assertEqual(len(ledger.outlook(db).pending), 2)

    def test_last_swallow_is_known_only_after_year_end(self):
        from skills.habitat.scripts.residency import moments
        form = dict(年末='+08:00', 取='⟬Q1⟭', 最晚='时间')
        samples = {'取': dict(token='owner', roles=['时间'], rows=[dict(时间=date + 'T20:00+08:00')
                                                             for date in ('2030-10-03', '2031-01-01', '2030-09-27')])}
        rule, state = moments.start(form, 1900000000)
        self.assertEqual(moments.seed(rule, state, samples), {'时间'})
        end = state['due']
        self.assertEqual(moments.instant(end), '2030-12-31T16:00:00+00:00')
        self.assertEqual(rule.advance(state, end-1, samples), ([], False))
        self.assertEqual(rule.advance(state, end, samples), ([samples['取']['rows'][0]], False))
        self.assertEqual(moments.instant(state['due']), '2031-12-31T16:00:00+00:00')

    def test_wishes_can_establish_and_end_others(self):
        from skills.habitat.scripts.residency import ledger, settings, store, wishes
        root = self.settle('winter') / 'resident'
        self.cli('resume')
        cfg = settings.config(root)
        paths = settings.Paths(self.home)
        now = int(time.time())
        with store.open_home(root) as db:
            def establish(form):
                command = wishes.address(root, 'C0', '建立', form)
                state = wishes.prepare(paths, db, cfg, form, now)
                with db:
                    return wishes.establish(db, command, form, state, now)

            child = wishes.address(root, 'C0', '建立', dict(延时='1s', 便='留给我'))
            first = establish(dict(延时='1s', 便=child, 填事物='来自{这次.时间}'))
            last = establish(dict(延时='5h'))
            stop = wishes.address(root, 'C0', '结束', target=[last, 1])
            establish(dict(延时='1s', 便=stop))
            wishes.observe(paths, db, cfg, now + 1, lambda: False)
            self.assertFalse(ledger.get(db, first)['active'])
            self.assertFalse(ledger.get(db, last)['active'])
            self.assertEqual(db.execute('SELECT sum(active) FROM wishes').fetchone()[0], 1)
            wishes.observe(paths, db, cfg, now + 2, lambda: False)
            self.assertTrue(db.execute("SELECT detail FROM moments WHERE result='书桌'").fetchone()[0].startswith('来自'))

    def test_preparing_a_child_does_not_start_its_clock(self):
        from skills.habitat.scripts.residency import references, settings, store, wishes
        root = self.settle('nest') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        child = wishes.address(root, 'C0', '建立', dict(延时='1s', 便='留给我'))
        form = dict(延时='1s', 准备=child, 填事物='来自{这次.时间}')
        with store.open_home(root) as db:
            for extra in (dict(填便='⟬C9⟭'), dict(填延时='2s')):
                with self.assertRaisesRegex(ValueError, '子安排'):
                    wishes.prepare(paths, db, cfg, form | extra, 100)
            state = wishes.prepare(paths, db, cfg, form, 100)
            with db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form, state, 100)
            wishes.observe(paths, db, cfg, 101, lambda: False)
            self.assertEqual(db.execute('SELECT count(*) FROM wishes').fetchone()[0], 1)
            ref = db.execute("SELECT detail FROM moments WHERE result='书桌'").fetchone()[0]
            self.assertEqual(references.lookup(root, ref, 'C0')[1],
                             dict(延时='1s', 便='留给我', 事物='来自1970-01-01T00:01:41+00:00'))

    def test_a_draft_resumes_with_its_original_answer_and_permission(self):
        from skills.habitat.scripts.residency import language, settings, store, wishes
        root = self.settle('reed', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        form = dict(当='⟬Q2⟭', 准备='⟬C9⟭', 填正文='读读{这次.文献}')
        row = dict(文献='⟬D1⟭')
        page = dict(token='reader', rows=[], roles=['文献'])
        with store.open_home(root) as db, patch.object(wishes.harness, 'query') as query:
            query.side_effect = [page, dict(token='writer'), dict(page, rows=[row])]
            state = wishes.prepare(paths, db, cfg, form, 100)
            permit = query.call_args.kwargs
            self.assertTrue(permit['draft'])
            with db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form, state, 100)
            with patch.object(wishes.Visit, 'drain'):
                wishes.observe(paths, db, cfg, 101, lambda: False)
        with store.open_home(root) as db, patch.object(wishes.harness, 'query', return_value=dict(ref='⟬C10⟭')) as query:
            wishes.observe(paths, db, cfg, 102, lambda: False)
            query.assert_called_once()
            self.assertEqual(query.call_args.kwargs, permit | dict(mode='fulfil', token='writer', row=row,
                                                                   key=query.call_args.kwargs['key']))
            self.assertEqual(db.execute("SELECT detail FROM moments WHERE result='书桌'").fetchone()[0], '⟬C10⟭')
            # Keeping the same command keeps the fields, not the earlier decision.
            changed = language.fill('改变', form, dict(便='⟬C9⟭'))
            query.side_effect = [page, ValueError('不能代寄')]
            with self.assertRaisesRegex(ValueError, '不能代寄'):
                wishes.prepare(paths, db, cfg, changed, 103)
            self.assertEqual(query.call_args.kwargs, permit | dict(draft=False))

    def test_resuming_a_draft_cannot_turn_it_into_a_send(self):
        from skills.habitat.scripts.residency import settings, store, wishes
        root = self.settle('willow', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        form = dict(延时='1s', 准备='⟬C9⟭')
        with store.open_home(root) as db, patch.object(wishes.harness, 'query', return_value=dict(token='writer')) as query:
            state = wishes.prepare(paths, db, cfg, form, 100)
            with db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form, state, 100)
            with patch.object(wishes.Visit, 'drain'):
                wishes.observe(paths, db, cfg, 101, lambda: False)
            # A mismatched working copy names the very same C and member, but not the same decision.
            with db:
                db.execute('UPDATE wishes SET form=?', (json.dumps(dict(延时='1s', 便='⟬C9⟭')),))
            query.reset_mock()
            wishes.observe(paths, db, cfg, 102, lambda: False)
            query.assert_not_called()
            self.assertIn('做法', db.execute("SELECT detail FROM moments WHERE result='未实施'").fetchone()[0])

    def test_host_can_withdraw_permission_before_a_command_falls_due(self):
        from skills.habitat.scripts.residency import settings, store, wishes
        root = self.settle('bank', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        with store.open_home(root) as db, patch.object(wishes.harness, 'query', return_value=dict(token='owner')) as query:
            for form in (dict(延时='1s', 便='⟬C9⟭'), dict(延时='1s', 准备='⟬C9⟭')):
                state = wishes.prepare(paths, db, cfg, form, 100)
                with db:
                    wishes.establish(db, wishes.address(root, 'C0', '建立', form), form, state, 100)
            config = root / 'resident.toml'
            config.write_text(config.read_text().replace('future=true', 'future=false'))
            query.reset_mock()
            wishes.observe(paths, db, settings.config(root), 101, lambda: False)
            query.assert_not_called()
            self.assertEqual(db.execute("SELECT count(*) FROM moments WHERE result='未实施'").fetchone()[0], 2)

    def test_unclaimed_action_can_still_be_withdrawn(self):
        from skills.habitat.scripts.residency import ledger, settings, store, wishes
        root = self.settle('shore', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        form = dict(延时='1s', 便='⟬C9⟭')
        with store.open_home(root) as db, patch.object(wishes.harness, 'query', return_value=dict(token='owner')) as send:
            with db:
                ref = wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                       wishes.prepare(paths, db, cfg, form, 100), 100)
            with patch.object(wishes.Visit, 'drain'):  # Stopped after recording the answer, before claiming the action.
                wishes.observe(paths, db, cfg, 101, lambda: False)
            self.assertEqual(ledger.waiting(db), {1: '待实施'})
            with db:
                ledger.cancel(db, ledger.check_target(db, [ref, 1]), 102)
            wishes.observe(paths, db, cfg, 103, lambda: False)
            self.assertFalse(ledger.waiting(db))
            self.assertEqual(send.call_count, 1)  # Only the original permission check.

    def test_lost_reply_is_not_a_new_decision(self):
        from skills.habitat.scripts.residency import settings, store, wishes
        root = self.settle('island', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        cfg, paths = settings.config(root), settings.Paths(self.home)
        now = int(time.time())
        form = dict(延时='1s', 便='⟬C9⟭')
        with store.open_home(root) as db:
            with patch.object(wishes.harness, 'query', return_value=dict(token='member')):
                with db:
                    wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                     wishes.prepare(paths, db, cfg, form, now), now)
            with patch.object(wishes.harness, 'query', side_effect=OSError) as post:
                for tick in (1, 2, 3):
                    wishes.observe(paths, db, cfg, now + tick, lambda: False)
                post.assert_called_once()
                key = post.call_args.kwargs['key']
            self.assertEqual(db.execute("SELECT detail FROM moments WHERE result='结果不明'").fetchone()[0], key)

    def test_answer_identity_and_no_negative_inference_offline(self):
        from skills.habitat.scripts.residency import moments, settings, store, wishes
        home = self.settle('lake', '\nfuture=true\n')
        self.cli('resume')
        root = home / 'resident'
        cfg = settings.config(root)
        paths = settings.Paths(home)
        now = int(time.time())
        form = {'当': '⟬Q3⟭', '时机': '仍无', '期限': '7d', '便': '留给我', '事物': '无回音'}
        empty = dict(token='owner', rows=[], roles=['作者', '文献'])
        with store.open_home(root) as db:
            with patch.object(wishes.harness, 'query', return_value=empty), db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                 wishes.prepare(paths, db, cfg, form, now), now)
            with patch.object(wishes.harness, 'query', side_effect=ValueError):
                wishes.observe(paths, db, cfg, now + 700000, lambda: False)
            self.assertEqual(db.execute('SELECT active,error FROM wishes').fetchone()[:], (1, '暂时无法核对'))
            with patch.object(wishes.harness, 'query', return_value=empty):
                wishes.observe(paths, db, cfg, now + 700001, lambda: False)
            self.assertEqual(db.execute("SELECT detail FROM moments WHERE result='书桌'").fetchone()[0], '无回音')
        form = dict(当='⟬Q3⟭', 时机='每次', 按='作者')
        rule, state = moments.start(form, now)
        moments.seed(rule, state, {'当': empty})
        rows = [dict(作者='甲', 文献='春'), dict(作者='甲', 文献='夏'), dict(作者='乙', 文献='秋')]
        page = {'当': dict(empty, rows=rows)}
        self.assertEqual(rule.advance(state, now, page), ([rows[0], rows[2]], False))
        self.assertEqual(rule.advance(state, now, page), ([], False))

    def test_waiting_starts_with_the_first_observation(self):
        from skills.habitat.scripts.residency import moments
        first = dict(信件='⟬M1⟭')
        inbox = {'当': dict(token='me', rows=[first], roles=['信件'])}
        form = dict(当='⟬M3⟭', 时机='首次有')
        rule, state = moments.start(form, 100)
        moments.seed(rule, state, inbox)
        self.assertEqual(rule.advance(state, 101, {}), ([first], True))
        form.update(时机='仍无', 期限='1d')
        rule, state = moments.start(form, 100)
        moments.seed(rule, state, inbox)
        self.assertEqual(rule.advance(state, 90000, {}), ([], True))

    def test_trying_a_recipe_only_consults_the_main_question(self):
        from contextlib import redirect_stdout
        from io import StringIO
        from skills.habitat.scripts.residency import language, settings, wishes
        form = dict(当='⟬Q1⟭', 若作者='我', 并且='⟬U2⟭', 除非='⟬Q3⟭', 填正文='{这次.文献}')
        page = dict(me='甲', roles=['作者', '文献'], rows=[dict(作者='甲', 文献='春'), dict(作者='乙', 文献='夏')])
        with patch.object(wishes.harness, 'query', return_value=page) as query, redirect_stdout(StringIO()) as out:
            language.read_question(settings.Paths(self.root), None, dict(future=True, mail=False), '试问', form, {})
        query.assert_called_once_with(self.root, 'future', mode='sample', ref='⟬Q1⟭', token=None)
        self.assertIn('填正文="春"', out.getvalue())
        self.assertNotIn('夏', out.getvalue())

    def test_two_answers_survive_separate_visits_and_beat_a_timeout(self):
        from skills.habitat.scripts.residency import moments
        form = dict(当='⟬Q3⟭', 并且='⟬Q4⟭', 或延时='1h')
        empty = dict(token='me', roles=['作者'], rows=[])
        rule, state = moments.start(form, 100)
        self.assertEqual(moments.seed(rule, state, {'当': empty, '并且': empty}), set())
        first = {'当': dict(rows=[dict(作者='甲')]), '并且': empty}
        self.assertEqual(rule.advance(state, 200, first), ([], False))
        # Resume with the first answer gone and a new answer on each side.
        saved = json.dumps(state)
        rule = moments.trigger(form)
        second = {'当': dict(rows=[dict(作者='乙')]), '并且': dict(rows=[dict(作者='丙')])}
        self.assertEqual(rule.advance(json.loads(saved), 3700, second), ([dict(作者='甲', 另作者='丙')], True))
        self.assertEqual(rule.advance(json.loads(saved), 4000, first), ([dict(时间=moments.instant(3700))], True))

    def test_two_guilds_need_not_be_online_together(self):
        from skills.habitat.scripts.residency import settings, store, wishes
        root = self.settle('crossing', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        form = dict(当='⟬Q1⟭', 并且='⟬Q2⟭', 或延时='1h', 除非='⟬Q3⟭', 便='留给我', 名称='两岸都有了回音')
        empty = dict(roles=['作者'], rows=[])
        with store.open_home(root) as db, patch.object(wishes.harness, 'query') as query:
            query.side_effect = [dict(empty, token=t) for t in ('east', 'west', 'veto')]
            state = wishes.prepare(paths, db, cfg, form, 100)
            with db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form, state, 100)

        def visit(now, *replies):
            with store.open_home(root) as db, patch.object(wishes.harness, 'query', side_effect=replies) as query:
                wishes.observe(paths, db, cfg, now, lambda: False)
                return [call.kwargs['token'] for call in query.call_args_list]

        # Even at the deadline, a failed observation isn't silence. Keep the other answer.
        west = dict(empty, token='west', rows=[dict(作者='乙')])
        self.assertEqual(visit(3700, OSError(), west), ['east', 'west'])
        opened = self.cli('self', 'open', '⟬W1⟭').decode()
        self.assertIn('已等到 ⟬Q2⟭　作者="乙"', opened)
        self.assertIn('还在等 ⟬Q1⟭', opened)
        config = root / 'resident.toml'
        granted = config.read_text()
        config.write_text(granted.replace('future=true', 'future=false'))
        cfg = settings.config(root)
        self.assertEqual(visit(3701), [])
        config.write_text(granted)
        cfg = settings.config(root)
        east = dict(empty, token='east', rows=[dict(作者='甲')])
        self.assertEqual(visit(3702, east, OSError()), ['east', 'veto'])
        opened = self.cli('self', 'open', '⟬W1⟭').decode()
        self.assertIn('还须核对 除非=⟬Q3⟭', opened)
        self.assertNotIn('到期', opened)
        with store.open_home(root) as db:
            self.assertEqual(db.execute('SELECT active,error FROM wishes').fetchone()[:], (1, '暂时无法核对'))
            self.assertEqual(db.execute('SELECT count(*) FROM moments').fetchone()[0], 1)
        self.assertEqual(visit(3703, dict(empty, token='veto')), ['veto'])
        with store.open_home(root) as db:
            answer, = db.execute("SELECT answer FROM moments WHERE result='书桌'").fetchone()
            self.assertEqual(json.loads(answer), dict(作者='甲', 另作者='乙'))

    def test_change_counts_are_the_answer_not_the_original_columns(self):
        from skills.habitat.scripts.residency import moments
        form = dict(当='⟬Q3⟭', 时机='变化', 按='作者')
        first = dict(token='me', roles=['作者', '文献'], rows=[dict(作者='甲', 文献='春')])
        rule, state = moments.start(form, 100)
        self.assertEqual(moments.seed(rule, state, {'当': first}), {'新增', '消失'})
        self.assertEqual(rule.advance(state, 101, {'当': dict(rows=[dict(作者='甲', 文献='冬')])}), ([], False))
        self.assertEqual(rule.advance(state, 102, {'当': dict(rows=[])}), ([dict(新增='0', 消失='1')], False))
        self.assertEqual(rule.advance(state, 103, {'当': first}), ([dict(新增='1', 消失='0')], False))

    def test_a_veto_does_not_erase_the_occasion(self):
        from skills.habitat.scripts.residency import settings, store, wishes
        root = self.settle('quiet', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        form = dict(当='⟬Q8⟭', 除非='⟬Q9⟭', 便='留给我', 事物='{这次.文献}')
        empty = dict(token='me', rows=[], roles=['文献'])
        full = dict(empty, rows=[dict(文献='⟬D1⟭')])
        with store.open_home(root) as db, patch.object(wishes.harness, 'query', return_value=empty) as query:
            with db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form,
                                 wishes.prepare(paths, db, cfg, form, 100), 100)
            query.return_value = full
            wishes.observe(paths, db, cfg, 101, lambda: False)
            event = db.execute('SELECT answer,result FROM moments ORDER BY id DESC').fetchone()
            self.assertEqual((json.loads(event[0]), event[1]), (full['rows'][0], '已跳过'))
            self.assertFalse(db.execute('SELECT active FROM wishes').fetchone()[0])

    def test_failed_veto_does_not_consume_a_change(self):
        from skills.habitat.scripts.residency import settings, store, wishes
        root = self.settle('tide', '\nfuture=true\n') / 'resident'
        self.cli('resume')
        paths, cfg = settings.Paths(self.home), settings.config(root)
        form = dict(当='⟬Q1⟭', 时机='变化', 除非='⟬Q2⟭', 便='留给我', 事物='新增{这次.新增}')
        empty = dict(token='reader', rows=[], roles=['文献'])
        full = dict(empty, rows=[dict(文献='⟬D1⟭')])
        with store.open_home(root) as db, patch.object(wishes.harness, 'query') as query:
            query.side_effect = [empty, empty, empty, full, OSError(), full, empty]
            state = wishes.prepare(paths, db, cfg, form, 100)
            with db:
                wishes.establish(db, wishes.address(root, 'C0', '建立', form), form, state, 100)
            wishes.observe(paths, db, cfg, 101, lambda: False)
            self.assertEqual(query.call_count, 3)  # No change, no veto to check.
            wishes.observe(paths, db, cfg, 102, lambda: False)
            self.assertEqual(db.execute('SELECT count(*) FROM moments').fetchone()[0], 1)
            wishes.observe(paths, db, cfg, 103, lambda: False)
            self.assertEqual(db.execute("SELECT detail FROM moments WHERE result='书桌'").fetchone()[0], '新增1')

    def test_installed_backend_contract(self):
        # A non-HTTP backend in the test Skill copy knows neither the worker
        # protocol nor how a greeting or receipt is assembled.
        scripts = self.entry.parent / 'scripts'
        (scripts / 'backends/local.py').write_text('''
import json
import os


class Local:
    def __init__(self, config_dir):
        self.config_dir = config_dir
        self.target = (config_dir / 'destination').read_text()

    def probe(self):
        assert 'HABITAT_PROMPT' not in os.environ
        if self.target == 'move':
            (self.config_dir / 'destination').write_text('ready')
            return 'ready'
        return self.target

    def create(self, cwd, message, *, model=None):
        assert model is None
        assert self.target == 'ready'
        assert not {'YONDER_DELIVERY', 'YONDER_HOME', 'HABITAT_PROMPT', 'UNRELATED'} & os.environ.keys()
        with (self.config_dir / 'turns').open('a') as stream:
            print(json.dumps([str(cwd), message]), file=stream)
        return 'started'

    def wait(self, session_id):
        with (self.config_dir / 'turns').open('a') as stream:
            print(json.dumps(session_id), file=stream)
''')
        with (scripts / 'residency/delivery.py').open('a') as registry:
            registry.write("\nfrom ..backends.local import Local\nBACKENDS['local'] = Local\n")
        home = self.settle('Alice')
        root = home / 'resident'
        selector = root / 'backend'
        selector.write_text('local\n')
        selector.chmod(0o600)
        target, turns = root / 'destination', root / 'turns'
        target.write_text('busy')
        self.env.update(YONDER_DELIVERY='stale', UNRELATED='private')
        run = self.cli
        with pi_web(root) as (_, calls):
            self.assertIn(b'local not contacted', run('check'))
            run('resume')
            before = run('status')
            self.assertEqual(run('tick'), b'backend_busy')
            target.write_text('accepted')  # Not a valid probe result.
            self.assertEqual(run('visit', 'Alice', success=False), b'backend_unknown')
            target.write_text('move')
            self.assertEqual(run('tick'), b'idle')
            self.assertFalse(turns.exists())
            self.assertEqual(run('visit', 'Alice', '--workspace', self.project), 'accepted ⟬T1⟭'.encode())
            self.assertEqual(run('status'), before)
            self.assertEqual(run('tick'), b'ok')
            self.assertFalse(calls)
        visit, wake, waited = map(json.loads, turns.read_text().splitlines())
        self.assertEqual(waited, 'started')
        self.assertEqual(visit[0], str(self.project))
        self.assertEqual(wake[0], str(home))
        self.assertIn('拜访', visit[1])
        self.assertIn('定时唤醒', wake[1])
        self.assertNotIn('handoff', wake[1])
        for _, prompt in (visit, wake):
            self.assertIn(str(home), prompt)
            self.assertNotIn('stale', prompt)

    def test_backend_selection_is_host_only(self):
        home = self.settle('Alice')
        root = home / 'resident'
        selector = root / 'backend'
        with pi_web(root) as (_, calls):
            selector.write_text('../project')
            selector.chmod(0o600)
            self.cli('check', success=False)
            self.cli('visit', 'Alice', success=False)
            selector.write_text('pi-web')
            selector.chmod(0o644)
            self.cli('check', success=False)
            selector.unlink()
            decoy = self.project / 'backend'
            decoy.write_text('pi-web')
            decoy.chmod(0o600)
            selector.symlink_to(decoy)
            self.cli('visit', 'Alice', success=False)
            self.assertFalse(calls)

    def test_sessions_and_targeted_messages(self):
        import fcntl
        run = self.cli
        home = self.settle('Alice')
        root = home / 'resident'
        before = run('status')
        with pi_web(root) as (web, calls):
            web.sessions = [dict(id='idle', cwd=str(home), firstMessage='private', path='private'),
                            dict(id='active', cwd=str(self.project), name='Workshop', modified='2026-01-01T00:00:00Z'),
                            dict(id='input', cwd=str(self.project)), dict(id='child', cwd=str(home))]
            web.running = (200, dict(runningSessionIds=['active', 'input'], awaitingInputSessionIds=['input'],
                                     subagentsActiveSessionIds=['child']))
            items = json.loads(run('list', 'sessions', 'Alice'))
            self.assertEqual([r['status'] for r in items], ['idle', 'running', 'awaiting_input', 'subagents'])
            self.assertNotIn('private', str(items))
            self.assertEqual(items[1]['title'], 'Workshop')
            idle, active, waiting, child = [r['code'] for r in items]
            self.assertEqual(idle, '⟬T1⟭')
            self.assertEqual(set(items[0]), {'code', 'cwd', 'status', 'title', 'modified'})
            self.assertEqual(json.loads(run('list', 'sessions', '--session', active)), [items[1]])
            web.sessions.reverse()
            self.assertEqual(json.loads(run('list', 'sessions', 'Alice')), items[::-1])
            self.assertFalse(web.received.is_set())
            web.acceptance = {'success': True, 'data': None}
            visit = ('visit', 'Alice', '--session')
            for sid, mode in [(idle, 'steer'), (active, 'prompt'), (waiting, 'steer'), (child, 'prompt')]:
                self.assertEqual(run(*visit, sid, '--mode', mode, body=b'test', success=False), b'backend_busy')
            for sid in ('idle', '../new', 'new', '⟬T999⟭', '⟬T01⟭', '⟬A1⟭', '⟬T9223372036854775808⟭'):
                run(*visit, sid, body=b'test', success=False)
            run(*visit, idle, '--workspace', self.project, body=b'test', success=False)
            run(*visit, idle, success=False)
            self.assertFalse(web.received.is_set())
            self.assertEqual(run(*visit, idle, body=b'continue'), f'accepted {idle}'.encode())
            self.assertEqual(calls[-1][0], '/api/agent/idle')
            self.assertEqual(calls[-1][2], {'type': 'prompt', 'message': 'continue'})
            # An automatic wake may hold the clock while the host steers its session.
            with (root / 'clock.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                for mode in ('steer', 'follow_up'):
                    web.received.clear()
                    message = '换个方向\n保留上下文。'
                    self.assertEqual(run(*visit, active, '--mode', mode, body=message.encode()),
                                     f'accepted {active}'.encode())
                    self.assertEqual(calls[-1][0], '/api/agent/active')
                    self.assertEqual(calls[-1][2], {'type': mode, 'message': message})
            web.received.clear()
            web.acceptance = {'success': True, 'data': {'accepted': False}}
            run(*visit, idle, body=b'once', success=False)
            self.assertEqual([c[0] for c in calls if len(c) == 3],
                             ['/api/agent/idle', '/api/agent/active', '/api/agent/active', '/api/agent/idle'])
            self.assertEqual(run('status'), before)

    def test_session_code_pins_route_even_if_another_instance_reuses_the_id(self):
        run = self.cli
        home = self.settle('Alice')
        root = home / 'resident'
        with pi_web(root) as (first, original):
            first.sessions = [dict(id='test', cwd=str(home))]
            code = run('visit', 'Alice').decode().split()[1]
            self.assertEqual(json.loads(run('list', 'sessions'))[0]['code'], code)
            config = root / 'resident.toml'
            config.write_text(config.read_text() + f'wake_session="{code}"\n')
            run('check')
            run('resume')
            first.sessions[0]['cwd'] = str(self.project)
            run('list', 'sessions', '--session', code, success=False)
            run('visit', 'Alice', '--session', code, body=b'private', success=False)
            self.assertNotEqual(json.loads(run('list', 'sessions'))[0]['code'], code)
            self.assertEqual([c[0] for c in original if len(c) == 3], ['/api/agent/new'])
            with pi_web(root) as (second, calls):
                second.sessions = [dict(id='test', cwd=str(home))]
                run('check', success=False)
                run('list', 'sessions', '--session', code, success=False)
                run('visit', 'Alice', '--session', code, body=b'private', success=False)
                run('tick', success=False)
                self.assertEqual(json.loads(run('status'))['used'], 0)
                self.assertFalse(calls)
                self.assertNotEqual(json.loads(run('list', 'sessions'))[0]['code'], code)
                self.assertFalse(second.received.is_set())

    def test_missing_or_public_book_cannot_reassign_existing_codes(self):
        home = self.settle('Alice')
        root = home / 'resident'
        with pi_web(root) as (web, _):
            web.sessions = [dict(id='first', cwd=str(home))]
            code = json.loads(self.cli('list', 'sessions'))[0]['code']
            book = root / 'references/codes.db'
            self.assertEqual(book.stat().st_mode & 0o777, 0o600)
            book.chmod(0o644)
            self.cli('visit', 'Alice', '--session', code, body=b'private', success=False)
            book.unlink()
            web.sessions = [dict(id='next', cwd=str(home))]
            self.cli('list', 'sessions', success=False)
            self.assertFalse(book.exists())
            self.assertFalse(web.received.is_set())

    def test_wake_steers_only_matching_session(self):
        home = self.settle('Alice')
        run = self.cli
        with pi_web(home / 'resident') as (web, calls):
            web.sessions = [dict(id='test', cwd=str(home))]
            code = json.loads(run('list', 'sessions'))[0]['code']
            with (home / 'resident/resident.toml').open('a') as cfg:
                cfg.write(f'wake_session="{code}"\nwake_mode="steer"\n')
            self.assertEqual(json.loads(run('self', 'conditions'))['wake_session'], code)
            run('resume')
            web.sessions[0]['cwd'] = str(self.project)
            self.assertEqual(run('tick'), b'backend_unknown')
            web.sessions[0]['cwd'] = str(home)
            self.assertEqual(run('tick'), b'backend_busy')
            self.assertEqual(json.loads(run('status'))['used'], 0)
            self.assertFalse(web.received.is_set())
            web.running = (200, web.idle | {'runningSessionIds': ['test', 'other']})
            web.after = (200, web.idle | {'runningSessionIds': ['other']})
            self.assertEqual(run('tick'), b'ok')
            post, = [c for c in calls if len(c) == 3]
            self.assertEqual((post[0], post[2]['type']), ('/api/agent/test', 'steer'))
            self.assertIn('定时唤醒', post[2]['message'])
            self.assertEqual(json.loads(run('status'))['used'], 1)

    def test_model_discovery(self):
        run = self.cli
        home = self.settle('Ada', f'[projects]\nsea="{self.project}"\n')
        run('self', 'project', 'sea')
        before = run('status')
        query = '?cwd=' + quote(str(self.project), safe='')
        grants, picker = '/api/models/enabled' + query, '/api/models' + query
        with pi_web(home / 'resident') as (web, calls):
            web.authenticated = False
            self.assertFalse(run('list', 'models', success=False))
            self.assertEqual(len(calls), 1)
            web.authenticated = True
            web.model_routes[grants] = (200, dict(enabledTotal=1, settingsPath='private', providers=[
                dict(id='p', name='Label', models=[dict(id='a/b', enabled=False)]),
                dict(id='q', models=[dict(id='a/b', name='Example', enabled=True, contextWindow=4096,
                                          thinkingPin='low', apiKey='private')])]))
            self.assertFalse(run('list', 'models', success=False))  # missing picker, no fallback to all models
            web.model_routes[picker] = (200, dict(
                modelList=[dict(provider='p', id='a/b'), dict(provider='q', id='a/b', input=['text'])],
                defaultModel=dict(provider='q', modelId='a/b'), defaultThinkingLevel='low',
                thinkingLevels={'p:a/b': ['max'], 'q:a/b': ['low', 'high']}))
            calls.clear()
            self.assertEqual(json.loads(run('list', 'models')), dict(scopeWarning=False, models=[
                dict(provider='q', id='a/b', name='Example', contextWindow=4096, input=['text'],
                     thinkingLevels=['low', 'high'], thinkingPin='low', default=True, defaultThinkingLevel='low')]))
            self.assertEqual(calls, [(path, 'Basic cGk6dGVzdA==') for path in ('/api/web-auth', grants, picker)])
            self.assertEqual(run('status'), before)
            self.assertFalse(web.received.is_set())

    def test_handoff_from_active_wake(self):
        home = self.settle('Ada', 'wake_model="daily"\n' + MODELS)
        config = home / 'resident/resident.toml'
        config.write_text(config.read_text().replace('minimum = 300', 'minimum = 1'))
        run = self.cli
        note = '换个角度.md'
        (home / note).write_text('private working notes')
        conditions = json.loads(run('self', 'conditions'))
        self.assertEqual(conditions['wake_model'], 'daily')
        self.assertEqual(conditions['handoff_models'], ['deep'])
        run('resume')
        with pi_web(home / 'resident') as (web, calls):
            def prepare(_):
                # The current wake still holds clock.lock. Queue, don't start a nested session.
                run('self', 'plan', '--sleep', '--after', '2d')
                run('self', 'handoff', 'deep', note)

            web.on_prompt = prepare
            web.acceptance['model'] = {'provider': 'local', 'modelId': 'small'}
            self.assertEqual(run('tick'), b'ok')
            web.on_prompt = None
            pending = json.loads(run('self', 'conditions'))
            self.assertTrue(pending['handoff']['active'])
            self.assertGreater(pending['plan']['at'], pending['timer'])
            self.assertEqual(pending['used_today'], 1)
            time.sleep(max(0, pending['eligible_at'] - time.time()))
            web.authenticated = False
            self.assertEqual(run('tick'), b'backend_unknown')
            self.assertTrue(json.loads(run('status'))['handoff_pending'])
            web.authenticated = True
            web.acceptance.update(model={'provider': 'remote', 'modelId': 'reasoning/v2'}, thinkingLevel='high')
            self.assertEqual(run('tick'), b'ok')
            first, second = [c[2] for c in calls if len(c) == 3]
            self.assertEqual((first['provider'], first['modelId']), ('local', 'small'))
            self.assertNotIn('thinkingLevel', first)
            self.assertEqual((second['provider'], second['modelId'], second['thinkingLevel']),
                             ('remote', 'reasoning/v2', 'high'))
            self.assertIn('本轮：daily（local/small）', first['message'])
            self.assertIn('交接给：deep', first['message'])
            self.assertIn('bin/habitat self handoff', first['message'])
            self.assertIn('本轮：deep（remote/reasoning/v2 · high）', second['message'])
            self.assertIn(note, second['message'])
            self.assertNotIn('private working notes', second['message'])
            after = json.loads(run('self', 'conditions'))
            self.assertIsNone(after['handoff'])
            self.assertEqual(after['timer'], pending['plan']['at'])
            self.assertEqual(json.loads(run('status'))['wake_model'], 'daily')
            self.assertEqual(run('tick'), b'idle')

    def test_handoff_grant_and_once_only_delivery(self):
        home = self.settle('Ada', 'wake_session="⟬T1⟭"\nwake_mode="steer"\n' + MODELS)
        root = home / 'resident'
        run = self.cli
        for model, note in [('daily', 'ok'), ('deep', '/tmp/note'), ('deep', 'resident/key'), ('deep', '../note')]:
            run('self', 'handoff', model, note, success=False)
        run('self', 'handoff', 'deep', 'notes/one')
        run('self', 'handoff', '--cancel')
        self.assertIsNone(json.loads(run('self', 'conditions'))['handoff'])
        run('self', 'handoff', 'deep', 'notes/two')
        config = root / 'resident.toml'
        config.write_text(config.read_text().replace('reasoning/v2', 'another'))
        self.assertFalse(json.loads(run('self', 'conditions'))['handoff']['active'])
        run('self', 'handoff', 'deep', 'notes/three')
        run('self', 'plan', '--quiet-until', '2038-01-01T00:00Z')
        run('resume')
        with pi_web(root) as (web, calls):
            self.assertEqual(run('tick'), b'idle')
            self.assertFalse(calls)
            run('self', 'plan', '--quiet-until', '0')
            web.acceptance.update(model={'provider': 'remote', 'modelId': 'wrong'}, thinkingLevel='high')
            self.assertEqual(run('tick', success=False), b'failed')
            post, = [c for c in calls if len(c) == 3]
            self.assertEqual((post[0], post[2]['type'], post[2]['modelId']), ('/api/agent/new', 'prompt', 'another'))
            self.assertIn('notes/three', post[2]['message'])
            after = json.loads(run('self', 'conditions'))
            self.assertIsNone(after['handoff'])
            self.assertEqual(after['used_today'], 1)

    def test_model_selection_only_for_new_sessions(self):
        home = self.settle('Ada', MODELS)
        run = self.cli
        root = home / 'resident'
        config = root / 'resident.toml'
        original = config.read_text()
        for bad in ['wake_model="unknown"\n' + MODELS, 'wake_model="daily"\nwake_session="⟬T1⟭"\n' + MODELS,
                    'wake_session="existing"\n' + MODELS,
                    'handoff_models=["unknown"]\n', '[models.test]\nprovider="local"\n',
                    '[models.test]\nprovider="local"\nid="test"\nthinking="higher"\n']:
            config.write_text(original.removesuffix(MODELS) + bad)
            run('check', success=False)
        config.write_text(original)
        with pi_web(root) as (web, calls):
            run('visit', 'Ada', '--model', 'unknown', success=False)
            run('visit', 'Ada', '--model', 'daily', '--session', '⟬T1⟭', body=b'hello', success=False)
            self.assertFalse(calls)
            web.acceptance['model'] = {'provider': 'local', 'modelId': 'small'}
            self.assertEqual(run('visit', 'Ada', '--model', 'daily'), 'accepted ⟬T1⟭'.encode())
            self.assertEqual(calls[-1][2]['modelId'], 'small')

    def test_independent_plans(self):
        self.settle('Dawn', 'wake_check=["/usr/bin/false"]\n')
        run = self.cli

        def plan(*args):
            return json.loads(run('self', 'plan', *args))

        regular = plan('--every', '2d', '--on', 'check')
        self.assertEqual(regular['interval'], 172800)
        self.assertNotEqual(regular['host_interval'], regular['interval'])
        appointment = plan('--after', '8h')
        quiet = plan('--quiet-until', '2030-01-02T09:00+08:00')
        self.assertEqual(quiet['timer'], appointment['timer'])
        self.assertEqual(quiet['plan']['on'], ['check'])
        self.assertEqual(quiet['plan']['every'], 172800)
        self.assertEqual(quiet['plan']['quiet_until'], plan('--quiet-until', '2030-01-02T01:00Z')['plan']['quiet_until'])
        run('self', 'plan', '--quiet-until', '2030-01-02T09:00', success=False)
        self.assertEqual(plan('--after', 'cancel')['timer'], regular['timer'])
        self.assertIsNone(plan('--sleep', '--off', 'check')['eligible_at'])
        status = json.loads(run('status'))
        self.assertIsNone(status['due'])
        self.assertIsNone(status['eligible_at'])
        self.assertTrue(plan('--after', '30m')['plan']['sleep'])
        self.assertEqual(plan('--quiet-until', '0')['plan']['quiet_until'], 0)

    def test_empty_home_and_a_day_off(self):
        home = self.settle('Birch', 'model="local"\ntools=["reader"]\ndaily_limit=1\n')
        (home / 'yesterday').write_text('first snow')
        run = self.cli
        now = json.loads(run('self', 'conditions'))['now']
        run('resume')
        seen = []

        def arrive(body):
            seen.append(Path(body['cwd'], 'yesterday').read_text())
            run('self', 'plan', '--after', '5')

        with pi_web(home / 'resident', arrive) as (_, calls):
            run('self', 'plan', '--quiet-until', str(now + 600))
            self.assertEqual(run('tick'), b'idle')
            self.assertEqual(run('visit', 'Birch', success=False), b'quiet')
            run('self', 'plan', '--sleep')
            self.assertEqual(run('tick'), b'idle')
            self.assertFalse(calls)
            self.assertTrue(json.loads(run('self', 'plan'))['plan']['sleep'])
            run('self', 'plan', '--reset', '--sleep', success=False)
            reset = json.loads(run('self', 'plan', '--reset'))
            self.assertGreaterEqual(reset['timer'], now)
            self.assertEqual(run('tick'), b'ok')
            self.assertEqual(seen, ['first snow'])
            prompt, = [c[2]['message'] for c in calls if c[0] == '/api/agent/new']
            self.assertNotIn('snow', prompt)
            self.assertNotIn('yesterday', prompt)
        conditions = json.loads(run('self', 'conditions'))
        self.assertEqual(conditions['tools'], ['reader'])
        self.assertEqual(conditions['timer'], conditions['plan']['at'])
        self.assertGreater(conditions['eligible_at'], conditions['timer'])
        self.assertEqual(conditions['used_today'], 1)
        self.assertEqual(run('tick'), b'idle')

    def test_life_before_a_clock(self):
        run = self.cli

        def settle(name):
            self.home = Path(run('settle', name).decode())
            with (self.home / 'resident/resident.toml').open('a') as stream:
                stream.write(f'post=true\n[projects]\nsea="{self.project}"\n')
            return self.home

        alice = settle('Alice')
        run('self', 'request', body=b'Where is the library?')
        run('self', 'project', 'sea')
        run('self', 'plan', '--sleep', '--quiet-until', str(int(time.time()) + 600))
        self.assertEqual(run('visit', 'Alice', success=False), b'quiet')
        run('self', 'create', 'address', success=False)
        run('self', 'send', body=b'not a route', success=False)
        self.assertIsNone(json.loads(run('self', 'plan'))['clock'])
        run('init')
        view = json.loads(run('self', 'conditions'))
        self.assertEqual(view['project'], 'sea')
        self.assertTrue(view['paused'] and view['plan']['sleep'])
        self.assertEqual(json.loads(run('request')), 'Where is the library?')
        self.assertEqual(json.loads(run('self', 'list', 'letters')), [])

    def test_session_and_project_must_agree(self):
        run = self.cli
        home = self.settle('Alice', f'[projects]\nsea="{self.project}"\n')
        root = home / 'resident'
        with pi_web(root) as (web, calls):
            web.sessions = [dict(id='test', cwd=str(home))]
            code = json.loads(run('list', 'sessions'))[0]['code']
            calls.clear()
            run('self', 'project', 'sea')
            path = root / 'resident.toml'
            path.write_text(f'wake_session="{code}"\n' + path.read_text())
            run('check', success=False)
            run('resume')
            run('tick', success=False)
            self.assertEqual(json.loads(run('status'))['used'], 0)
            run('self', 'project')
            run('self', 'project', 'sea', success=False)
            self.assertIsNone(json.loads(run('self', 'conditions'))['project'])
            run('check')
            self.assertFalse(calls)

    def test_resident_can_start_fresh_and_return_to_the_configured_conversation(self):
        run = self.cli
        home = self.settle('Alice', f'[projects]\nsea="{self.project}"\n')
        root = home / 'resident'
        with pi_web(root) as (web, calls):
            web.sessions = [dict(id='test', cwd=str(home))]
            code = json.loads(run('list', 'sessions'))[0]['code']
            config = root / 'resident.toml'
            original = f'wake_session="{code}"\nwake_mode="follow_up"\n' + config.read_text()
            config.write_text(original)
            calls.clear()
            view = json.loads(run('self', 'project', 'sea', '--new'))
            self.assertTrue(view['new_session'])
            self.assertIsNone(view['wake_session'])
            run('self', 'project', 'missing', '--new', success=False)
            run('self', 'project', 'sea', '--reset', success=False)
            run('check')
            run('resume')
            self.assertFalse(calls)
            self.assertEqual(run('tick'), b'ok')
            post, = [c for c in calls if len(c) == 3]
            self.assertEqual((post[0], post[2]['cwd']), ('/api/agent/new', str(self.project)))
            self.assertTrue(json.loads(run('self', 'conditions'))['new_session'])
            view = json.loads(run('self', 'project', '--reset'))
            self.assertEqual(view['wake_session'], code)
            self.assertFalse(view['new_session'])
            self.assertIsNone(view['project'])
            self.assertEqual(config.read_text(), original)

    def test_unobserved_turn_is_not_success(self):
        backend = PiWeb(self.root)
        with patch.object(backend, '_activity', return_value={'unrelated': 'running'}), \
             patch('skills.habitat.scripts.backends.pi_web.time') as timer:
            timer.monotonic.side_effect = [0, 1, 11]
            with self.assertRaisesRegex(ValueError, 'activity not observed'):
                backend.wait('test')

    def test_init_does_not_replace_a_missing_identity(self):
        self.home = Path(self.cli('settle', 'Alice').decode())
        root = self.home / 'resident'
        (root / 'resident.db').unlink()
        (root / 'resident.toml').unlink()
        self.cli('init', success=False)
        self.assertFalse((root / 'resident.db').exists())
        self.assertFalse((root / 'resident.toml').exists())

    def test_private_archive(self):
        from skills.habitat.scripts.residency import store
        import sqlite3
        alice = self.settle('Alice')
        with store.open_home(alice / 'resident', readonly=True) as db:
            owner = store.identity(db)
        path = alice.parent.parent / '.habitat-post.db'
        path.touch(mode=0o600)
        db = sqlite3.connect(path)
        with db:
            db.execute('CREATE TABLE letters(id TEXT, owner TEXT, handle TEXT, body TEXT)')
            db.execute('INSERT INTO letters VALUES (?,?,?,?)', ('a' * 32, owner, 'old', 'first snow'))
        db.close()
        item, = json.loads(self.cli('self', 'list', 'letters'))
        self.assertEqual(json.loads(self.cli('self', 'read', item['letter'])), 'first snow')
        self.settle('Bob')
        self.assertEqual(json.loads(self.cli('self', 'list', 'letters')), [])
        self.cli('self', 'read', item['letter'], success=False)

    def test_choice_not_a_grant(self):
        run = self.cli
        home = self.settle('Alice', f'[projects]\nsea="{self.project}"\n')
        run('self', 'create', 'address', success=False)
        run('self', 'plan', '--on', 'unlisted', success=False)
        run('self', 'project', self.project, success=False)
        run('self', 'request', body=b'Could Birch settle here?')
        self.assertEqual(run('list', 'residents'), b'Alice')
        self.assertEqual(json.loads(run('request')), 'Could Birch settle here?')
        guest = Path(run('settle', 'Birch').decode())
        self.home = guest
        self.assertIsNone(json.loads(run('self', 'conditions'))['clock'])
        self.home = home
        self.assertNotIn(str(self.project), run('self', 'conditions').decode())
        run('self', 'project', 'sea')
        run('resume')
        with pi_web(home / 'resident') as (_, calls):
            self.assertEqual(run('tick'), b'ok')
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(self.project))
            self.assertNotIn('Birch', body['message'])
        run('self', 'project')
        self.assertIsNone(json.loads(run('self', 'conditions'))['project'])

    def test_wake_notice_leads_to_the_home_without_yonder(self):
        from skills.habitat.scripts.residency import harness, settings
        home = self.settle('海 风')
        prompt = harness.wake_prompt(settings.Paths(home), '定时唤醒', settings.config(home / 'resident'),
                                     notice='等到了 · ⟬W1⟭')
        self.assertIn(f"'{home}/bin/habitat'", prompt)
        self.assertNotIn('bin/yonder', prompt)

    def test_home_entry_only_accepts_self(self):
        home = self.settle('海 风', 'model="local"\n')
        self.env.update(HABITAT_HOME='/unavailable', YONDER_HOME='/unavailable', PATH='/unavailable')
        self.assertEqual(json.loads(self.cli('self', 'conditions'))['model'], 'local')
        for command in (['pause'], ['settle', 'Bob'], ['--home', str(home), 'self', 'conditions']):
            result = subprocess.run([home / 'bin/habitat', *command], cwd=self.project, env={}, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
        self.assertFalse((home / 'bin/yonder').exists())

    def test_settle_and_meet_again(self):
        run = self.cli
        base = self.root / '.habitat'
        self.assertEqual(run('list', 'residents'), b'')
        self.assertFalse(base.exists())
        self.env.update(YONDER_HOME='/unavailable', HABITAT_HOME='/unavailable', YONDER_DELIVERY='stale')
        alice = base / '白桦'
        self.assertEqual(run('settle', '白桦').decode(), str(alice))
        private = alice / 'resident'
        for directory in (base, alice, private):
            self.assertEqual(directory.stat().st_mode & 0o777, 0o700)
        self.home = alice
        self.assertIsNone(json.loads(run('self', 'conditions'))['clock'])
        run('status', success=False)
        letter = alice / '冬天' / '第一场雪'
        letter.parent.mkdir()
        letter.write_text('给明天的我')
        run('settle', '白桦', success=False)
        run('settle', 'Bob 🌙')
        self.assertEqual(run('list', 'residents').decode().splitlines(), ['Bob 🌙', '白桦'])
        with pi_web(private) as (web, calls):
            web.turn = []  # Wait only for acceptance; the visitor continues in the web UI.
            for where, args, code in [(self.project, ('--workspace', self.project), '⟬T1⟭'), (alice, (), '⟬T2⟭')]:
                self.assertEqual(run('visit', '白桦', *args).decode(), f'accepted {code}')
                _, auth, body = calls[-1]
                self.assertEqual(auth, 'Basic cGk6dGVzdA==')
                self.assertEqual(body['cwd'], str(where))
                self.assertIn(str(alice), body['message'])
                for secret in ('冬天', '给明天的我', 'bob', 'stale', 'yonder'):
                    self.assertNotIn(secret, body['message'].lower())
        run('resume', success=False)
        self.assertEqual(letter.read_text(), '给明天的我')

    def test_keep_homes_separate(self):
        run = self.cli
        base = self.root / '.habitat'
        base.symlink_to(self.project)
        run('settle', 'Alice', success=False)
        base.unlink()
        for bad in ('..', '../escape', 'Alice/Bob', str(self.root / 'escape')):
            run('settle', bad, success=False)
        run('settle', 'Alice')
        home = base / 'Alice'
        (base / 'Bob').symlink_to(home)
        with pi_web(home / 'resident') as (web, calls):
            run('visit', 'Bob', success=False)
            run('visit', 'Alice', '--workspace', base / 'Bob', success=False)
            home.chmod(0o755)
            self.assertEqual(run('list', 'residents'), b'')
            run('visit', 'Alice', success=False)
            self.assertFalse(calls)

    def git(self, cwd, *args):
        return subprocess.check_output(['git', '-c', 'user.name=Test', '-c', 'user.email=test@example.org', *args],
                                       cwd=cwd, env=self.env, text=True).strip()

    def test_project_visits_keep_independent_checkouts_without_a_clock(self):
        self.git(self.project, 'init', '-q', '-b', 'main')
        (self.project / 'story').write_text('first')
        self.git(self.project, 'add', 'story')
        self.git(self.project, 'commit', '-qm', 'start')
        (self.project / 'story').write_text('host draft')
        hook = self.project / '.git/hooks/post-checkout'
        hook.write_text('#!/bin/sh\ntouch ran-hook\n')
        hook.chmod(0o700)
        alice = self.root / 'worktrees/project/Alice'
        bob = self.root / 'other checkout'
        for name, work, extra in [('Alice', alice, ()), ('Bob 🌙', bob, ('--workspace', bob))]:
            self.home = Path(self.cli('settle', name).decode())
            private = self.home / 'resident'
            before = (private / 'resident.toml').read_bytes()
            with pi_web(private) as (web, calls):
                visit = ('visit', name, '--project', self.project, *extra)
                self.cli(*visit)
                self.assertEqual(calls[-1][2]['cwd'], str(work))
                self.assertFalse((work / 'ran-hook').exists())
                self.assertEqual((work / 'story').read_text(), 'first')
                (work / 'story').write_text(name)
                (work / 'note').write_text('unfinished')
                self.cli(*visit)
                self.assertEqual((work / 'note').read_text(), 'unfinished')
                self.assertEqual((work / 'story').read_text(), name)
                self.assertIsNone(json.loads(self.cli('self', 'conditions'))['clock'])
                self.assertEqual((private / 'resident.toml').read_bytes(), before)
        self.assertEqual(self.git(alice, 'branch', '--show-current'), 'habitat/Alice')
        self.assertEqual((alice / 'story').read_text(), 'Alice')
        self.assertEqual((self.project / 'story').read_text(), 'host draft')
        self.cli('init')
        self.cli('resume')
        with pi_web(private) as (web, calls):
            self.cli('tick')
            self.assertEqual(next(c[2]['cwd'] for c in calls if c[0] == '/api/agent/new'), str(self.home))

    def test_project_rejects_conflicts_before_delivery(self):
        home = Path(self.cli('settle', 'Alice').decode())
        self.git(self.project, 'init', '-q', '-b', 'main')
        self.git(self.project, 'commit', '--allow-empty', '-qm', 'start')
        work = self.root / 'chosen'
        link = self.root / 'link'
        link.symlink_to(self.root)
        visit = ('visit', 'Alice', '--project', self.project)
        with pi_web(home / 'resident') as (web, calls):
            self.cli('visit', 'Alice', '--workspace', work, success=False)
            self.cli(*visit, '--session', '⟬T1⟭', body=b'hello', success=False)
            for bad in [home / 'src', self.entry.parent / 'src', self.project / 'src', link / 'src', 'relative']:
                self.cli(*visit, '--workspace', bad, success=False)
            self.assertFalse((self.root / 'src').exists())
            work.mkdir()
            self.cli(*visit, '--workspace', work, success=False)
            work.rmdir()
            self.assertFalse(calls)
            self.cli(*visit, '--workspace', work)
            calls.clear()
            pointer = work / '.git'
            original = pointer.read_bytes()
            pointer.write_text(f'gitdir: {self.project}/.git\n')
            self.cli(*visit, '--workspace', work, success=False)
            pointer.write_bytes(original)
            self.assertFalse(calls)
            self.git(work, 'switch', '-qc', 'other')
            (work / 'draft').write_text('not finished')
            self.cli(*visit, '--workspace', work)
            self.assertEqual(self.git(work, 'branch', '--show-current'), 'other')
            self.git(work, 'switch', '-q', '--detach')
            self.cli(*visit, '--workspace', work)
            self.assertEqual(self.git(work, 'branch', '--show-current'), '')
            self.assertEqual((work / 'draft').read_text(), 'not finished')

            # Even the expected branch cannot turn someone else's checkout into ours.
            self.cli('settle', 'Bob')
            self.git(work, 'switch', '-qc', 'habitat/Bob')
            calls.clear()
            self.cli('visit', 'Bob', '--project', self.project, '--workspace', work, success=False)
            self.assertFalse(calls)
            self.git(work, 'branch', '-D', 'habitat/Alice')
            other = self.root / 'other'
            self.git(self.project, 'worktree', 'add', '-qb', 'habitat/Alice', other)
            self.cli(*visit, '--workspace', other, success=False)
            self.assertFalse(calls)

    def test_visit_with_optional_clock(self):
        run = self.cli
        home = Path(run('settle', 'Alice').decode())
        self.home = home
        with (home / 'resident/resident.toml').open('a') as cfg:
            cfg.write(f'workspace = {json.dumps(str(self.project))}\n')
        run('init')
        run('init', success=False)
        before = run('status')
        with pi_web(home / 'resident') as (web, calls):
            import fcntl
            with (home / 'resident/clock.lock').open('a') as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                run('visit', 'Alice', success=False)
                self.assertFalse(calls)
            web.running = (200, web.idle | {'runningSessionIds': ['manual']})
            web.sessions = [dict(id='manual', cwd=str(home))]
            code = json.loads(run('list', 'sessions'))[0]['code']
            self.assertEqual(run('visit', 'Alice', '--session', code, body=b'hello', success=False), b'backend_busy')
            # An unrelated active session must not prevent creating another.
            web.acceptance = {'success': True}  # Ambiguous; don't resubmit or guess success.
            run('visit', 'Alice', success=False)
            self.assertEqual(sum(c[0] == '/api/agent/new' for c in calls), 1)
        with pi_web(home / 'resident') as (web, calls):
            web.running = (200, web.idle | {'runningSessionIds': ['manual']})
            self.assertEqual(run('visit', 'Alice'), 'accepted ⟬T2⟭'.encode())
        self.assertEqual(run('status'), before)
        with pi_web(home / 'resident') as (web, calls):
            run('resume')
            self.assertEqual(run('tick'), b'ok')
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(self.project))
            self.assertIn(str(home), body['message'])

    def test_timer_without_yonder(self):
        root, project, run = self.root, self.project, self.cli
        home = root / 'private home'
        home.mkdir(mode=0o700)
        self.home = home

        run('init')
        private = home / 'resident'
        cfg = private / 'resident.toml'
        with cfg.open('a') as stream:
            stream.write(f'workspace = {json.dumps(str(project))}\n')
        original = cfg.read_text()
        cfg.write_text(original.replace('format = 3', 'format = 0'))
        run('resume', success=False)
        cfg.write_text(original)
        run('check')
        self.assertEqual(run('tick'), b'idle')
        run('resume')
        with pi_web(private) as (web, calls):
            web.authenticated = False
            self.assertEqual(run('tick'), b'backend_unknown')
            self.assertFalse(web.received.is_set())
        self.assertEqual(run('tick'), b'backend_unknown')  # Connection refused.
        self.assertEqual(json.loads(run('status'))['used'], 0)
        with pi_web(private) as (web, calls):
            self.assertEqual(run('tick'), b'ok')
            body, = [c[2] for c in calls if c[0] == '/api/agent/new']
            self.assertEqual(body['cwd'], str(project))
            self.assertNotIn('yonder', body['message'].lower())
            self.assertEqual(json.loads(run('status'))['used'], 1)
        run('listen', success=False)
        self.assertFalse((root / '.yonder').exists())
