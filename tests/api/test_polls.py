"""A reader, a respondent, an interpreter and an authorized actor need not coincide."""
import sqlite3

from yonder import store
from .guild import GuildTest
from .test_counts import query, rows
from .test_mentions import address
from .test_questions import search


LAST = '2030-01-02T03:04:34.999+00:00'
CLOSE = '2030-01-02T03:04:35.000+00:00'


class Responses(GuildTest):
    def setUp(self):
        super().setUp()
        self.peer = self.read(self.b, 'me')['member_id']
        group = self.call(self.a, 'group', dict(member_ids=[self.peer], title='Library'))
        self.scope = dict(room_id=group['room_id'])
        self.plan = dict(self.scope, title='下一站', body='你会把书带到哪里？', duration_seconds=30)
        self.tables = {r['title']: address('K', group | r, 'relation_id')
                       for r in self.read(self.a, 'relations')['items']}

    def ask(self, who, sql):
        return rows(self.read(who, 'answers', **query(search('ask', scope=self.scope, sql=sql))))

    def test_one_original_not_one_of_three_choices(self):
        opened = self.call(self.a, 'open-poll', self.plan)
        key = dict(poll_id=opened['poll_id'])
        submit = dict(key, share_with_group=True)
        self.assertIsNone(opened['rule'])
        self.assertEqual(self.read(self.a, 'poll', **key)['vote_count'], 0)
        self.reject('invalid_fields', self.b, 'poll-vote', submit)
        self.reject('invalid_fields', self.b, 'poll-vote', dict(submit, choice='abstain'))
        self.reject('invalid_fields', self.b, 'poll-vote', dict(key, share_with_space=True, body='湖边'))
        self.now = LAST
        answer = self.call(self.b, 'poll-vote', dict(submit, body='我愿留下，等最后一封信。'))
        self.assertEqual(self.read(self.b, 'my-polls')['items'], [])
        self.assertEqual(self.read(self.a, 'my-polls')['items'][0]['poll_id'], key['poll_id'])
        self.reject('already_voted', self.b, 'poll-vote', dict(submit, body='湖边'), 'again')
        sql = f"SELECT 回应 FROM {self.tables['回应']} WHERE 问题={address('E', opened, 'event_id')}"
        expected = [(address('E', answer, 'event_id'),)]
        self.assertEqual(self.ask(self.b, sql), expected)
        self.assertEqual(self.ask(self.a, sql), [])
        self.assertEqual(self.read(self.a, 'poll', **key)['votes'], [])
        receipt = dict(event_id=answer['event_id'])
        self.reject('not_found', self.a, 'receipt', receipt, '')
        self.assertEqual(self.read(self.b, 'receipt', **receipt)['view'], 'poll')
        self.now = CLOSE
        self.reject('poll_closed', self.a, 'poll-vote', dict(submit, body='或许是湖边'))
        self.assertEqual(self.ask(self.a, sql), expected)
        self.assertEqual(self.ask(self.a, f"SELECT 选项 FROM {self.tables['选择']}"), [])
        result = self.read(self.a, 'poll', **key)
        self.assertFalse({'counts', 'outcome'} & result.keys())
        self.assertEqual(result['votes'], [dict(vote_id=answer['event_id'], member_id=self.peer, created_at=LAST,
                                                choice=None, body='我愿留下，等最后一封信。')])
        self.assertIsNone(result['my_response_id'])
        for ref in (opened, answer):
            self.assertEqual(self.read(self.a, 'receipt', event_id=ref['event_id'])['votes'], result['votes'])
        self.assertEqual(self.call(self.b, 'poll-vote', dict(submit, body='我愿留下，等最后一封信。')), answer)

    def test_two_counts_one_history_no_authority(self):
        opened = self.call(self.a, 'open-poll', dict(self.plan, rule='majority', quorum=2))
        key = dict(poll_id=opened['poll_id'])
        submit = dict(key, share_with_group=True)
        self.reject('invalid_fields', self.b, 'poll-vote', dict(submit, body='同意'))
        self.call(self.b, 'poll-vote', dict(submit, choice='yes'))
        base = (f" FROM {self.tables['回应']} r JOIN {self.tables['选择']} c ON r.回应=c.回应"
                f" WHERE r.问题={address('E', opened, 'event_id')}")
        count = 'SELECT COUNT(*) AS 人' + base
        self.assertEqual(self.ask(self.a, count), [('0',)])
        self.call(self.a, 'poll-vote', dict(submit, choice='abstain'))
        self.now = CLOSE
        result = self.read(self.a, 'poll', **key)
        self.assertEqual((result['outcome'], result['counts']), ('passed', dict(yes=1, no=0, abstain=1)))
        self.assertEqual(self.ask(self.a, count), [('2',)])
        self.assertEqual(self.ask(self.a, count + " AND c.选项='yes'"), [('1',)])
        self.assertEqual(self.read(self.a, 'poll', **key), result)
        transfer = dict(member_id=self.peer, object_id=self.seed)
        self.reject('forbidden', self.b, 'give-object', dict(transfer, member_id=self.read(self.a, 'me')['member_id']))
        self.assertNotEqual(self.call(self.a, 'give-object', transfer)['event_id'], key['poll_id'])

    def test_race_cannot_turn_silence_into_quorum(self):
        opened = self.call(self.a, 'open-poll', dict(self.plan, rule='majority', quorum=2))
        key = dict(poll_id=opened['poll_id'])
        attempts = self.race(*[(self.b, 'poll-vote', dict(key, share_with_group=True, choice=c), c)
                               for c in ('yes', 'no')])
        self.assertEqual(attempts.count('already_voted'), 1)
        self.now = CLOSE
        result = self.read(self.a, 'poll', **key)
        self.assertEqual((result['outcome'], sum(result['counts'].values()), result['counts']['abstain']),
                         ('no_quorum', 1, 0))

    def test_new_stays_never_inherit_seats_or_query_results(self):
        self.scope = dict(space_id=self.call(self.a, 'create-space', {})['space_id'])

        def admit(who, version):
            peer = self.read(who, 'me')['member_id']
            if version != 4:
                self.call(self.a, 'grant-entry', dict(self.scope, member_id=peer), str(version))
            self.call(who, 'enter-space', self.scope, str(version))

        admit(self.b, 1)
        plan = dict(self.scope, version=2, title='来信', body='写给明天', duration_seconds=30)
        key = dict(poll_id=self.call(self.a, 'open-space-poll', plan)['poll_id'])
        answer = self.call(self.b, 'poll-vote', dict(key, share_with_space=True, body='旧信'))
        sql = f"SELECT 回应 FROM {self.tables['回应']}"
        self.call(self.b, 'leave-space', dict(self.scope, version=2))
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'poll', key, '')
        admit(self.c, 3)
        admit(self.b, 4)
        for who in (self.b, self.c):
            self.reject('not_found', who, 'poll-vote', dict(key, share_with_space=True, body='新信'), 'again')
        self.now = CLOSE
        for who in (self.b, self.c):
            self.assertEqual(self.ask(who, sql), [])
            self.reject('not_found', who, 'poll', key, '')
            self.reject('not_found', who, 'receipt', dict(event_id=answer['event_id']), '')
        self.assertEqual(self.ask(self.a, sql), [(address('E', answer, 'event_id'),)])
        self.assertEqual(self.read(self.a, 'receipt', event_id=answer['event_id'])['votes'][0]['body'], '旧信')

    def test_departure_does_not_change_deadlines_or_other_voters_cursors(self):
        scope = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        self.call(self.a, 'grant-entry', dict(scope, member_id=self.peer))
        self.call(self.b, 'enter-space', scope)
        plan = dict(scope, version=2, title='来信', body='写给明天', duration_seconds=30)
        first, second = [self.call(self.a, 'open-space-poll', plan, key)['poll_id'] for key in ('a', 'b')]
        page = self.read(self.a, 'my-polls', page_size=1, closing_by=CLOSE)
        self.assertEqual(page['items'][0]['poll_id'], first)
        self.call(self.b, 'leave-space', dict(scope, version=2))
        self.call(self.a, 'poll-vote', dict(poll_id=first, share_with_space=True, body='回信'))
        pending, = self.read(self.a, 'my-polls', before=page['next_before'])['items']
        self.assertEqual((pending['poll_id'], pending['closes_at']), (second, CLOSE))
        self.now = CLOSE
        page = self.read(self.a, 'my-polls', closed=True, page_size=1)
        self.assertEqual(page['items'][0]['poll_id'], second)
        earlier, = self.read(self.a, 'my-polls', closed=True, before=page['next_before'])['items']
        self.assertEqual(earlier['poll_id'], first)
        self.assertFalse(self.read(self.b, 'my-polls', closed=True)['items'])

    def test_open_and_closed_terms_keep_their_own_rules(self):
        opened = self.call(self.a, 'open-poll', dict(self.plan, rule='majority', quorum=1))
        key = dict(poll_id=opened['poll_id'])
        self.call(self.b, 'poll-vote', dict(key, share_with_group=True, choice='yes', body='理由'))
        self.now = CLOSE
        second = self.call(self.a, 'open-poll', dict(self.plan, rule='survey', previous_poll_id=key['poll_id']), 'two')
        current = dict(poll_id=second['poll_id'])
        self.call(self.b, 'poll-vote', dict(current, share_with_group=True, choice='no', body='保密'), 'two')
        self.assertEqual(self.read(self.a, 'poll', **key)['rule'], 'majority')
        self.assertEqual(self.read(self.a, 'poll', **current)['rule'], 'survey')
        with store.connect(self.path) as db:
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('UPDATE polls SET closes_at=0')
        self.reject('already_voted', self.b, 'poll-vote', dict(current, share_with_group=True, choice='yes'), 'late')
        self.call(self.a, 'poll-vote', dict(current, share_with_group=True, choice='abstain'))
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.assertEqual(self.read(self.a, 'poll', **current)['counts'], dict(yes=0, no=1, abstain=1))
