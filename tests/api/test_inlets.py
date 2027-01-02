"""A delivery has one identity, one frozen edition and a reader-scoped Q boundary."""
from yonder import service, store
from .guild import GuildTest
from .test_counts import query, rows
from .test_mentions import address
from .test_questions import search


class Inlets(GuildTest):
    personal = 10
    def setUp(self):
        super().setUp()
        self.bob = self.read(self.b, 'me')['member_id']
        self.public = dict(title='留言', history_policy='public', sender_policy='resident', notification_policy='owner')

    def accepted(self, actor, ref):
        view = self.read(actor, 'inlet', inlet_id=ref)
        return dict(inlet_id=ref, audience_id=view['room_id'], version=view['version'], owner_id=view['owner_id'],
                    accept_history=view['history_policy'], **({'member_ids': view['member_ids']} if 'member_ids' in view else {}))

    def test_two_owners_and_sealed_submission(self):
        private = dict(self.public, history_policy='fixed', member_ids=[self.alice])
        ref = self.call(self.a, 'set-inlet', private)['inlet_id']
        old = self.accepted(self.b, ref)
        receipt = self.call(self.b, 'send', dict(old, body='secret'))
        self.assertNotIn('seq', receipt)
        mid = receipt['message_id']
        self.assertEqual(self.read(self.a, 'message', message_id=mid)['body'], 'secret')
        spatial = dict(space_id=self.alice)
        self.reject('not_found', self.a, 'message', dict(message_id=mid, **spatial))
        self.assertNotIn(mid, [m['message_id'] for m in self.read(self.a, 'messages', **spatial)['items']])
        self.reject('not_found', self.b, 'message', dict(message_id=mid, **spatial))
        sent = self.read(self.b, 'message', message_id=mid)
        self.assertEqual(sent['body'], 'secret')
        self.assertFalse({'seq', 'room_id', 'members'} & sent.keys())
        self.reject('not_found', self.b, 'message-context', dict(message_id=mid))
        self.call(self.b, 'write-draft', dict(original_id=mid))
        self.call(self.a, 'set-inlet', dict(self.public, inlet_id=ref, version=1), 'open')
        self.reject('audience_changed', self.b, 'send', dict(old, body='secret'), 'late')
        second = self.call(self.b, 'set-inlet', dict(self.public, sender_policy='owner'))['inlet_id']
        self.reject('not_found', self.a, 'send', dict(self.accepted(self.a, second), body='no'))
        for target in (ref, second):
            intent = dict(self.accepted(self.b, target), body='hello')
            sent = self.call(self.b, 'send', intent, target)
            self.assertEqual(sent, self.call(self.b, 'send', intent, target))
            self.assertEqual(self.read(self.a, 'message', message_id=sent['message_id'])['sender'], self.bob)
        self.reject('not_found', self.host, 'message', dict(message_id=mid))
        self.reject('not_found', self.host, 'messages', dict(room_id=ref, keyword='secret'))
        self.reject('not_found', self.host, 'message-context', dict(message_id=mid))
        self.reject('not_found', self.host, 'wait', dict(timeout_seconds=0, sources=[dict(kind='room', room_id=ref, after='start')]))
        self.reject('invalid_reference', self.host, 'send', dict(public=True, body=address('M', receipt, 'message_id')))
        joined = query(search('ask', sql='SELECT a.信件 FROM 可读来信 a JOIN 公开主体 b ON a.寄件人 = b.主体'))
        self.assertNotIn((address('M', receipt, 'message_id'),), rows(self.read(self.host, 'answers', **joined)))
        q = query(search('ask', sql='SELECT COUNT(*) AS 数 FROM 可读来信'))
        self.assertEqual(rows(self.read(self.host, 'answers', **q)), [('2',)])
        self.assertEqual(rows(self.read(self.a, 'answers', **q)), [('3',)])
        self.assertEqual(self.read(self.a, 'inbox')['total_unread'], 2)
        self.assertEqual(self.read(self.host, 'inbox')['total_unread'], 0)

    def test_wait_for_named_reader(self):
        rule = dict(self.public, history_policy='granted', member_ids=[self.bob], notification_policy='readers')
        ref = self.call(self.a, 'set-inlet', rule)['inlet_id']
        q = dict(query(search('ask', sql='SELECT 信件 FROM 未读来信')), timeout_seconds=0)
        initial = self.read(self.b, 'wait-query', **q)
        accepted = self.accepted(self.a, ref)
        mid = self.call(self.a, 'send', dict(accepted, body='private' * 10000))['message_id']
        change = self.read(self.b, 'wait-query', **q, state=initial['state'])
        self.assertEqual((change['status'], change['count']), ('changed', 1))
        spec = self.read(self.b, 'message', message_id=mid)['body']
        source = service.invoke(self.path, self.b, 'message', dict(message_id=mid), source=spec['source'], clock=lambda: self.now)
        self.assertTrue(next(source.chunks(self.path)))
        self.assert_ledger(1000)

    def test_mute_is_not_acknowledgement(self):
        host = self.read(self.host, 'me')['member_id']
        stream = self.circle(self.a, 'circle', self.bob, host)['room_id']
        first = self.call(self.a, 'send', dict(room_id=stream, body='first'))
        self.call(self.b, 'block', dict(member_id=self.alice))
        last = self.call(self.host, 'send', dict(room_id=stream, body='last'))
        self.call(self.b, 'read-chat', dict(room_id=stream, message_ids=[last['message_id']]))
        self.call(self.b, 'unblock', dict(member_id=self.alice))
        page = self.read(self.b, 'unread', room_id=stream)
        self.assertEqual([m['message_id'] for m in page['items']], [first['message_id']])

    def test_space_history_and_notifications_are_different(self):
        space = self.call(self.a, 'create-space')['space_id']
        self.call(self.a, 'grant-entry', dict(space_id=space, member_id=self.bob))
        data = dict(title='desk', space_id=space, sender_policy='reader', notification_policy='readers')
        ref = self.call(self.a, 'set-inlet', data)['inlet_id']
        accepted = self.accepted(self.a, ref)
        mid = self.call(self.a, 'send', dict(accepted, body='first'))['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], 'first')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)
        self.call(self.a, 'send', dict(accepted, body='second'), 'again')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 2)
        self.call(self.b, 'leave-space', self.departure(self.b, space))
        self.reject('not_found', self.b, 'message', dict(message_id=mid))
        self.regrant(self.a, self.b, space)
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], 'first')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 2)

    def test_opening_an_old_inlet_does_not_accept_a_new_edition(self):
        rule = dict(self.public, history_policy='fixed', member_ids=[self.alice, self.bob],
                    sender_policy='reader', notification_policy='readers')
        ref = self.call(self.a, 'set-inlet', rule)['inlet_id']
        first = self.call(self.b, 'send', dict(room_id=ref, body='old'))
        new = self.call(self.a, 'set-inlet', dict(self.public, inlet_id=ref, version=1), 'revise')['room_id']
        self.assertNotEqual(ref, new)
        self.assertEqual(self.read(self.a, 'message', message_id=first['message_id'])['room_id'], ref)
        old = self.read(self.b, 'messages', room_id=ref)['room']
        self.assertEqual((old['version'], old['can_send'], old['current']), (1, False, False))
        self.assertEqual(self.read(self.b, 'messages', room_id=new)['items'], [])
        for key in (ref, new):
            self.reject('audience_changed', self.b, 'send', dict(room_id=key, body='no'), key)
        self.reject('not_found', self.host, 'messages', dict(room_id=ref))

    def test_restriction_follows_audience(self):
        stream = self.circle(self.a, 'circle', self.bob)['room_id']
        public = self.call(self.a, 'set-inlet', self.public, 'open')['inlet_id']
        self.limit_activity(self.b)
        self.call(self.b, 'send', dict(room_id=stream, body='room'))
        self.call(self.b, 'send', dict(self.accepted(self.b, stream), body='inlet'), 'again')
        self.assertFalse(self.read(self.b, 'inlet', inlet_id=public)['can_send'])
        self.reject('restricted', self.b, 'send', dict(self.accepted(self.a, public), body='public'), 'public')
