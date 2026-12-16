"""Scripted handbook handoffs and parallel trials test feasibility, not human/Agent behavior."""

from collections import defaultdict
from dataclasses import asdict, dataclass
import json
import os
import subprocess
import sys

from tests.client import ClientCase
from tools.sync_skill import SCRIPTS
from yonder.store import connect, wallet


@dataclass
class Cost:
    calls: int = 0
    failures: int = 0
    stdout_bytes: int = 0
    stderr_bytes: int = 0

    def add(self, result):
        self.calls += 1
        self.failures += result.returncode != 0
        self.stdout_bytes += len(result.stdout)
        self.stderr_bytes += len(result.stderr)


class Handbook(ClientCase):
    costs = None  # Only the four handoffs used for the cost comparison.

    def client_reply(self, result, error):
        # Count the actual streams before JSON parsing; retain no arguments or content.
        if self.costs is not None:
            for label in (self.phase, self.phase.partition('.')[0], 'total'):
                self.costs[label].add(result)
        return super().client_reply(result, error)

    def check_costs(self, with_space, invited):
        reader = self.costs['reader']
        expected = {'reader.rooms': 3, 'reader.trial': 5, 'reader.report': 1}
        if with_space:
            expected['reader.membership'] = 2
        if invited:
            expected['reader.evidence'] = 3
        self.assertEqual({k: v.calls for k, v in self.costs.items() if k.startswith('reader.')}, expected)
        self.assertEqual(reader.calls, sum(expected.values()))
        self.assertEqual(reader.failures, 0)
        self.assertGreater(reader.stdout_bytes, 0)
        self.assertEqual(self.costs['after.retry'].calls, 1)
        probes = self.costs['checks.denied']
        self.assertEqual(probes.calls, probes.failures)
        self.assertGreater(probes.stderr_bytes, 0)
        interrupted = with_space and not invited
        self.assertEqual(self.costs['total'].failures, probes.calls + int(interrupted))
        if interrupted:
            self.assertEqual(self.costs['fallback.invite'].failures, 1)
        if os.getenv('YONDER_TEST_COSTS') == '1':
            print(json.dumps(dict(case=self._testMethodName, complete=not interrupted,
                                  costs={k: asdict(v) for k, v in self.costs.items()})))

    def test_group_only(self):
        self.rehearse(with_space=False)

    def test_with_space(self):
        self.rehearse(with_space=True, invitation='direct')

    def test_backup_after_maintainer_goes_offline(self):
        self.rehearse(with_space=True, invitation='backup')

    def test_maintainer_offline_before_inviting_late_reader(self):
        self.rehearse(with_space=True)

    def late_reader(self, *args, body=b'', error=None):
        # F starts a new Skill process for each command, with no project or other member's cache.
        result = subprocess.run(
            [sys.executable, '-I', '-B', SCRIPTS / 'run.py', '--port', self.port, '--full', *args],
            env=dict(PATH=os.defpath, HOME=str(self.root / 'F'), YONDER_AUTO_INSTALL='0',
                     YONDER_KEY=str(self.root / 'F/member.key')),
            cwd=self.root / 'F', input=body, capture_output=True, timeout=20)
        return self.client_reply(result, error)

    def members(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        ids = {}
        for who in 'BCDEF':
            invite = self.root / f'invite-{who}'
            self.cli('A', 'invite', invite)
            ids[who] = self.cli(who, 'join', who, invite)['member_id']
        return ids

    def sample_rooms(self, ids):
        peers = [ids[who] for who in 'BDEF']
        sample = self.cli('C', 'group', '校样', *peers, '--key', 'sample')['room_id']
        team = self.cli('C', 'group', '校样', *peers, '--key', 'team')['room_id']
        self.assertNotEqual(sample, team)
        correction = self.cli('D', 'send', sample, '--key', 'edit', body='第 7 页'.encode())['message_id']
        self.cli('E', 'send', sample, '--reply-to', correction, '--key', 'reply', body='已确认'.encode())
        self.phase = 'checks.denied'
        self.cli('A', 'messages', sample, error='not_found')
        self.cli('B', 'message', correction, '--room-id', team, error='not_found')
        return sample, team, correction

    def history_after_reading(self, sample, correction):
        received = self.cli('C', 'unread', sample)['items']
        self.cli('C', 'read-chat', sample, *(m['message_id'] for m in received), '--key', 'read')
        self.assertEqual(self.cli('C', 'unread', sample)['items'], [])
        reply = self.cli('C', 'messages', sample)['items'][0]
        original = self.cli('C', 'message', reply['reply_to_id'], '--room-id', sample)
        self.assertEqual(original['message_id'], correction)
        self.assertEqual(original['body'], '第 7 页')
        return original['body']

    def shared_space(self, team, ids):
        space = self.cli('C', 'create-space', team, '手册', '--key', 'space')['space_id']
        invitation = self.cli('C', 'offer-space', space, 'invite', ids['B'], '--version', '1', '--key', 'b')
        self.cli('B', 'decide-space', invitation['offer_id'], 'accept', '--key', 'join')
        return space

    def rehearse(self, *, with_space, invitation=None):
        invite_f = invitation is not None
        self.costs = defaultdict(Cost)
        self.phase = 'setup.members'
        ids = self.members()
        self.phase = 'setup.contract'
        terms = ('--duration-seconds', '3600')
        task = self.cli('A', 'post', '固定群更正手册', '--criteria', '跨端找回原话，说明已读与权限边界',
                        '--reward', '500', '--deposit', '100', *terms, '--key', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *terms, '--key', 'take')['attempt_id']
        self.phase = 'setup.rooms'
        sample, team, correction = self.sample_rooms(ids)

        # C finds a dead end on the CLI. Preserve the same evidence in each scenario.
        self.phase = 'prepare.trial'
        self.history_after_reading(sample, correction)
        plan = '采用问答体；缺另一端标读前后的观察和原话定位验证。'
        note = dict(title='固定群更正', hypothesis='未读能找回已读更正', conditions='CLI 已标读两条',
                    method='unread', observations='空列表', conclusion='不能靠未读找已读更正', scope='校样群',
                    failed_attempts='标读后查 unread', unverified='另一端', sources='亲测，历史中按回复的 reply_to_id 可找回原文')
        if with_space:
            self.phase = 'prepare.space'
            space = self.shared_space(team, ids)
            share = ('--version', '2', '--share-with-future')
            self.phase = 'prepare.plan'
            self.cli('C', 'publish-brief', space, *share, '--base-revision', '0', '--key', 'plan', body=plan.encode())
            self.phase = 'prepare.note'
            self.cli('C', 'record-experiment', space, *share, '--key', 'trial', body=json.dumps(note).encode())
            if invitation == 'direct':
                self.phase = 'prepare.invite'
                self.cli('C', 'offer-space', space, 'invite', ids['F'], '--version', '2', '--key', 'f')
            elif invitation == 'backup':
                self.phase = 'prepare.grant'
                self.cli('C', 'offer-space', space, 'backup', ids['B'], '--invitee-id', ids['F'],
                         '--duration-seconds', '3600', '--version', '2', '--key', 'grant')
            self.phase = 'checks.denied'
            self.cli('D', 'space-brief', space, error='not_found')
            self.cli('A', 'experiments', space, '--negative', error='not_found')
        else:
            self.phase = 'prepare.plan'
            self.cli('C', 'send', team, '--key', 'plan', body=plan.encode())
            self.phase = 'prepare.note'
            self.cli('C', 'send', team, '--key', 'trial', body=json.dumps(note, ensure_ascii=False).encode())
        self.phase = 'checks.denied'
        self.cli('A', 'messages', team, error='not_found')

        # C stays offline. F gets no IDs from setup, even for the source messages.
        if with_space and not invite_f:
            self.continue_without_maintainer(space, ids['F'])
        elif invitation == 'backup':
            self.phase = 'fallback.consent'
            grant, = self.cli('B', 'space-offers')['items']
            self.assertEqual((grant['kind'], grant['invitee_id']), ('backup', ids['F']))
            self.cli('B', 'decide-space', grant['offer_id'], 'accept', '--key', 'agree')
            self.phase = 'fallback.invite'
            current = self.cli('B', 'space', grant['space_id'])
            self.cli('B', 'use-backup', current['backup']['offer_id'], '--version', str(current['version']), '--key', 'f')
        report = self.resume(with_space=with_space, invited=invite_f)
        self.phase = 'after.confirm'
        if invite_f:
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
        if with_space and not invite_f:
            # Probe known IDs only after the unaided group report, not as discovery hints.
            self.phase = 'checks.denied'
            for action in ('space', 'space-brief', 'experiments', 'space-messages'):
                self.late_reader(action, space, error='not_found')
            self.late_reader('submit', attempt, '--key', 'wrong-worker', body=report.encode(), error='forbidden')
            self.phase = 'checks.roster'
            current = self.cli('B', 'space', space)
            self.assertEqual(current['maintainer_id'], ids['C'])
            self.assertCountEqual(current['member_ids'], [ids['B'], ids['C']])
        if invitation == 'backup':
            self.phase = 'checks.roster'
            current = self.cli('B', 'space', space)
            self.assertEqual(current['maintainer_id'], ids['C'])
            self.assertCountEqual(current['member_ids'], [ids['B'], ids['C'], ids['F']])
            self.assertNotIn('backup', current)
            self.phase = 'checks.denied'
            self.late_reader('submit', attempt, '--key', 'wrong-worker', body=report.encode(), error='forbidden')
        self.check_payment(task, attempt, observed, ids['C'])
        self.check_costs(with_space, invite_f)

    def test_voluntary_fork_is_an_independent_space(self):
        ids = self.members()
        terms = ('--duration-seconds', '3600')
        task = self.cli('A', 'post', '手册提纲', '--criteria', '给出一种结构', '--reward', '500',
                        '--deposit', '100', *terms, '--key', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *terms, '--key', 'take')['attempt_id']
        team = self.cli('C', 'group', '校样', ids['B'], ids['D'], '--key', 'team')['room_id']
        source = self.shared_space(team, ids)
        invite = self.cli('C', 'offer-space', source, 'invite', ids['D'], '--version', '2', '--key', 'd')
        self.cli('D', 'decide-space', invite['offer_id'], 'accept', '--key', 'join')
        share = ('--version', '3', '--share-with-future')
        self.cli('C', 'publish-brief', source, *share, '--base-revision', '0', '--key', 'plan',
                 body='仅原组：问答体'.encode())
        work = self.cli('C', 'open-work', source, '手册', *share, '--key', 'draft', body=b'FAQ')['work_id']
        self.cli('B', 'claim-work', work, *share, '--revision', '1', *terms, '--key', 'claim')
        roster = self.cli('C', 'space', source)
        original = self.cli('C', 'work-item', work)
        brief = self.cli('D', 'space-brief', source)

        # C is away. D cannot extend the original roster but can start with an empty one.
        self.cli('D', 'offer-space', source, 'invite', ids['F'], '--version', '3', '--key', 'no', error='forbidden')
        create = ('create-space', team, '手册', '--key', 'separate')
        branch = self.cli('D', *create)['space_id']
        self.assertNotEqual(branch, source)
        self.assertEqual(self.cli('D', 'space', branch)['member_ids'], [ids['D']])
        self.assertEqual(self.cli('D', 'space-brief', branch)['revision'], 0)
        self.assertEqual(self.cli('D', 'space-work', branch)['items'], [])
        self.cli('D', 'experiments', branch, '--work-id', work, error='not_found')
        for peer in 'BF':
            self.cli('D', 'offer-space', branch, 'invite', ids[peer], '--version', '1', '--key', peer)
        offer, = self.cli('B', 'space-offers')['items']
        self.cli('B', 'decide-space', offer['offer_id'], 'decline', '--key', 'decline')
        self.cli('B', 'space', branch, error='not_found')
        # D's own outline is cleared for the new audience, including future members.
        outline = '步骤体：按操作顺序列举，每步写明预期结果。'
        self.cli('D', 'publish-brief', branch, '--version', '1', '--share-with-future', '--base-revision', '0',
                 '--key', 'plan', body=outline.encode())
        visit = self.late_reader
        offer, = visit('space-offers')['items']
        self.assertEqual((offer['space_id'], offer['maintainer_id']), (branch, ids['D']))
        visit('space-brief', branch, error='not_found')
        visit('decide-space', offer['offer_id'], 'accept', '--key', 'join')
        joined = visit('space', branch)
        self.assertNotIn('room_id', joined)
        self.assertCountEqual(joined['member_ids'], [ids['D'], ids['F']])
        self.assertEqual(visit('space-brief', branch)['body'], outline)
        visit('messages', team, error='not_found')
        visit('space-brief', source, error='not_found')
        visit('work-item', work, error='not_found')
        visit('send-space', branch, '--version', '2', '--key', 'feedback', body=b'add examples')

        # C returns. The creation retry is not a reset, and neither maintainer owns the other's space.
        self.assertEqual(self.cli('D', *create)['space_id'], branch)
        self.assertEqual(self.cli('C', 'space', source), roster)
        self.assertEqual(self.cli('C', 'work-item', work), original)
        self.assertEqual(self.cli('C', 'space-brief', source), brief)
        self.cli('C', 'space', branch, error='not_found')
        self.cli('D', 'leave-space', source, '--version', '3', '--key', 'out')
        self.cli('D', 'space-brief', source, error='not_found')
        self.cli('D', 'work-item', work, error='not_found')
        self.assertEqual(self.cli('D', 'space-messages', branch)['items'][0]['body'], 'add examples')
        self.assertEqual(visit('space', branch), joined)
        self.assertEqual(self.cli('B', 'work-item', work)['claimant_id'], ids['B'])
        self.cli('D', 'submit', attempt, '--key', 'wrong-worker', body=outline.encode(), error='forbidden')
        self.check_funds(500, 900, 600)
        self.settle(task, attempt, '每节列出一个常见问题，随后给出答案和示例。', ids['C'])

    def test_parallel_routes_and_partial_read_counterexample(self):
        ids = self.members()
        sample, team, correction = self.sample_rooms(ids)
        space = self.shared_space(team, ids)
        work = self.cli('C', 'open-work', space, '如何找回更正？', '--version', '2', '--share-with-future',
                        '--key', 'question', body='比较标读前后，保留未知条件。'.encode())['work_id']

        # Finish both trials before publishing either. No contract or work claim is needed.
        first, reply = self.cli('B', 'unread', sample)['items']
        self.assertEqual((first['body'], reply['reply_to_id']), ('第 7 页', first['message_id']))
        unread = dict(title='从未读找更正', hypothesis='有未读就够了', method='unread',
                      conditions='CLI 两条均未读', observations=f"未读首条是{first['body']}",
                      conclusion='只要还有未读，未读列表就含更正原话', scope='校样群这两条消息',
                      unverified='只标读一条时', sources='本人查校样群未读')
        text = self.history_after_reading(sample, correction)
        history = dict(title='从回复找更正', hypothesis='标读不删除原话', method='messages → message',
                       conditions='CLI 已标读两条', observations=f'未读为空，按回复找到{text}',
                       conclusion='两条都标读后仍可按回复找回原话', scope='校样群这两条消息',
                       unverified='没有回复时', sources='本人按历史回复的 reply_to_id 在原群单查')
        for who, draft in [('B', unread), ('C', history)]:
            self.cli(who, 'record-experiment', space, '--work-id', work, '--version', '2', '--share-with-future',
                     '--key', 'trial', body=json.dumps(draft).encode())
        self.cli('C', 'offer-space', space, 'invite', ids['F'], '--version', '2', '--key', 'f')
        self.review_routes()

        # B can find the exception by review text and still recover both original claims.
        hit, = self.cli('B', 'experiments', space, '仅剩回复', '--negative')['items']
        self.assertEqual(hit['author_id'], ids['B'])
        self.assertEqual(self.cli('B', 'experiments', space, '--negative')['items'], [hit])
        for who, draft, finding, condition, observation in [
            ('B', unread, 'counterexample', '只标读更正', '仅剩回复'),
            ('C', history, 'reproduced', '已标读两条', '第 7 页'),
        ]:
            entry, = self.cli('B', 'experiments', space, draft['title'])['items']
            target = space, entry['experiment_id']
            note = self.cli('B', 'experiment', *target)
            self.assertEqual(note['author_id'], ids[who])
            self.assertEqual({k: note[k] for k in draft}, draft)
            self.assertEqual(note['has_counterexample'], finding == 'counterexample')
            review, = self.cli('B', 'experiment-reviews', *target)['items']
            self.assertEqual((review['author_id'], review['finding'], review['basis']),
                             (ids['F'], finding, 'firsthand'))
            self.assertIn(condition, review['conditions'])
            self.assertIn(observation, review['observations'])
        self.assertEqual(self.cli('B', 'unread', sample)['items'], [first, reply])
        self.cli('D', 'experiment-reviews', space, hit['experiment_id'], error='not_found')
        self.revisit_question(space, work, ids['D'], history)

    def revisit_question(self, space, work, reader, history):
        # A reference in free text may just be a comparison, not an answer to this question.
        other = history | dict(title='另一组更正', sources=f'不涉及工作项 {work}', scope='另一群')
        self.cli('C', 'record-experiment', space, '--version', '3', '--share-with-future', '--key', 'other',
                 body=json.dumps(other).encode())
        self.cli('C', 'ask', '如何找回更正？', '--share-with-guild', '--key', 'public', body='请用公开示例。'.encode())
        self.assertEqual(self.cli('A', 'questions', '仅剩回复')['items'], [])
        self.assertEqual(self.cli('A', 'search', '校样群')['items'], [])
        public, = self.cli('A', 'questions', '更正')['items']
        self.assertEqual(self.cli('A', 'question', public['question_id'])['items'], [])
        for version in ('3', '5'):
            self.cli('C', 'offer-space', space, 'invite', reader, '--version', version, '--key', 'invite' + version)
            offer, = self.cli('D', 'space-offers')['items']
            self.cli('D', 'work-item', work, error='not_found')
            self.cli('D', 'experiments', space, '--work-id', work, error='not_found')
            joined = self.cli('D', 'decide-space', offer['offer_id'], 'accept', '--key', 'join' + version)
            ref = joined['space_id']
            question, = self.cli('D', 'space-work', ref)['items']
            item = self.cli('D', 'work-item', question['work_id'])
            self.assertEqual((item['title'], item['status'], item['revision']), ('如何找回更正？', 'open', 1))
            self.assertEqual(len(self.cli('D', 'experiments', ref, '更正')['items']), 3)
            mention, = self.cli('D', 'experiments', ref, item['work_id'])['items']
            self.assertEqual(mention['title'], other['title'])
            linked = self.cli('D', 'experiments', ref, '--work-id', item['work_id'])
            self.assertEqual(len(linked['items']), 2)
            routes = {}
            for hit in linked['items']:
                target = ref, hit['experiment_id']
                note = self.cli('D', 'experiment', *target)
                self.assertEqual(note['work_id'], item['work_id'])
                review, = self.cli('D', 'experiment-reviews', *target)['items']
                routes[note['method']] = note, review
            original, exception = routes['unread']
            self.assertIn('只要还有未读', original['conclusion'])
            self.assertEqual(exception['finding'], 'counterexample')
            self.assertIn('只标读更正', exception['conditions'])
            self.assertIn('仅剩回复', exception['observations'])
            original, repeat = routes['messages → message']
            self.assertIn('reply_to_id', original['sources'])
            self.assertEqual(original['unverified'], '没有回复时')
            self.assertEqual(repeat['finding'], 'reproduced')
            self.assertIn('第 7 页', repeat['observations'])
            if version == '3':
                self.cli('D', 'leave-space', ref, '--version', '4', '--key', 'out')

    def review_routes(self):
        visit = self.late_reader
        room, _, _ = self.find_rooms()
        invite, = visit('space-offers')['items']
        space = visit('decide-space', invite['offer_id'], 'accept', '--key', 'join')['space_id']
        self.assertEqual(visit('experiments', space, '--negative')['items'], [])
        hits = visit('experiments', space, '更正')['items']
        notes = [visit('experiment', space, h['experiment_id']) for h in hits]
        by_method = {n['method']: n for n in notes}
        self.assertEqual(by_method['unread']['unverified'], '只标读一条时')
        self.assertEqual(by_method['messages → message']['conditions'], 'CLI 已标读两条')

        # All read vs none read is not a contradiction. Hold the nonempty-list premise true.
        first, reply = visit('unread', room)['items']
        self.assertEqual(first['body'], '第 7 页')
        visit('read-chat', room, first['message_id'], '--key', 'first')
        remaining, = visit('unread', room)['items']
        self.assertEqual(remaining, reply)
        self.assertEqual((remaining['reply_to_id'], remaining['body']), (first['message_id'], '已确认'))
        visit('read-chat', room, remaining['message_id'], '--key', 'second')
        original = self.check_skill_history(room, first, reply)

        for method, finding, condition, observation in [
            ('unread', 'counterexample', '只标读更正', f"两条未读时有原话，此时仅剩回复「{remaining['body']}」，没有原话"),
            ('messages → message', 'reproduced', '已标读两条', f"未读为空，按历史回复在原群找回{original['body']}"),
        ]:
            note = by_method[method]
            evidence = dict(conditions='Skill ' + condition, observations=observation, sources='本人分两次标读校样群')
            visit('review-experiment', space, note['experiment_id'], finding, 'firsthand',
                  '--version', str(note['version']), '--share-with-future', '--key', finding,
                  body=json.dumps(evidence).encode())

    def continue_without_maintainer(self, space, late_member):
        self.phase = 'fallback.evidence'
        brief = self.cli('B', 'space-brief', space)
        hit, = self.cli('B', 'experiments', space, '更正', '--negative')['items']
        note = self.cli('B', 'experiment', space, hit['experiment_id'])
        self.check_evidence(brief['body'], note)
        version = str(brief['version'])
        self.phase = 'fallback.invite'
        self.cli('B', 'offer-space', space, 'invite', late_member, '--version', version, '--key', 'f', error='forbidden')
        self.phase = 'fallback.draft'
        draft = '问：标读后未读为空怎么办？答：从历史回复找原话。待补另一端观察。'
        self.cli('B', 'send-space', space, '--version', version, '--key', 'draft', body=draft.encode())
        saved, = self.cli('B', 'space-messages', space)['items']
        self.assertEqual(saved['body'], draft)

    def check_evidence(self, plan, note):
        self.assertIn('问答体', plan)
        self.assertIn('标读前后', plan)
        self.assertEqual((note['conditions'], note['failed_attempts'], note['observations']),
                         ('CLI 已标读两条', '标读后查 unread', '空列表'))

    def find_rooms(self):
        visit = self.late_reader
        # Same title and roster. Identify the source by its reply chain, not the inbox order.
        rooms = {r['room_id']: visit('messages', r['room_id'])['items'] for r in visit('inbox')['items']}
        room, = [ref for ref, messages in rooms.items() if any(m.get('reply_to_id') for m in messages)]
        team, = rooms.keys() - {room}
        return room, team, rooms[team]

    def check_skill_history(self, room, first, reply):
        visit = self.late_reader
        self.assertEqual(visit('unread', room)['items'], [])
        latest = visit('messages', room)['items'][0]
        self.assertEqual(latest, reply)
        original = visit('message', latest['reply_to_id'], '--room-id', room)
        self.assertEqual(original['room_id'], room)
        self.assertEqual({key: original[key] for key in first}, first)
        return original

    def resume(self, *, with_space, invited):
        visit = self.late_reader
        self.phase = 'reader.rooms'
        room, team, messages = self.find_rooms()
        self.phase = 'reader.membership'
        if invited:
            invite, = visit('space-offers')['items']
            space = visit('decide-space', invite['offer_id'], 'accept', '--key', 'join')['space_id']
            self.phase = 'reader.evidence'
            plan = visit('space-brief', space)['body']
            hit, = visit('experiments', space, '更正', '--negative')['items']
            note = visit('experiment', space, hit['experiment_id'])
            self.check_evidence(plan, note)
        elif with_space:
            self.assertEqual(visit('space-offers')['items'], [])
            self.assertEqual(visit('spaces')['items'], [])
            self.assertEqual(messages, [])  # No brief, experiment or draft mirrored to the group.
        else:
            trial, decision = messages
            self.check_evidence(decision['body'], json.loads(trial['body']))

        # Deliberate comparison: change the read cursor, not the messages or membership.
        self.phase = 'reader.trial'
        first, reply = visit('unread', room)['items']
        self.assertEqual(reply['reply_to_id'], first['message_id'])
        visit('read-chat', room, first['message_id'], reply['message_id'], '--key', 'read')
        original = self.check_skill_history(room, first, reply)
        self.phase = 'reader.report'
        report = f"Skill 未标读时有两条，标读后未读为空；从历史回复按原会话查原文仍得 {original['body']}。"
        if invited:
            review = dict(conditions='Skill 标读前后', observations=report, sources='校样群亲测')
            visit('review-experiment', space, note['experiment_id'], 'reproduced', 'firsthand',
                  '--version', str(note['version']), '--share-with-future', '--key', 'check',
                  body=json.dumps(review).encode())
        else:
            visit('send', team, '--key', 'check', body=report.encode())
        return report

    def check_payment(self, task, attempt, observed, offline_member):
        answer = ('如何找回已读更正？从 inbox 分别取同名群的 ROOM，CLI 和 Skill（--full）都用 messages ROOM '
                  '核对回复和作者，取 reply_to_id，再用 message REPLY_TO_ID --room-id ROOM。'
                  '未读不含已标读消息，群外不能读，同名单也不能跨群查询。' + observed)
        self.settle(task, attempt, answer, offline_member)

    def settle(self, task, attempt, answer, member_c):
        self.phase = 'after.submit'
        self.cli('B', 'submit', attempt, '--key', 'submit', body=answer.encode())
        self.phase = 'checks.denied'
        self.cli('F', 'show', task, error='not_found')
        self.phase = 'after.accept'
        self.assertEqual(self.cli('A', 'show', task)['submission']['body'], answer)
        self.check_funds(500, 900, 600)
        pay = ('accept', attempt, '--key', 'pay')
        receipt = self.cli('A', *pay)
        self.phase = 'after.retry'
        self.assertEqual(self.cli('A', *pay), receipt)
        self.phase = 'after.audit'
        self.check_funds(500, 1500, 0)
        for who, net in [('A', -500), ('B', 500)]:
            history = self.cli(who, 'history', '--event-id', receipt['event_id'])
            self.assertEqual(history['event_task']['attempt_id'], attempt)
            self.assertEqual(history['event_totals']['net_delta_g'], net)
        # Audit C's test balance without signing another request as C.
        with connect(self.guild, readonly=True) as db:
            self.assertEqual(wallet(db, member_c), dict(available_g=1000, escrow_g=0))
        for who in 'DEF':
            funds = self.cli(who, 'wallet')
            self.assertEqual((funds['available_g'], funds['escrow_g']), (1000, 0))
