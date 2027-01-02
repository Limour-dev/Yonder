"""Space history follows current rights; presence remains session-local."""
from .guild import GuildTest
from .test_mentions import address
from .queries import ask


class Discussion(GuildTest):
    personal = 10
    def setUp(self):
        super().setUp()
        self.scope = dict(space_id=self.call(self.a, 'create-space', dict(title='Garden'))['space_id'])

    def invite(self, actor):
        peer = self.read(actor, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(self.scope, member_id=peer), peer)
        return self.read(actor, 'space', **self.scope)['grant_id']

    def send(self, actor, body):
        return self.call(actor, 'send', dict(self.scope, body=body), 'cite' if '\0' in body else body)

    def position(self):
        return self.read(self.b, 'positions', baseline=[self.scope])['positions'][0]

    def wait(self, position, **options):
        source = dict(self.scope, kind='space', **position, **options)
        return self.read(self.b, 'wait', timeout_seconds=0, sources=[source])['events']

    def test_fixed_readers_are_not_a_place_even_with_the_same_original(self):
        self.invite(self.b)
        self.invite(self.host)
        bob, host = [self.read(key, 'me')['member_id'] for key in (self.b, self.host)]
        here = self.read(self.b, 'space', **self.scope)['room_id']
        start = self.read(self.b, 'positions', baseline=[dict(room_id=here)])['positions'][0]
        first = self.call(self.a, 'send', dict(room_id=here, body='one text'), 'place')
        private = self.call(self.a, 'send', dict(member_ids=[bob, host], original_id=first['message_id']), 'friends')
        fixed = private['room_id']
        self.assertNotEqual(fixed, here)
        self.assertEqual(self.call(self.host, 'send', dict(member_ids=[bob, self.alice], body='two'))['room_id'], fixed)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 2)
        source = dict(kind='room', room_id=here, **start)
        event, = self.read(self.b, 'wait', timeout_seconds=0, sources=[source])['events']
        self.assertEqual((event['room_id'], event['message_id']), (here, first['message_id']))
        self.call(self.c, 'join', self.invitation())
        self.invite(self.c)
        for action in ('message', 'message-context', 'receipt'):
            field = 'event_id' if action == 'receipt' else 'message_id'
            self.assertEqual(self.read(self.c, action, **{field: first['message_id']})['room_id'], here)
            self.reject('not_found', self.c, action, {field: private['message_id']})
        self.reject('not_found', self.c, 'messages', dict(room_id=fixed))
        self.assertEqual(self.read(self.c, 'messages', room_id=here)['items'], self.read(self.c, 'messages', **self.scope)['items'])
        self.assert_ledger(1000)

    def test_world_has_a_private_address_and_a_public_interior(self):
        host = self.read(self.host, 'me')['member_id']
        private = self.read(self.a, 'profile', member_id=host)['dm_room_id']
        public = self.read(self.a, 'lobby')['chat']['room_id']
        self.assertEqual(self.read(self.a, 'space', space_id=host)['room_id'], public)
        self.assertNotEqual(public, private)
        self.call(self.a, 'send', dict(room_id=private, body='personal'), 'personal')
        self.call(self.a, 'send', dict(room_id=public, body='hello'), 'everyone')
        self.assertEqual(self.read(self.b, 'messages')['items'][0]['body'], 'hello')
        self.reject('not_found', self.b, 'messages', dict(room_id=private))
        self.assertEqual(self.read(self.host, 'inbox')['total_unread'], 1)

    def test_bare_physical_frames_move_without_starting_correspondence(self):
        bob = self.read(self.b, 'me')['member_id']
        private = self.read(self.a, 'profile', member_id=bob)['dm_room_id']
        here = self.read(self.a, 'space', **self.scope)['room_id']
        for ref, target in ((private, dict(member_id=bob)), (here, self.scope)):
            obj = self.call(self.a, 'create-object', {}, 'obj:' + ref)['object_id']
            receipt = self.call(self.a, 'send', self.cargo(obj, room_id=ref), ref)
            self.assertEqual(receipt['object_ids'], [obj])
            self.assertLessEqual(target.items(), receipt.items())
            self.assertNotIn('message_id', receipt)
            self.assertFalse(self.read(self.a, 'messages', room_id=ref)['items'])
        self.assertNotIn(private, [r['room_id'] for r in self.read(self.b, 'inbox')['items']])
        self.assert_ledger(1000)

    def test_unnamed_spaces_have_distinct_boundaries(self):
        first = self.call(self.a, 'create-space', {}, 'first')
        self.assertEqual(self.call(self.a, 'create-space', {}, 'first'), first)
        self.scope = dict(space_id=first['space_id'])
        second = self.call(self.a, 'create-space', {}, 'second')['space_id']
        self.send(self.a, 'private')
        self.invite(self.b)
        self.assertEqual(self.read(self.b, 'messages', **self.scope)['items'][0]['body'], 'private')
        self.assertEqual(self.read(self.b, 'spaces')['items'][0]['title'], '')
        self.reject('not_found', self.b, 'space', dict(space_id=second))

    def test_history_and_cursors_survive_return_but_an_old_departure_cannot_apply(self):
        first = self.send(self.a, 'before')['message_id']
        stay = self.invite(self.b)
        start = self.position()
        self.assertEqual(start, dict(after=first))
        leave = dict(self.scope, grant_id=stay)
        plan = dict(self.scope, body='mine')
        self.call(self.c, 'join', self.invitation())
        self.invite(self.c)
        second = self.send(self.c, 'second')['message_id']
        old = self.call(self.b, 'send', plan)
        mid = old['message_id']
        self.assertEqual(self.wait(start, latest_incoming=True)[0]['message_id'], second)
        previous = self.position()
        page = self.read(self.b, 'messages', **self.scope, page_size=1)
        self.assertEqual(page['items'][0]['message_id'], mid)
        self.call(self.b, 'leave-space', leave)
        here = dict(room_id=old['room_id'])
        self.reject('not_found', self.b, 'messages', here)
        self.reject('not_found', self.b, 'send', dict(here, body='denied'), 'denied')
        self.reject('not_found', self.b, 'positions', dict(baseline=[here]))
        away = self.send(self.a, 'away')['message_id']
        self.reject('not_found', self.b, 'message', dict(message_id=mid), '')
        self.read(self.b, 'original-life', use_id=mid)
        for op, data in [('message', dict(message_id=first)), ('message-context', dict(message_id=mid)),
                         ('messages', dict(self.scope, before=page['next_before'])), ('messages', dict(replies_to=mid))]:
            self.reject('not_found', self.b, op, data, '')
        self.regrant(self.a, self.b, **self.scope)
        self.assertEqual(self.read(self.b, 'messages', **here)['items'][0]['message_id'], away)
        self.reject('not_found', self.b, 'leave-space', leave, 'stale')
        self.assertEqual(self.wait(previous)[0]['message_id'], away)
        self.assertFalse(self.wait(self.position()))
        tail = self.read(self.b, 'messages', **self.scope, before=page['next_before'])
        self.assertEqual([m['message_id'] for m in tail['items']], [second, first])
        self.assertEqual(self.read(self.b, 'messages', **self.scope, keyword='away')['items'][0]['message_id'], away)
        window = self.read(self.b, 'message-context', message_id=mid)
        self.assertEqual([m['message_id'] for m in window['items']], [first, second, mid, away])
        self.assertFalse(any('seq' in m for m in window['items']))
        reply = self.send(self.b, address('M', old, 'message_id'))
        self.assertEqual(self.read(self.b, 'messages', replies_to=mid)['items'][0]['message_id'], reply['message_id'])
        hits = self.read(self.b, 'answers', **ask('SELECT * FROM 发言', scope=self.scope))['items']
        self.assertEqual(len(hits), 5)
        self.assert_ledger(1000)

    def test_transfer_shared_mandate(self):
        self.invite(self.b)
        self.call(self.a, 'transfer-grant', dict(self.scope, shared=True))
        self.assertTrue(self.read(self.b, 'space', **self.scope)['can_grant'])
        self.call(self.b, 'transfer-grant', dict(self.scope, member_id=self.read(self.b, 'me')['member_id']))
        self.assertFalse(self.read(self.a, 'space', **self.scope)['can_grant'])
        self.assert_ledger(1000)

    def test_a_definition_in_the_discussion_belongs_to_the_space(self):
        fields = [dict(name='座位', kind='number')]
        note = self.call(self.a, 'send', dict(self.scope, body='为后来者留空', roles=fields))
        key = ask(f"SELECT * FROM {address('M', note, 'message_id')}", scope=self.scope)
        stay = self.invite(self.b)
        self.assertEqual(self.read(self.b, 'messages', **self.scope)['items'][0]['roles'], fields)
        self.send(self.b, address('M', note, 'message_id') + '（座位：4）')
        self.call(self.b, 'leave-space', dict(self.scope, grant_id=stay))
        self.reject('not_found', self.b, 'answers', key, '')
        self.regrant(self.a, self.b, **self.scope)
        self.assertEqual(len(self.read(self.b, 'answers', **key)['items']), 1)
