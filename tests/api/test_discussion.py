"""Space history belongs to the place. Only presence and departure name a stay."""
from .guild import GuildTest
from .test_mentions import address
from .queries import ask


class Discussion(GuildTest):
    def setUp(self):
        super().setUp()
        self.scope = dict(space_id=self.call(self.a, 'create-space', dict(title='Garden'))['space_id'])

    def invite(self, actor):
        peer = self.read(actor, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(self.scope, member_id=peer), peer)
        return self.call(actor, 'enter-space', self.scope)['membership_id']

    def send(self, actor, body):
        return self.call(actor, 'send', dict(self.scope, body=body), 'cite' if '\0' in body else body)

    def position(self):
        return self.read(self.b, 'positions', baseline=[self.scope])['positions'][0]

    def wait(self, position, **options):
        source = dict(self.scope, kind='space', **position, **options)
        return self.read(self.b, 'wait', timeout_seconds=0, sources=[source])['events']

    def test_unnamed_spaces_have_distinct_boundaries(self):
        first = self.call(self.a, 'create-space', {}, 'first')
        self.assertEqual(self.call(self.a, 'create-space', {}, 'first'), first)
        self.scope = dict(space_id=first['space_id'])
        second = self.call(self.a, 'create-space', {}, 'second')['space_id']
        self.send(self.a, 'private')
        self.invite(self.b)
        self.assertEqual(self.read(self.b, 'space-messages', **self.scope)['items'][0]['body'], 'private')
        self.assertEqual(self.read(self.b, 'spaces')['items'][0]['title'], '')
        self.reject('not_found', self.b, 'space', dict(space_id=second))

    def test_history_and_cursors_survive_return_but_an_old_departure_cannot_apply(self):
        first = self.send(self.a, 'before')['message_id']
        stay = self.invite(self.b)
        start = self.position()
        self.assertEqual(start, dict(after=first))
        leave = dict(self.scope, membership_id=stay)
        plan = dict(self.scope, body='mine')
        self.call(self.c, 'join', self.invitation())
        self.invite(self.c)
        second = self.send(self.c, 'second')['message_id']
        old = self.call(self.b, 'send', plan)
        mid = old['message_id']
        self.assertEqual(self.wait(start, latest_incoming=True)[0]['message_id'], second)
        previous = self.position()
        page = self.read(self.b, 'space-messages', **self.scope, page_size=1)
        self.assertEqual(page['items'][0]['message_id'], mid)
        self.call(self.b, 'leave-space', leave)
        away = self.send(self.a, 'away')['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], 'mine')
        self.read(self.b, 'original-life', use_id=mid)
        for op, data in [('message', dict(message_id=first)), ('message-context', dict(message_id=mid)),
                         ('space-messages', dict(self.scope, before=page['next_before'])), ('messages', dict(replies_to=mid))]:
            self.reject('not_found', self.b, op, data, '')
        self.call(self.b, 'enter-space', self.scope, 'again')
        self.reject('stay_changed', self.b, 'leave-space', leave, 'stale')
        self.assertEqual(self.wait(previous)[0]['message_id'], away)
        self.assertFalse(self.wait(self.position()))
        tail = self.read(self.b, 'space-messages', **self.scope, before=page['next_before'])
        self.assertEqual([m['message_id'] for m in tail['items']], [second, first])
        self.assertEqual(self.read(self.b, 'space-messages', **self.scope, keyword='away')['items'][0]['message_id'], away)
        window = self.read(self.b, 'message-context', message_id=mid)
        self.assertEqual([m['message_id'] for m in window['items']], [first, second, mid, away])
        self.assertFalse(any('seq' in m for m in window['items']))
        reply = self.send(self.b, address('M', old, 'message_id'))
        self.assertEqual(self.read(self.b, 'messages', replies_to=mid)['items'][0]['message_id'], reply['message_id'])
        hits = self.read(self.b, 'answers', **ask('SELECT * FROM 发言', scope=self.scope))['items']
        self.assertEqual(len(hits), 5)
        self.assert_ledger(1000)

    def test_mode_change_and_joint_consent(self):
        stay = self.invite(self.b)
        arrive = self.call(self.b, 'enter-space', dict(self.scope, reside=True), 'reside')
        self.assertEqual(arrive['membership_id'], stay)
        self.assertTrue(self.read(self.b, 'space', **self.scope)['residential'])
        self.assertEqual(self.call(self.b, 'enter-space', self.scope, 'visit')['membership_id'], stay)
        self.assertFalse(self.read(self.b, 'space', **self.scope)['residential'])
        self.reject('containment_cycle', self.a, 'enter-space', dict(self.scope, reside=True))
        self.call(self.a, 'transfer-grant', dict(self.scope, shared=True))
        since = self.read(self.b, 'space', **self.scope)['shared_since']
        decision = dict(self.scope, shared_since=since)
        proposal = dict(decision, member_id=self.read(self.b, 'me')['member_id'])
        self.assertFalse(self.call(self.a, 'transfer-grant', proposal, 'sign')['transferred'])
        self.call(self.a, 'transfer-grant', decision, 'withdraw')
        self.assertFalse(self.call(self.b, 'transfer-grant', proposal)['transferred'])
        self.assertTrue(self.call(self.a, 'transfer-grant', proposal, 'sign-again')['transferred'])
        self.assertFalse(self.read(self.a, 'space', **self.scope)['can_grant'])
        self.assert_ledger(1000)

    def test_a_definition_in_the_discussion_belongs_to_the_space(self):
        fields = [dict(name='座位', kind='number')]
        note = self.call(self.a, 'send', dict(self.scope, body='为后来者留空', roles=fields))
        key = ask(f"SELECT * FROM {address('M', note, 'message_id')}", scope=self.scope)
        stay = self.invite(self.b)
        self.assertEqual(self.read(self.b, 'space-messages', **self.scope)['items'][0]['roles'], fields)
        self.send(self.b, address('M', note, 'message_id') + '（座位：4）')
        self.call(self.b, 'leave-space', dict(self.scope, membership_id=stay))
        self.reject('not_found', self.b, 'answers', key, '')
        self.call(self.b, 'enter-space', self.scope, 'again')
        self.assertEqual(len(self.read(self.b, 'answers', **key)['items']), 1)
