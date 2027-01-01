"""A display name identifies neither an audience nor a beneficiary."""
from .guild import GuildTest


class Names(GuildTest):
    personal = 10
    def test_same_name_at_admission_and_after_edits(self):
        alice = self.read(self.a, 'me')['member_id']
        invitation = self.invitation()
        self.reject('invalid_name', self.c, 'join', dict(invitation, name='abc\u202edef'))
        joined = self.call(self.c, 'join', dict(invitation, name='same'))
        carol = joined['member_id']
        self.assertNotEqual(carol, alice)
        self.assertEqual(joined['name'], 'same')
        first = self.read(self.b, 'people', keyword='SAME', page_size=1)
        second = self.read(self.b, 'people', keyword='SAME', before=first['next_before'])
        self.assertEqual({m['member_id'] for m in first['items'] + second['items']}, {alice, carol})
        self.assertIsNone(second['next_before'])

        rename = dict(name='星月　ليلى')
        receipt = self.call(self.c, 'set-name', rename)
        self.assertEqual(receipt['name'], '星月 ليلى')
        for name in ('星\n月', '星\u200b月', '星\u2066月', alice):
            self.reject('invalid_name', self.c, 'set-name', dict(name=name), 'invalid')
        self.assertEqual(self.read(self.b, 'profile', member_id=carol)['name'], receipt['name'])
        self.assertEqual(self.call(self.c, 'set-name', {}, 'clear')['name'], carol)
        self.assertEqual(self.call(self.c, 'set-name', rename), receipt)
        self.assertEqual(self.read(self.c, 'me')['name'], carol)
        self.call(self.c, 'set-name', dict(name='same'), 'return')
        self.now = '2035-02-01T00:00:00.000+00:00'
        self.call(self.a, 'scan')
        for actor in self.a, self.c:
            self.assertEqual(self.read(actor, 'me')['name'], 'same')
            self.assertEqual(self.read(actor, 'wallet')['available_g'], 10 if actor == self.a else 0)
        self.assert_ledger(1000)

    def test_group_and_space_share_names_but_not_authority(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.call(self.b, 'set-name', dict(name='same'))['member_id']
        carol = self.call(self.c, 'join', dict(self.invitation(), name='same'))['member_id']
        group = self.circle(self.b, '同名', alice, carol)
        room = dict(room_id=group['room_id'])
        self.call(self.a, 'send', dict(room, body='一'))
        self.call(self.c, 'send', dict(room, body='二'))
        page = self.read(self.b, 'unread', **room)
        self.assertEqual({m['member_id'] for m in page['room']['members']}, {alice, bob, carol})
        self.assertEqual([(m['name'], m['sender']) for m in page['items']], [('same', alice), ('same', carol)])

        space = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        self.call(self.a, 'grant-entry', dict(space, member_id=carol))
        self.reject('forbidden', self.b, 'enter-space', space)
        self.call(self.c, 'enter-space', space)
        self.assertEqual(set(self.read(self.c, 'space', **space)['member_ids']), {alice, carol})
        letter = self.call(self.b, 'send', dict(member_id=carol, body='只给你'))
        self.call(self.c, 'set-name', dict(name='青豆'))
        self.reject('forbidden', self.c, 'grant-entry', dict(space, member_id=bob))
        self.assertEqual([m['sender'] for m in self.read(self.b, 'messages', **room)['items']], [carol, alice])
        self.assertEqual(self.read(self.c, 'message', message_id=letter['message_id'])['body'], '只给你')
        self.reject('not_found', self.a, 'message', dict(message_id=letter['message_id']), '')
        again = self.call(self.b, 'send', dict(member_id=carol, body='还是你'), 'again')
        self.assertEqual(again['room_id'], letter['room_id'])
        self.assertFalse(self.read(self.b, 'messages', member_id=alice)['items'])
