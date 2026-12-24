"""Navigate by signatory and immutable round, never by the current assignee."""
from .guild import GuildTest, POST, key_hash


class Cooperation(GuildTest):
    def test_round_visibility_and_revocation(self):
        a, b, c = self.a, self.b, self.c
        bob = self.read(b, 'me')['member_id']
        carol = self.call(c, 'join', self.invitation())['member_id']
        first = self.call(a, 'dm', dict(member_id=bob, body='private'))
        room = dict(room_id=first['room_id'])
        mid = first['message_id']
        self.reject('not_found', a, 'dm', dict(member_id=carol, references=[dict(message_id=mid)], body='no'), 'cross')
        self.reject('not_found', c, 'resolve-chat', room)
        self.reject('invalid_fields', b, 'send', dict(reply_to_id=mid, reply_items=[1], body='no'))
        self.call(b, 'send', dict(reply_to_id=mid, body='answer'))
        ended = self.call(a, 'resolve-chat', room)
        self.assertEqual(self.call(a, 'resolve-chat', room), ended)
        self.assertEqual(self.read(a, 'context', **room)['context']['room']['unread'], 1)
        offer = self.call(a, 'propose-record', dict(**room, resolution_id=ended['resolution_id'], summary='public'))
        decision = dict(record_id=offer['record_id'])
        self.reject('state_changed', a, 'approve-record', decision)
        self.reject('not_found', c, 'approve-record', decision)
        self.reject('not_found', c, 'withdraw-record', decision)
        self.assertFalse(self.read(c, 'records', member_id=bob)['items'])
        self.call(b, 'approve-record', decision)
        published, = self.read(c, 'records', member_id=bob)['items']
        self.assertNotIn('room_id', published)
        self.assertNotIn('private', str(published))
        self.call(b, 'withdraw-record', decision)
        self.call(b, 'approve-record', decision)  # receipt replay never re-publishes
        self.assertFalse(self.read(c, 'records', member_id=bob)['items'])

    def test_replacement_worker_does_not_inherit_the_previous_round(self):
        peer = self.read(self.a, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        task = self.call(self.a, 'post', POST)['task_id']
        old = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        self.call(self.b, 'abandon', dict(attempt_id=old, body='private'))
        current = self.call(self.c, 'take', dict(task_id=task, version=2))['attempt_id']
        self.call(self.c, 'submit', dict(attempt_id=current, body='new delivery'))
        self.reject('not_found', self.b, 'show', dict(task_id=task))
        for person, mine, hidden in [(self.b, old, current), (self.c, current, old)]:
            page = self.read(person, 'cooperation', member_id=peer, page_size=1)
            item, = page['items']
            self.assertEqual(item['attempt_id'], mine)
            self.assertIsNone(page['next_before'])
            self.assertNotIn(hidden, str(page))
            self.assertNotIn(hidden, str(self.read(person, 'attempt', attempt_id=mine, include_evidence=True)))
            self.reject('not_found', person, 'attempt', dict(attempt_id=hidden, include_evidence=True))
            self.assertEqual(self.read(person, 'history', attempt_id=hidden)['items'], [])

    def test_subcontract_and_retake_without_profiles(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        carol = self.call(self.c, 'join', self.invitation())['member_id']
        outsider = key_hash()
        self.call(outsider, 'join', self.invitation())
        task = self.call(self.a, 'post', dict(POST, target_member_id=bob))['task_id']
        old = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        room = self.call(self.a, 'dm', dict(member_id=bob, attempt_id=old, body='first'))['room_id']
        self.call(self.b, 'dm', dict(member_id=alice, body='unrelated'))
        child = self.call(self.b, 'post', dict(POST, parent_attempt_id=old))['task_id']
        sub = self.call(self.c, 'take', dict(task_id=child, version=1))['attempt_id']
        self.call(self.c, 'submit', dict(attempt_id=sub, body='proof'))
        self.call(self.b, 'abandon', dict(attempt_id=old, body='missing page'))
        new = self.call(self.b, 'take', dict(task_id=task, version=2), 'second')['attempt_id']
        self.call(self.b, 'submit', dict(attempt_id=new, body='translation'))
        self.call(self.a, 'accept', dict(attempt_id=new))
        page = self.read(self.b, 'cooperation', member_id=alice, page_size=1)
        self.assertEqual(page['room_id'], room)
        latest, = page['items']
        self.assertEqual((latest['attempt_id'], latest['publisher'], latest['worker_reward_g']), (new, alice, 500))
        self.assertEqual(self.read(self.b, 'attempt', attempt_id=new, include_evidence=True)['submission']['body'], 'translation')
        first, = self.read(self.b, 'cooperation', member_id=alice, before=page['next_before'])['items']
        self.assertEqual((first['attempt_id'], first['worker_reward_g']), (old, 0))
        earlier = self.read(self.b, 'attempt', include_evidence=True, attempt_id=first['attempt_id'])
        self.assertEqual((earlier['version'], earlier['criteria'], earlier['failure']['body']), (1, 'text', 'missing page'))
        self.assertNotIn('member_filter', earlier['terms'])
        self.assertNotIn('submission', earlier)
        self.assertNotIn('has_children', self.read(self.a, 'attempt', attempt_id=old))
        self.assertEqual(self.read(self.a, 'list', parent_attempt_id=old)['items'], [])
        mail, = self.read(self.b, 'messages', attempt_id=old)['items']
        self.assertEqual(mail['body'], 'first')
        rows = self.read(self.b, 'history', attempt_id=old)['items']
        self.assertEqual([r['event_id'] for r in rows], [earlier['closing_event_id'], earlier['take_event_id']])
        direct, = self.read(self.b, 'list', parent_attempt_id=old)['items']
        self.assertEqual((direct['task_id'], direct['state']), (child, 'submitted'))
        self.assertEqual(self.read(self.b, 'list', parent_attempt_id=new)['items'], [])
        self.call(self.b, 'accept', dict(attempt_id=sub))
        job, = self.read(self.b, 'cooperation', member_id=carol)['items']
        self.assertEqual((job['publisher'], job['worker'], job['parent_attempt_id']), (bob, carol, old))
        receipt = self.read(self.b, 'attempt', include_evidence=True, attempt_id=job['attempt_id'])
        self.assertEqual(receipt['submission']['body'], 'proof')
        pay, = self.read(self.b, 'history', attempt_id=sub)['items']
        self.assertEqual((pay['event_id'], pay['amount_g']), (receipt['closing_event_id'], 500))
        for who in (self.a, outsider):
            self.reject('not_found', who, 'attempt', dict(attempt_id=sub, include_evidence=True))
            self.assertFalse(self.read(who, 'history', attempt_id=sub)['items'])
        for who in (self.c, outsider):
            self.reject('not_found', who, 'attempt', dict(attempt_id=old, include_evidence=True))
            self.reject('not_found', who, 'messages', dict(attempt_id=old))
            empty = self.read(who, 'cooperation', member_id=alice)
            self.assertEqual((empty['items'], empty['room_id'], empty['next_before']), ([], None, None))
