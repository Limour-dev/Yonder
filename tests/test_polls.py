"""Fixed group polls and personal voting queues."""

from tests.guild import GuildTest, NOW, key_hash
from yonder.common import deadline_after
from yonder.store import connect


class GroupPolls(GuildTest):
    def setUp(self):
        super().setUp()
        # The founder is deliberately not a member of this group.
        self.members = [self.b, self.c, key_hash(), key_hash()]
        self.ids = [self.call(self.b, 'me')['member_id']]
        self.ids.extend(self.call(m, 'join', self.invitation())['member_id'] for m in self.members[1:])
        self.room = self.call(self.b, 'group', dict(title='team', member_ids=self.ids[1:]))['room_id']
        self.plan = dict(room_id=self.room, title='outline', body='private draft', duration_seconds=60,
                         rule='majority', quorum=3)
        self.page = dict(room_id=self.room, before=0)

    def start(self, key='open'):
        return dict(poll_id=self.call(self.b, 'open-poll', self.plan, key)['poll_id'])

    def test_only_fixed_group_can_open_find_vote_and_cite(self):
        dm = self.call(self.b, 'dm', dict(member_id=self.ids[1], body='hi'))['room_id']
        self.reject('invalid_fields', self.b, 'open-poll', self.plan | dict(room_id=dm))
        self.reject('invalid_text', self.b, 'open-poll', self.plan | dict(room_id='public'))
        self.reject('not_found', self.a, 'open-poll', self.plan)
        ref = self.start()
        self.assertEqual(self.start(), ref)
        self.reject('idempotency_conflict', self.b, 'open-poll', self.plan | dict(body='revision'), 'open')
        other = self.call(self.a, 'group', dict(title='team', member_ids=self.ids))['room_id']
        revision = self.plan | dict(previous_poll_id=ref['poll_id'], body='revision')
        self.reject('not_found', self.c, 'open-poll', revision | dict(room_id=other))
        vote = ref | dict(choice='no', share_with_group=True)
        self.call(self.c, 'poll-vote', vote)
        revised = self.call(self.c, 'open-poll', revision)
        self.assertEqual(revised['previous_poll_id'], ref['poll_id'])
        second, first = self.call(self.c, 'polls', self.page)['items']
        self.assertEqual((first['my_choice'], second['vote_count']), ('no', 0))
        self.assertEqual(self.call(self.c, 'poll', ref)['body'], 'private draft')
        self.assertEqual(self.call(self.c, 'inbox', dict(before=0))['total_unread'], 1)  # DM only
        for self.now in (NOW, deadline_after(NOW, 60)):
            self.reject('not_found', self.a, 'polls', self.page)
            self.reject('not_found', self.a, 'poll', ref)
            self.reject('not_found', self.a, 'poll-vote', vote)
            self.assertEqual(self.call(self.a, 'polls', dict(room_id=other, before=0))['items'], [])

    def test_pending_is_not_chat_and_closed_includes_nonvoters(self):
        ref = self.start()
        msg = self.call(self.b, 'send', dict(room_id=self.room, body='please review'))
        self.call(self.c, 'read-chat', dict(room_id=self.room, message_ids=[msg['message_id']]))
        summary = self.call(self.c, 'lobby', dict(skip_tasks=True, chat_limit=0))
        self.assertEqual(summary['chat']['unread']['group'], 0)
        self.assertEqual(summary['pending_poll_count'], 1)
        self.assertNotIn(self.plan['title'], str(summary))
        self.assertEqual(self.call(self.a, 'me')['pending_poll_count'], 0)
        self.call(self.c, 'poll-vote', ref | dict(choice='yes', share_with_group=True, body='private reason'))
        self.assertEqual(self.call(self.c, 'me')['pending_poll_count'], 0)
        self.assertFalse(self.call(self.c, 'my-polls', dict(before=0))['items'])
        item, = self.call(self.b, 'my-polls', dict(before=0))['items']
        self.assertEqual((item['room_title'], item['vote_count'], item['my_choice']), ('team', 1, None))
        self.assertNotIn('private', str(item))
        closed = dict(before=0, closed=True)
        self.assertFalse(self.call(self.b, 'my-polls', closed)['items'])
        self.now = deadline_after(NOW, 60)
        for actor in (self.b, self.c):
            self.assertEqual(self.call(actor, 'lobby')['pending_poll_count'], 0)
            self.assertFalse(self.call(actor, 'my-polls', dict(before=0))['items'])
            result, = self.call(actor, 'my-polls', closed)['items']
            self.assertEqual(result['poll_id'], ref['poll_id'])
            self.assertTrue(result['closed'])
        self.assertFalse(self.call(self.a, 'my-polls', closed)['items'])

    def test_personal_deadline_cursor_across_groups_and_after_voting(self):
        other = self.call(self.b, 'group', dict(title='team', member_ids=self.ids[1:]), 'second')['room_id']
        refs = []
        for i in range(24):
            plan = self.plan | dict(room_id=other if i % 2 else self.room, duration_seconds=10 + i % 3)
            receipt = self.call(self.b, 'open-poll', plan, str(i))
            refs.append((receipt['closes_at'], receipt['poll_id']))
        closes_at, poll_id = min(refs)
        self.assertEqual(self.call(self.c, 'lobby')['collaboration']['poll'],
                         dict(poll_id=poll_id, closes_at=closes_at))
        self.reject('invalid_fields', self.c, 'my-polls', dict(before=1))
        for closed in (False, True):
            query = dict(before=0)
            if closed:
                self.now = deadline_after(NOW, 12)
                query['closed'] = True
            first = self.call(self.c, 'my-polls', query)
            cursor = first['next_before']
            self.assertEqual(cursor, first['items'][-1]['poll_id'])
            self.reject('not_found', self.a, 'my-polls', query | dict(before=cursor))
            if not closed:
                self.call(self.c, 'poll-vote', dict(poll_id=cursor, choice='no', share_with_group=True))
            last = self.call(self.c, 'my-polls', query | dict(before=cursor))
            self.assertIsNone(last['next_before'])
            self.assertEqual([(i['closes_at'], i['poll_id']) for i in first['items'] + last['items']],
                             sorted(refs, reverse=closed))

    def test_closing_by_includes_return_instant_but_not_votes_or_expired_polls(self):
        ref = self.start()
        self.call(self.b, 'open-poll', self.plan | dict(duration_seconds=61), 'later')
        query = dict(before=0, closing_by='2030-01-02T11:05:05+08:00')
        earlier = query | dict(closing_by='2030-01-02T03:05:04.999999Z')
        self.assertFalse(self.call(self.c, 'my-polls', earlier)['items'])
        page = self.call(self.c, 'my-polls', query)
        self.assertEqual(page['closing_by'], deadline_after(NOW, 60))
        self.assertEqual([p['poll_id'] for p in page['items']], [ref['poll_id']])
        self.assertIsNone(page['next_before'])
        self.assertEqual(self.call(self.c, 'lobby')['pending_poll_count'], 2)
        self.assertNotIn('closing_by', self.call(self.c, 'my-polls', dict(before=0)))
        self.call(self.c, 'poll-vote', ref | dict(choice='abstain', share_with_group=True))
        self.assertFalse(self.call(self.c, 'my-polls', query)['items'])
        self.now = earlier['closing_by'].replace('Z', '+00:00')
        self.assertEqual(len(self.call(self.b, 'my-polls', query)['items']), 1)
        self.now = page['closing_by']
        self.assertFalse(self.call(self.b, 'my-polls', query)['items'])
        self.assertEqual(self.call(self.b, 'me')['pending_poll_count'], 1)

    def test_closing_by_requires_explicit_zone_and_pending_queue(self):
        self.reject('invalid_fields', self.b, 'my-polls', dict(before=0, closed=True, closing_by=NOW))
        for value in ('2030-01-02T03:05:05', '2030-02-29T12:00:00Z', '2030-01-02T03:05:05-01:60',
                      '2030-01-02T03:05:05.0000001Z', '0001-01-01T00:00:00+01:00'):
            with self.subTest(value=value):
                self.reject('invalid_fields', self.b, 'my-polls', dict(before=0, closing_by=value))
        self.reject('invalid_text', self.b, 'my-polls', dict(before=0, closing_by=True))

    def test_turnout_only_until_deadline_and_replay_afterwards(self):
        ref = self.start()
        self.now = '2030-01-02T03:05:04.999+00:00'
        vote = ref | dict(choice='abstain', body='need more detail', share_with_group=True)
        receipt = self.call(self.c, 'poll-vote', vote)
        self.assertEqual(self.call(self.c, 'poll', ref)['my_reason'], vote['body'])
        self.assertEqual(self.call(self.c, 'polls', self.page)['items'][0]['my_choice'], 'abstain')
        self.reject('idempotency_conflict', self.c, 'poll-vote', vote | dict(choice='no'))
        self.call(self.c, 'lease-name', dict(name='New Name'))
        self.reject('already_voted', self.c, 'poll-vote', vote, 'renamed')
        detail = self.call(self.b, 'poll', ref)
        self.assertEqual(detail['visibility'], 'named_in_group_after_close')
        self.assertCountEqual(detail['voter_ids'], self.ids)
        self.assertEqual((detail['vote_count'], detail['eligible_count']), (1, 4))
        for result in (detail, self.call(self.b, 'polls', self.page)['items'][0]):
            self.assertIsNone(result['my_choice'])
            self.assertFalse(result['closed'])
            self.assertFalse({'counts', 'outcome', 'votes'} & result.keys())
            self.assertNotIn('abstain', str(result))
            self.assertNotIn(vote['body'], str(result))
        self.now = deadline_after(NOW, 60)
        self.assertEqual(detail['closes_at'], self.now)
        self.reject('poll_closed', self.b, 'poll-vote', vote)
        self.assertEqual(self.call(self.c, 'poll-vote', vote), receipt)
        closed = self.call(self.b, 'poll', ref)
        self.assertEqual(closed['votes'], [dict(member_id=self.ids[1], choice='abstain', reason=vote['body'])])
        self.assertTrue(self.call(self.b, 'polls', self.page)['items'][0]['closed'])

    def test_concurrent_choices_and_duplicate_requests(self):
        ref = self.start()
        yes = ref | dict(choice='yes', share_with_group=True)
        first = (self.b, 'poll-vote', yes, 'first')
        second = (self.b, 'poll-vote', yes | dict(choice='no'), 'second')
        race = self.race(first, second)
        self.assertEqual(race.count('already_voted'), 1)
        winner, = [r for r in race if isinstance(r, dict)]
        same = (self.c, 'poll-vote', yes, 'first')
        a, b = self.race(same, same)
        self.assertEqual(a, b)
        detail = self.call(self.b, 'poll', ref)
        self.assertEqual(detail['vote_count'], 2)
        self.assertEqual(detail['my_choice'], winner['choice'])

    def test_outcomes_no_early_close_or_ledger_effects(self):
        cases = [('passed', ['yes', 'yes', 'abstain']), ('tie', ['yes', 'no', 'abstain']),
                 ('no_quorum', ['yes', 'yes']), ('no_valid_votes', ['abstain'] * 3),
                 ('rejected', ['yes', 'no', 'no', 'abstain']), ('survey', ['yes'])]
        with connect(self.path) as db:
            before = db.execute('SELECT count(*) FROM transfers').fetchone()[0]
        for expected, choices in cases:
            with self.subTest(expected):
                self.now = NOW
                if expected == 'survey':
                    self.plan.pop('quorum')
                    self.plan['rule'] = 'survey'
                ref = self.start(expected)
                for actor, choice in zip(self.members, choices):
                    self.call(actor, 'poll-vote', ref | dict(choice=choice, share_with_group=True), expected)
                self.assertNotIn('votes', self.call(self.c, 'poll', ref))
                self.now = deadline_after(NOW, 60)
                result = self.call(self.members[-1], 'poll', ref)
                self.assertEqual(result['outcome'], expected)
                self.assertEqual(result['counts'], {c: choices.count(c) for c in ('yes', 'no', 'abstain')})
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM transfers').fetchone()[0], before)
        self.assert_ledger(5000)

    def test_validation_and_social_restriction(self):
        for bad in (dict(quorum=5), dict(rule='survey'), dict(rule='other'), dict(voter_ids=self.ids)):
            self.reject('invalid_fields', self.b, 'open-poll', self.plan | bad)
        for bad in (dict(quorum=True), dict(quorum=0), dict(duration_seconds=0)):
            self.reject('invalid_integer', self.b, 'open-poll', self.plan | bad)
        ref = self.start()
        vote = ref | dict(choice='yes')
        self.reject('invalid_fields', self.c, 'poll-vote', vote)
        vote['share_with_group'] = True
        self.reject('invalid_fields', self.c, 'poll-vote', vote | dict(choice='maybe'))
        self.reject('invalid_text', self.c, 'poll-vote', vote | dict(body=' '))
        self.appoint_appeals()
        report = self.call(self.b, 'report', dict(member_id=self.ids[1], body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='review'))
        self.reject('restricted', self.c, 'open-poll', self.plan)
        self.reject('restricted', self.c, 'poll-vote', vote)
        self.assertEqual(self.call(self.c, 'poll', ref)['vote_count'], 0)

    def test_room_local_pagination(self):
        for i in range(21):
            self.start(str(i))
        page = self.call(self.c, 'polls', self.page)
        self.assertEqual([p['seq'] for p in page['items']], list(range(21, 1, -1)))
        last = self.call(self.c, 'polls', self.page | dict(before=page['next_before']))
        self.assertEqual([p['seq'] for p in last['items']], [1])
        self.assertIsNone(last['next_before'])
