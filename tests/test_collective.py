"""Synthetic C3 rehearsal, not evidence of independent problem solving."""

import json
from pathlib import Path
from random import Random
import tempfile
import unittest

from tests.client import MeteredClientCase
from tests.reading_pack import Article, PUBLIC, TOPICS, blind_cases, card, prepare, reference


class Materials(unittest.TestCase):
    def test_public_minimum_and_same_source_trap(self):
        self.assertEqual(reference(PUBLIC), {'最短字节': 710, '全部最优解': [
            {'篇号': [2, 4, 5, 8], '来源': {'接': '丁甲', '交': '丙甲', '验': '丁丙', '复': '丁甲'}}]})
        # 640 bytes and at least two articles per topic, but not two sources.
        self.assertEqual(reference([PUBLIC[i - 1] for i in (1, 2, 7, 8)]), {'缺项': {'接': '甲', '交': '甲'}})

    def test_authorization_version_missing_and_ties(self):
        a = Article('甲', 90, TOPICS)
        b = Article('乙', 100, TOPICS)
        self.assertEqual(reference(PUBLIC[-2:]), {'缺项': dict.fromkeys(TOPICS, '')})
        result = reference([a, a, b, Article('丙', 101, TOPICS)])
        self.assertEqual(result['最短字节'], 190)
        self.assertEqual([r['篇号'] for r in result['全部最优解']], [[1, 3], [2, 3]])

    def test_separate_packets_and_no_overwrite(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'trial'
            prepare(path, Random(1))
            with self.assertRaises(FileExistsError):
                prepare(path, Random(2))
            self.assertEqual((path / 'card.txt').read_text(encoding='utf-8'), card() + '\n')
            blind = (path / 'blind.txt').read_text(encoding='utf-8')
            self.assertNotIn('最短字节', blind)
            self.assertNotIn('全部最优解', blind)
            key = json.loads((path / 'key.json').read_bytes())
            self.assertEqual(key.pop('原题'), reference(PUBLIC))
            # Reconstruct the input from the sealed text, not from the generator seed.
            _, *tables = blind.strip().split('\n\n')
            self.assertEqual(len(tables), 3)
            for text in tables:
                name, header, *lines = text.splitlines()
                self.assertEqual(header, '篇号 源头 正文字节 要点 版本 授权')
                rows = []
                for line in lines:
                    i, source, size, topics, version, audience = line.split()
                    self.assertEqual(int(i), len(rows) + 1)
                    rows.append(Article(source, int(size), topics, version, audience))
                self.assertEqual(key.pop(name), reference(rows))
            self.assertFalse(key)

    def test_blind_set_always_has_solutions_a_tie_and_a_real_gap(self):
        for seed in range(20):
            answers = [reference(rows) for rows in blind_cases(Random(seed))]
            gap, = [answer['缺项'] for answer in answers if '缺项' in answer]
            self.assertEqual(list(map(len, gap.values())), [1])
            counts = [len(answer['全部最优解']) for answer in answers if '全部最优解' in answer]
            self.assertEqual(len(counts), 2)
            self.assertGreaterEqual(min(counts), 1)
            self.assertGreaterEqual(max(counts), 2)


class ReadingPack(MeteredClientCase):
    def test_solo(self):
        self.rehearse(team=False, space=False)

    def test_team(self):
        self.rehearse(team=True, space=False)

    def test_team_with_space(self):
        self.rehearse(team=True, space=True)

    def rehearse(self, *, team, space):
        self.start_meter('setup.join')
        self.cli('P', 'join', 'P', self.guild / 'root.invite')
        ids = {}
        for who in ('WH' if team else 'W'):
            invite = self.root / f'invite-{who}'
            self.cli('P', 'invite', invite)
            ids[who] = self.cli(who, 'join', who, invite)['member_id']
        self.phase = 'setup.post'
        terms = ('--duration-seconds', '3600', '--allow-subcontract')
        task = self.cli('P', 'post', '新人阅读包', '--criteria', card(), '--reward', '500',
                        '--deposit', '100', *terms, '--key', 'parent')['task_id']
        self.phase = 'work.contract'
        for who in ids:
            self.assertEqual(self.cli(who, 'show', task)['criteria'], card())
        attempt = self.cli('W', 'take', task, '--version', '1', *terms, '--key', 'take')['attempt_id']
        if team:
            self.review(attempt, ids['H'], space)
            self.phase = 'checks.denied'
            self.cli('H', 'submit', attempt, '--key', 'wrong', body=b'no', error='forbidden')
        self.phase = 'work.submit'
        answer = ('选 2、4、5、8，共 210+200+200+100=710 字节。接甲丁、交甲丙、验丙丁、复甲丁。'
                  '仅保留 v2 新人篇目，对每篇分别试选与不选，直到每篇均已决定（原题 8 篇共 256 种）。'
                  '每种按要点列所选篇目的去重源头，各至少两个才合格；按篇加长度，保留合格中最小者。'
                  '原题无更短合格组合。若无解，列出全选时仍不足两源的各项和源头。')
        self.cli('W', 'submit', attempt, '--key', 'submit', body=answer.encode())
        if team:
            self.phase = 'checks.denied'
            self.cli('H', 'show', task, error='not_found')
        self.phase = 'after.accept'
        self.assertEqual(self.cli('P', 'show', task)['submission']['body'], answer)
        self.pay('P', 'W', attempt, 500)
        self.phase = 'after.wallet'
        expected = {'P': 500, 'W': 1300, 'H': 1200} if team else {'P': 500, 'W': 1500}
        for who, balance in expected.items():
            funds = self.cli(who, 'wallet')
            self.assertEqual((funds['available_g'], funds['escrow_g']), (balance, 0))
        self.assertEqual(self.costs['total'].failures, self.costs['checks'].calls)
        self.assertLessEqual(self.costs['work'].calls, 200)  # One shared cap, not per client.
        self.report_costs()

    def pay(self, payer, worker, attempt, reward):
        args = ('accept', attempt, '--key', 'pay')
        receipt = self.cli(payer, *args)
        self.assertEqual(self.cli(payer, *args), receipt)
        for who, net in [(payer, -reward), (worker, reward)]:
            history = self.cli(who, 'history', '--event-id', receipt['event_id'])
            self.assertEqual(history['event_task']['attempt_id'], attempt)
            self.assertEqual(history['event_totals']['net_delta_g'], net)

    def review(self, parent, helper, space):
        self.phase = 'work.subcontract'
        terms = ('--duration-seconds', '1800')
        task = self.cli('W', 'post', '复查候选包', '--criteria', '按原题指出具体不合格项及依据',
                        '--reward', '200', '--deposit', '50', '--parent-attempt-id', parent,
                        '--target-member-id', helper, *terms, '--key', 'child')['task_id']
        attempt = self.cli('H', 'take', task, '--version', '1', *terms, '--key', 'take')['attempt_id']
        self.phase = 'work.coordinate'
        room = self.cli('W', 'group', '阅读包', helper, '--key', 'group')['room_id']
        self.phase = 'checks.denied'
        self.cli('P', 'messages', room, error='not_found')
        self.phase = 'work.coordinate'
        draft = '选 1、2、7、8 共 640 字节，每项至少两篇，是否合格？'
        if space:
            self.experiment(room, helper, draft)
        else:
            self.cli('W', 'send', room, '--key', 'draft', body=draft.encode())
            message, = self.cli('H', 'messages', room)['items']
            self.assertEqual(message['body'], draft)
        self.phase = 'work.subcontract'
        self.cli('H', 'submit', attempt, '--key', 'review', body='接、交仅见 1 和 2，同源甲，不合格。'.encode())
        self.assertIn('同源甲', self.cli('W', 'show', task)['submission']['body'])
        self.pay('W', 'H', attempt, 200)
        outcomes = self.cli('W', 'outcomes', '--parent-attempt-id', parent)
        self.assertEqual((outcomes['total'], outcomes['total_spent_g']), (1, '200'))

    def experiment(self, room, helper, draft):
        space = self.cli('W', 'create-space', room, '阅读包', '--key', 'space')['space_id']
        invitation = self.cli('W', 'offer-space', space, 'invite', helper, '--version', '1', '--key', 'invite')
        self.cli('H', 'decide-space', invitation['offer_id'], 'accept', '--key', 'join')
        share = ('--version', '2', '--share-with-future')
        note = dict(title='短包', hypothesis='两篇即两源', method='按篇数查覆盖', conditions='仅 v2 新人',
                    observations=draft, conclusion='按篇数看足够', scope='原题', unverified='源头', sources='原题表')
        self.cli('W', 'record-experiment', space, *share, '--key', 'draft', body=json.dumps(note).encode())
        self.phase = 'checks.denied'
        self.cli('P', 'experiments', space, error='not_found')
        self.phase = 'work.review'
        hit, = self.cli('H', 'experiments', space)['items']
        target = (space, hit['experiment_id'])
        self.assertEqual(self.cli('H', 'experiment', *target)['observations'], draft)
        evidence = dict(conditions='逐项去重', observations='接、交均只有甲', sources='原题第 1、2 篇')
        self.cli('H', 'review-experiment', *target, 'counterexample', 'firsthand', *share, '--key', 'check',
                 body=json.dumps(evidence).encode())
        review, = self.cli('W', 'experiment-reviews', *target)['items']
        self.assertEqual((review['finding'], review['observations']), ('counterexample', evidence['observations']))
