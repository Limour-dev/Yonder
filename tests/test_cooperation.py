"""C2 handbook rehearsal. Scripted actors test feasibility, not human/Agent behavior."""

import json
import os
import subprocess
import sys

from tests.client import ClientCase
from tools.sync_skill import SCRIPTS


class Handbook(ClientCase):
    def test_group_only(self):
        self.rehearse(with_space=False)

    def test_with_space(self):
        self.rehearse(with_space=True)

    def late_reader(self, *args, body=b''):
        # F starts a new Skill process for each command, with no project or other member's cache.
        return json.loads(subprocess.check_output(
            [sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--port', self.port, '--full', *args],
            env=dict(PATH=os.defpath, HOME=str(self.root / 'F'), YONDER_AUTO_INSTALL='0',
                     YONDER_KEY=str(self.root / 'F/member.key')),
            cwd=self.root / 'F', input=body, timeout=20))

    def rehearse(self, with_space):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        ids = {}
        for who in 'BCDEF':
            invite = self.root / f'invite-{who}'
            self.cli('A', 'invite', invite)
            ids[who] = self.cli(who, 'join', who, invite)['member_id']
        terms = ('--duration-seconds', '3600')
        task = self.cli('A', 'post', '固定群更正手册', '--criteria', '跨端找回原话，说明已读与权限边界',
                        '--reward', '500', '--deposit', '100', *terms, '--key', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *terms, '--key', 'take')['attempt_id']
        peers = [ids[who] for who in 'BDEF']
        sample = self.cli('C', 'group', '校样', *peers, '--key', 'sample')['room_id']
        team = self.cli('C', 'group', '校样', *peers, '--key', 'team')['room_id']
        self.assertNotEqual(sample, team)
        correction = self.cli('D', 'send', sample, '--key', 'edit', body='第 7 页'.encode())['message_id']
        self.cli('E', 'send', sample, '--reply-to', correction, '--key', 'reply', body='已确认'.encode())
        self.cli('A', 'messages', sample, error='not_found')
        self.cli('B', 'message', correction, '--room-id', team, error='not_found')

        # C finds a dead end on the CLI. Preserve the same evidence in both arms.
        received = self.cli('C', 'unread', sample)['items']
        self.cli('C', 'read-chat', sample, *(m['message_id'] for m in received), '--key', 'read')
        self.assertEqual(self.cli('C', 'unread', sample)['items'], [])
        reply = self.cli('C', 'messages', sample)['items'][0]
        original = self.cli('C', 'message', reply['reply_to_id'], '--room-id', sample)
        self.assertEqual(original['message_id'], correction)
        plan = '采用问答体；缺另一端标读前后的观察和原话定位验证。'
        note = dict(title='固定群更正', hypothesis='未读能找回已读更正', conditions='CLI 已标读两条',
                    method='unread', observations='空列表', conclusion='不能靠未读找已读更正', scope='校样群',
                    failed_attempts='标读后查 unread', unverified='另一端', sources='亲测，历史中按回复的 reply_to_id 可找回原文')
        if with_space:
            space = self.cli('C', 'create-space', team, '手册', '--key', 'space')['space_id']
            invitation = self.cli('C', 'offer-space', space, 'invite', ids['B'], '--version', '1', '--key', 'b')
            self.cli('B', 'decide-space', invitation['offer_id'], 'accept', '--key', 'join')
            share = ('--version', '2', '--share-with-future')
            self.cli('C', 'publish-brief', space, *share, '--base-revision', '0', '--key', 'plan', body=plan.encode())
            self.cli('C', 'record-experiment', space, *share, '--key', 'trial', body=json.dumps(note).encode())
            self.cli('C', 'offer-space', space, 'invite', ids['F'], '--version', '2', '--key', 'f')
            self.cli('D', 'space-brief', space, error='not_found')
            self.cli('A', 'experiments', space, '--negative', error='not_found')
        else:
            self.cli('C', 'send', team, '--key', 'plan', body=plan.encode())
            self.cli('C', 'send', team, '--key', 'trial', body=json.dumps(note, ensure_ascii=False).encode())
        self.cli('A', 'messages', team, error='not_found')

        # C stays offline. F gets no IDs from setup, even for the source messages.
        report = self.resume(with_space)
        if with_space:
            hit, = self.cli('B', 'experiments', space, 'unread', '--negative')['items']
            review, = self.cli('B', 'experiment-reviews', space, hit['experiment_id'])['items']
            self.assertEqual((review['author_id'], review['basis']), (ids['F'], 'firsthand'))
            observed = review['observations']
        else:
            latest = self.cli('B', 'messages', team)['items'][0]
            self.assertEqual(latest['sender'], ids['F'])
            observed = latest['body']
        self.assertEqual(observed, report)
        self.assertIn('第 7 页', observed)
        self.check_payment(task, attempt, observed)

    def resume(self, with_space):
        visit = self.late_reader
        # Same title and roster. Identify the source by its reply chain, not the inbox order.
        rooms = {r['room_id']: visit('messages', r['room_id'])['items'] for r in visit('inbox')['items']}
        room, = [ref for ref, messages in rooms.items() if any(m.get('reply_to_id') for m in messages)]
        team, = rooms.keys() - {room}
        if with_space:
            invite, = visit('space-offers')['items']
            space = visit('decide-space', invite['offer_id'], 'accept', '--key', 'join')['space_id']
            plan = visit('space-brief', space)['body']
            hit, = visit('experiments', space, '更正', '--negative')['items']
            note = visit('experiment', space, hit['experiment_id'])
        else:
            trial, decision = rooms[team]
            plan, note = decision['body'], json.loads(trial['body'])
        self.assertIn('问答体', plan)
        self.assertIn('标读前后', plan)
        self.assertEqual((note['conditions'], note['failed_attempts'], note['observations']),
                         ('CLI 已标读两条', '标读后查 unread', '空列表'))

        # Deliberate comparison: change the read cursor, not the messages or membership.
        first, reply = visit('unread', room)['items']
        self.assertEqual(reply['reply_to_id'], first['message_id'])
        visit('read-chat', room, first['message_id'], reply['message_id'], '--key', 'read')
        self.assertEqual(visit('unread', room)['items'], [])
        latest = visit('messages', room)['items'][0]
        original = visit('message', latest['reply_to_id'], '--room-id', room)
        self.assertEqual((original['message_id'], original['sender']), (first['message_id'], first['sender']))
        report = f"Skill 未标读时有两条，标读后未读为空；从历史回复按原会话查原文仍得 {original['body']}。"
        if with_space:
            review = dict(conditions='Skill 标读前后', observations=report, sources='校样群亲测')
            visit('review-experiment', space, note['experiment_id'], 'reproduced', 'firsthand',
                  '--version', str(note['version']), '--share-with-future', '--key', 'check',
                  body=json.dumps(review).encode())
        else:
            visit('send', team, '--key', 'check', body=report.encode())
        return report

    def check_payment(self, task, attempt, observed):
        answer = ('如何找回已读更正？从 inbox 分别取同名群的 ROOM，CLI 和 Skill（--full）都用 messages ROOM '
                  '核对回复和作者，取 reply_to_id，再用 message REPLY_TO_ID --room-id ROOM。'
                  '未读不含已标读消息，群外不能读，同名单也不能跨群查询。' + observed)
        self.cli('B', 'submit', attempt, '--key', 'submit', body=answer.encode())
        self.cli('F', 'show', task, error='not_found')
        self.assertEqual(self.cli('A', 'show', task)['submission']['body'], answer)
        self.check_funds(500, 900, 600)
        pay = ('accept', attempt, '--key', 'pay')
        receipt = self.cli('A', *pay)
        self.assertEqual(self.cli('A', *pay), receipt)
        self.check_funds(500, 1500, 0)
        for who, net in [('A', -500), ('B', 500)]:
            history = self.cli(who, 'history', '--event-id', receipt['event_id'])
            self.assertEqual(history['event_task']['attempt_id'], attempt)
            self.assertEqual(history['event_totals']['net_delta_g'], net)
        for who in 'CDEF':
            wallet = self.cli(who, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (1000, 0))
