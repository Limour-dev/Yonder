"""Public discovery, conversation isolation and explicit read boundaries."""

from tests.guild import GuildTest, NOW, POST, key_hash
from yonder.common import deadline_after
from yonder.store import connect


class Social(GuildTest):
    def setUp(self):
        super().setUp()
        self.aid = self.call(self.a, 'me')['member_id']
        self.bid = self.call(self.b, 'me')['member_id']
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']

    def test_record_needs_fresh_opt_in_and_only_the_service_supplies_counts(self):
        ref = {'member_id': self.bid}
        bio = {'body': 'accepted 999'}
        share = bio | {'share_record': True}
        for value in (False, 1, 'true', None):
            self.reject('invalid_fields', self.b, 'publish-profile', bio | {'share_record': value})
        self.reject('invalid_fields', self.b, 'publish-profile', share | {'closed_counts': {'accepted': 999}})
        self.reject('invalid_fields', self.a, 'publish-profile', share | ref)
        self.call(self.b, 'publish-profile', bio)
        self.reject('invalid_fields', self.c, 'profile', ref | {'share_record': True})
        self.assertNotIn('closed_counts', self.call(self.a, 'profile', ref))
        self.reject('idempotency_conflict', self.b, 'publish-profile', share)
        receipt = self.call(self.b, 'publish-profile', share, 'allow')
        self.assertIs(receipt['share_record'], True)
        hit, = self.call(self.c, 'people', {'before': 0})['items']
        self.assertIs(hit['share_record'], True)
        self.assertNotIn('closed_counts', hit)
        profile = self.call(self.c, 'profile', ref)
        self.assertEqual(profile['closed_counts'], dict(accepted=0, settled=0, abandoned=0, timed_out=0))
        self.assertFalse(self.call(self.c, 'people', {'before': 0, 'keyword': 'settled'})['items'])
        self.call(self.b, 'publish-profile', bio, 'stop')
        self.assertEqual(self.call(self.b, 'publish-profile', share, 'allow'), receipt)
        stopped = self.call(self.c, 'profile', ref)
        self.assertIs(stopped['share_record'], False)
        self.assertNotIn('closed_counts', stopped)
        self.call(self.b, 'publish-profile', share, 'again')
        self.call(self.b, 'hide-profile')
        self.call(self.b, 'publish-profile', share, 'again')
        self.reject('not_found', self.c, 'profile', ref)
        self.assertFalse(self.call(self.c, 'people', {'before': 0})['items'])

    def test_credit_only_by_separate_consent_and_no_client_supplied_grade(self):
        ref = {'member_id': self.bid}
        bio = {'body': 'A'}
        share = bio | {'share_credit': True}
        self.reject('invalid_fields', self.c, 'credit', ref)
        self.reject('invalid_fields', self.c, 'profile', ref | {'share_credit': True})
        self.reject('invalid_fields', self.b, 'publish-profile', share | {'credit': {'level': 'A'}})
        for value in (False, 1, 'true', None):
            self.reject('invalid_fields', self.b, 'publish-profile', bio | {'share_credit': value})
        receipt = self.call(self.b, 'publish-profile', share)
        self.assertIs(receipt['share_credit'], True)
        self.reject('idempotency_conflict', self.b, 'publish-profile', bio)
        hit, = self.call(self.a, 'people', {'before': 0})['items']
        self.assertIs(hit['share_credit'], True)
        self.assertNotIn('credit', hit)
        profile = self.call(self.c, 'profile', ref)
        self.assertEqual(profile['credit'], dict(version=1, level='unrated'))
        self.assertNotIn('closed_counts', profile)
        self.call(self.b, 'publish-profile', bio | {'share_record': True}, 'replace')
        self.assertEqual(self.call(self.b, 'publish-profile', share), receipt)
        self.assertNotIn('credit', self.call(self.c, 'profile', ref))
        self.call(self.b, 'publish-profile', share, 'again')
        self.call(self.b, 'hide-profile')
        self.reject('not_found', self.c, 'profile', ref)

    def test_public_previews_history_and_opt_in_discovery(self):
        self.assertFalse(self.call(self.b, 'people', {'before': 0})['items'])
        self.call(self.a, 'publish-profile', {'body': '我做 Python 工具'})
        for keyword in ('python', '工具', 'SAME'):
            page = self.call(self.c, 'people', {'before': 0, 'keyword': keyword})
            self.assertEqual([p['member_id'] for p in page['items']], [self.aid])
        for n in range(21):
            data = {'body': str(n) + '字' * 100}
            sent = self.call(self.a, 'chat', data, str(n))
        self.assertEqual(sent, self.call(self.a, 'chat', data, '20'))
        self.reject('idempotency_conflict', self.a, 'chat', {'body': 'changed'}, '20')
        self.reject('invalid_text', self.a, 'chat', {'body': ' '})
        self.reject('invalid_text', self.a, 'chat', {'body': '字' * 1001})
        lobby = self.call(self.b, 'lobby')['chat']
        self.assertEqual(len(lobby['public']), 10)
        first = lobby['public'][0]
        self.assertEqual((first['sender'], first['name'], first['seq']), (self.aid, 'same', 21))
        self.assertTrue(first['truncated'])
        self.assertIs(first['profile_published'], True)
        self.assertEqual(first['preview'], data['body'][:100])
        self.assertFalse(self.call(self.b, 'lobby', {'chat_limit': 0})['chat']['public'])
        self.reject('invalid_integer', self.b, 'lobby', {'chat_limit': 21})
        page = self.call(self.b, 'messages', {'before': 0})
        self.assertEqual(page['items'][0]['body'], data['body'])
        self.assertEqual(self.call(self.b, 'messages', {'before': page['next_before']})['items'][0]['seq'], 1)
        self.call(self.a, 'hide-profile')
        self.reject('not_found', self.b, 'profile', {'member_id': self.aid})
        sender = self.call(self.b, 'messages', {'before': 0})['items'][0]
        self.assertIs(sender['profile_published'], False)
        self.assertIs(self.call(self.b, 'lobby')['chat']['public'][0]['profile_published'], False)
        self.call(self.b, 'dm', {'member_id': sender['sender'], 'body': 'available?'})
        self.assertEqual(self.call(self.a, 'inbox', {'before': 0})['total_unread'], 1)
        self.now = '2030-03-01T00:00:00.000000+00:00'
        self.assertEqual(self.call(self.b, 'lobby')['chat']['public'][0]['name'], self.aid)

    def test_private_rooms_exclude_even_founder_and_bind_both_directions(self):
        left, right = self.race((self.b, 'dm', {'member_id': self.cid, 'body': 'secret'}),
                                (self.c, 'dm', {'member_id': self.bid, 'body': 'reply'}))
        self.assertEqual(left['room_id'], right['room_id'])
        self.assertEqual({left['seq'], right['seq']}, {1, 2})
        group = self.call(self.b, 'group', {'title': 'team', 'member_ids': [self.cid]})
        note = self.call(self.c, 'send', {'room_id': group['room_id'], 'body': 'secret'})
        for receipt in (left, note):
            ref = {'room_id': receipt['room_id']}
            self.reject('not_found', self.a, 'messages', ref | {'before': 0})
            self.reject('not_found', self.a, 'unread', ref)
            self.reject('not_found', self.a, 'read-chat', ref | {'message_ids': [receipt['message_id']]})
            self.reject('not_found', self.a, 'send', ref | {'body': 'intruder'})
        self.assertFalse(self.call(self.a, 'inbox', {'before': 0})['items'])
        self.assertFalse(self.call(self.a, 'people', {'before': 0, 'keyword': 'secret'})['items'])
        self.assertFalse(self.call(self.b, 'messages', {'before': 0})['items'])
        lobby = self.call(self.b, 'lobby')
        self.assertNotIn('secret', str(lobby))
        self.assertEqual(lobby['chat']['unread'], {'dm': 1, 'group': 1})
        self.assert_ledger(3000)

    def test_replies_are_room_bound_even_for_shared_audiences_and_founder(self):
        public = self.call(self.a, 'chat', dict(body='public'))['message_id']
        dm = self.call(self.b, 'dm', dict(member_id=self.cid, body='private'))
        group = self.call(self.b, 'group', dict(title='team', member_ids=[self.cid]))['room_id']
        secret = dm['message_id']
        note = self.call(self.c, 'send', dict(room_id=group, body='team'))['message_id']
        for actor, room, mid in ((self.a, group, note), (self.a, dm['room_id'], secret),
                                 (self.b, group, secret), (self.c, dm['room_id'], note),
                                 (self.b, group, public), (self.c, group, '0' * 32)):
            self.reject('not_found', actor, 'message', dict(room_id=room, message_id=mid))
            self.reject('not_found', actor, 'send', dict(room_id=room, reply_to_id=mid, body='bad'), 'bad')
        self.reject('not_found', self.c, 'message', dict(message_id=secret))
        self.reject('not_found', self.c, 'chat', dict(reply_to_id=secret, body='bad'))
        self.reject('not_found', self.b, 'dm', dict(member_id=self.aid, body='bad', reply_to_id=secret), 'bad')
        self.assertFalse(self.call(self.a, 'inbox', dict(before=0))['items'])
        self.reject('invalid_text', self.c, 'chat', dict(body='bad', reply_to_id=1))
        self.reject('invalid_fields', self.c, 'message', dict(message_id=public, member_id=self.aid))
        self.call(self.c, 'chat', dict(reply_to_id=public, body='response'))
        self.assertEqual(self.call(self.b, 'lobby')['chat']['public'][0]['reply_to_id'], public)
        self.assertEqual(self.call(self.b, 'message', dict(message_id=public))['body'], 'public')
        data = dict(room_id=group, body='reply', reply_to_id=note)
        receipt, retry = self.race((self.b, 'send', data), (self.b, 'send', data))
        self.assertEqual(receipt, retry)
        self.assertEqual(receipt['reply_to_id'], note)
        self.reject('idempotency_conflict', self.b, 'send', data | dict(reply_to_id=receipt['message_id']))
        item, = self.call(self.c, 'unread', dict(room_id=group))['items']
        self.assertEqual(item['reply_to_id'], note)
        self.assertNotIn('team', str(item))
        self.assert_ledger(3000)

    def test_dm_history_by_member_is_private_and_read_only(self):
        ref = {'member_id': self.cid, 'before': 0}
        self.call(self.a, 'chat', {'body': 'public'})
        empty = self.call(self.b, 'messages', ref)
        self.assertEqual((empty['room'], empty['items'], empty['next_before']), (None, [], None))
        self.assertFalse(self.call(self.c, 'inbox', {'before': 0})['items'])
        first = self.call(self.c, 'dm', {'member_id': self.bid, 'body': 'first'})
        room = {'room_id': first['room_id']}
        for i in range(20):
            self.call(self.c, 'send', room | {'body': str(i)}, str(i))
            # B and C also share enough two-person groups to push the DM off page one.
            self.call(self.b, 'group', {'title': 'team', 'member_ids': [self.cid]}, str(i))
        inbox = self.call(self.b, 'inbox', {'before': 0})
        self.assertTrue(all(r['kind'] == 'group' for r in inbox['items']))
        page = self.call(self.b, 'messages', ref)
        self.assertEqual(page, self.call(self.b, 'messages', room | {'before': 0}))
        self.assertEqual(page['room']['unread'], 21)
        older = self.call(self.b, 'messages', ref | {'before': page['next_before']})
        self.assertEqual([m['message_id'] for m in older['items']], [first['message_id']])
        self.assertEqual(self.call(self.b, 'unread', room)['items'][0]['body'], 'first')
        self.assertEqual(self.call(self.b, 'inbox', {'before': 0}), inbox)
        self.assertEqual(self.call(self.c, 'messages', ref | {'member_id': self.bid})['room']['unread'], 0)
        for peer in (self.bid, self.cid, '0' * 32):
            self.assertEqual(self.call(self.a, 'messages', ref | {'member_id': peer}), empty)
        self.reject('invalid_text', self.a, 'messages', ref | {'member_id': 'public'})
        self.reject('invalid_fields', self.a, 'messages', ref | room)
        self.reject('invalid_fields', self.a, 'messages', ref | {'actor': self.bid})

    def test_attempt_labels_bind_the_original_pair_not_the_current_worker(self):
        task = self.call(self.b, 'post', POST)['task_id']
        attempt = self.call(self.c, 'take', dict(task_id=task, version=1))['attempt_id']
        label = dict(attempt_id=attempt)
        query = label | dict(before=0)
        self.assertIsNone(self.call(self.b, 'messages', query)['room'])
        self.reject('invalid_fields', self.b, 'dm', label | dict(member_id=self.aid, body='wrong person'))
        self.assertFalse(self.call(self.b, 'inbox', dict(before=0))['items'])
        note = label | dict(member_id=self.bid, body='first attempt')
        receipt = self.call(self.c, 'dm', note)
        self.assertEqual(receipt['attempt_id'], attempt)
        self.call(self.c, 'abandon', label | dict(body='stopped'))
        second = self.call(self.a, 'take', dict(task_id=task, version=2))['attempt_id']
        self.assertEqual(self.call(self.c, 'dm', note), receipt)
        self.reject('idempotency_conflict', self.c, 'dm', dict(member_id=self.bid, body=note['body']))
        # The founder, even as the new worker, cannot open the former pair's DM.
        self.reject('not_found', self.a, 'messages', query)
        self.reject('not_found', self.a, 'dm', note)
        self.reject('not_found', self.c, 'messages', dict(before=0, attempt_id=second))
        self.assertIsNone(self.call(self.b, 'messages', dict(before=0, attempt_id=second))['room'])
        outside = dict(before=0, outside_attempt_id=attempt)
        self.reject('not_found', self.a, 'messages', outside)
        self.assertIsNone(self.call(self.b, 'messages', dict(before=0, outside_attempt_id=second))['room'])
        self.assertEqual(self.call(self.b, 'messages', outside)['items'], [])
        self.reject('invalid_text', self.b, 'messages', dict(before=0, outside_attempt_id='public'))
        for extra in (label, dict(member_id=self.cid), dict(room_id=receipt['room_id'])):
            self.reject('invalid_fields', self.b, 'messages', outside | extra)
        self.reject('invalid_fields', self.b, 'dm', dict(member_id=self.cid, body='x', outside_attempt_id=attempt))
        room = dict(room_id=receipt['room_id'])
        group = self.call(self.b, 'group', dict(title='same pair', member_ids=[self.cid]))
        self.reject('invalid_fields', self.b, 'send', label | dict(room_id=group['room_id'], body='group'))
        self.reject('invalid_fields', self.b, 'send', room | dict(attempt_id=second, body='different worker'))
        self.reject('invalid_fields', self.b, 'chat', label | dict(body='public'))
        self.reject('invalid_fields', self.b, 'messages', query | room)
        self.reject('invalid_fields', self.b, 'messages', query | dict(member_id=self.cid))
        self.reject('invalid_fields', self.b, 'unread', room | label)
        self.reject('invalid_text', self.b, 'messages', dict(before=0, attempt_id='public'))
        self.assertEqual(self.call(self.b, 'messages', query)['items'][0]['body'], note['body'])
        self.assert_ledger(3000)

    def test_labeled_history_filters_before_paging_without_splitting_unread(self):
        task = self.call(self.a, 'post', POST)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        query = dict(before=0, attempt_id=attempt)
        plain = self.call(self.a, 'dm', dict(member_id=self.bid, body=attempt))
        room = dict(room_id=plain['room_id'])
        empty = self.call(self.b, 'messages', query)
        self.assertFalse(empty['items'])
        self.assertEqual(empty['room']['unread_by_label'], dict(matching=0, other=0, unlabeled=1))
        for i in range(21):
            self.call(self.a, 'send', room | dict(attempt_id=attempt, body=str(i)), str(i))
            self.call(self.b, 'send', room | dict(body='unrelated'), str(i))
        first = self.call(self.b, 'messages', query)
        self.assertEqual(first['attempt_id'], attempt)
        self.assertEqual([m['body'] for m in first['items']], list(map(str, range(20, 0, -1))))
        last = self.call(self.b, 'messages', query | dict(before=first['next_before']))
        item, = last['items']
        self.assertEqual((item['body'], item['attempt_id'], last['next_before']), ('0', attempt, None))
        self.assertEqual(last['room']['unread'], 22)
        for page in (first, last):
            self.assertEqual(page['room']['unread_by_label'], dict(matching=21, other=0, unlabeled=1))
        self.reject('unread_changed', self.b, 'read-chat', room | dict(message_ids=[item['message_id']]))
        unread = self.call(self.b, 'unread', room)['items']
        self.assertNotIn('attempt_id', unread[0])
        self.assertEqual(unread[1], item)
        self.assertEqual(self.call(self.b, 'inbox', dict(before=0))['total_unread'], 22)
        self.assertNotIn('unread_by_label', self.call(self.b, 'messages', room | dict(before=0))['room'])
        self.call(self.b, 'read-chat', room | dict(message_ids=[m['message_id'] for m in unread]))
        updated = self.call(self.b, 'messages', query)['room']
        self.assertEqual(updated['unread'], 2)
        self.assertEqual(updated['unread_by_label'], dict(matching=2, other=0, unlabeled=0))
        self.assertEqual(self.call(self.a, 'messages', query)['room']['unread_by_label'],
                         dict(matching=0, other=0, unlabeled=21))

    def test_outside_attempt_pages_incoming_history_across_the_read_cursor(self):
        task = self.call(self.a, 'post', POST)['task_id']
        old = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        self.call(self.b, 'abandon', dict(attempt_id=old, body='stopped'))
        current = self.call(self.b, 'take', dict(task_id=task, version=2), 'again')['attempt_id']
        correction = self.call(self.b, 'dm', dict(member_id=self.aid, attempt_id=old, body='correction'))
        room = dict(room_id=correction['room_id'])
        self.call(self.a, 'read-chat', room | dict(message_ids=[correction['message_id']]))
        data = dict(member_id=self.aid, attempt_id=current, body='current', reply_to_id=correction['message_id'])
        current_note = self.call(self.b, 'dm', data, 'reply')
        self.call(self.a, 'send', room | dict(body='own reply', reply_to_id=current_note['message_id']))
        labeled = self.call(self.a, 'messages', dict(before=0, attempt_id=current))
        item, = labeled['items']
        self.assertNotIn('correction', str(labeled))
        self.assertEqual(item['reply_to_id'], correction['message_id'])
        original = self.call(self.a, 'message', room | dict(message_id=item['reply_to_id']))
        self.assertEqual((original['body'], original['attempt_id']), ('correction', old))
        self.assertNotIn('reply_to_id', original)
        self.assertEqual(self.call(self.a, 'unread', room)['items'], [item])
        # A review cites the already-read correction, not the latest attempt or the reply to it.
        plan = dict(member_id=self.bid, message_id=correction['message_id'], body='which page?', duration_seconds=60)
        opened = self.call(self.a, 'request-review', plan)
        ref = dict(request_id=opened['request_id'])
        pending, = self.call(self.b, 'requests', dict(before=0))['items']
        self.assertEqual((pending['message_id'], pending['attempt_id']), (correction['message_id'], old))
        before = self.call(self.a, 'show', dict(task_id=task))
        self.call(self.b, 'respond', ref | dict(response='accept'), 'yes')
        self.call(self.b, 'respond', ref | dict(response='complete', body='page 3'), 'report')
        self.assertEqual(self.call(self.a, 'show', dict(task_id=task)), before)
        for i in range(20):
            self.call(self.b, 'send', room | dict(body=str(i)), str(i))
        self.call(self.c, 'dm', dict(member_id=self.aid, body='different room'))

        query = dict(before=0, outside_attempt_id=current)
        first = self.call(self.a, 'messages', query)
        self.assertEqual(first['outside_attempt_id'], current)
        self.assertNotIn('attempt_id', first)
        self.assertEqual([m['body'] for m in first['items']], list(map(str, range(19, -1, -1))))
        last = self.call(self.a, 'messages', query | dict(before=first['next_before']))
        item, = last['items']
        self.assertEqual((item['body'], item['attempt_id'], last['next_before']), ('correction', old, None))
        for page in (first, last):
            self.assertEqual(page['room']['unread_by_label'], dict(matching=1, other=0, unlabeled=20))
            self.assertEqual(page['room']['unread'], 21)
        self.assertEqual(self.call(self.a, 'unread', room)['items'][0]['body'], 'current')
        reply, = self.call(self.b, 'messages', query)['items']
        self.assertEqual(reply['body'], 'own reply')
        self.assertNotIn('attempt_id', reply)
        self.assertEqual(reply['reply_to_id'], current_note['message_id'])

    def test_ack_exact_oldest_prefix_with_own_replies_and_late_arrivals(self):
        data = {'title': 'review', 'member_ids': [self.bid, self.cid]}
        group = self.call(self.a, 'group', data)
        self.assertEqual(group, self.call(self.a, 'group', data))
        ref = {'room_id': group['room_id']}
        ids = []
        for n in range(21):
            ids.append(self.call(self.a, 'send', ref | {'body': str(n)}, str(n))['message_id'])
            if n == 1:
                self.call(self.b, 'send', ref | {'body': 'own'})
        page = self.call(self.b, 'unread', ref)
        self.assertEqual([m['message_id'] for m in page['items']], ids[:20])
        self.assertEqual(self.call(self.b, 'messages', ref | {'before': 0})['room']['unread'], 21)
        for invalid in (ids[1:3], ids[::-1], ids, [ids[0], ids[2]]):
            self.reject('unread_changed', self.b, 'read-chat', ref | {'message_ids': invalid})
        ack = ref | {'message_ids': ids[:20]}
        receipt = self.call(self.b, 'read-chat', ack)
        self.assertEqual(receipt, self.call(self.b, 'read-chat', ack))
        self.reject('unread_changed', self.b, 'read-chat', ack, 'another-device')
        self.assertEqual([m['message_id'] for m in self.call(self.b, 'unread', ref)['items']], ids[20:])
        self.assertEqual(self.call(self.c, 'inbox', {'before': 0})['total_unread'], 22)
        self.assertEqual(self.call(self.a, 'inbox', {'before': 0})['total_unread'], 1)

    def test_invalid_recipients_cannot_leave_partial_rooms(self):
        for other in (self.aid, '0' * 32):
            self.reject('invalid_members', self.a, 'dm', {'member_id': other, 'body': 'test'})
            self.reject('invalid_members', self.a, 'group', {'title': 'test', 'member_ids': [self.bid, other]})
        self.reject('invalid_fields', self.a, 'group', {'title': 'x', 'member_ids': [self.bid, self.bid]})
        self.reject('invalid_text', self.a, 'send', {'body': 'private', 'room_id': 'public'})
        self.assertFalse(self.call(self.b, 'inbox', {'before': 0})['items'])


class Spaces(GuildTest):
    def setUp(self):
        super().setUp()
        self.aid = self.call(self.a, 'me')['member_id']
        self.bid = self.call(self.b, 'me')['member_id']
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']
        self.room = self.call(self.b, 'group', dict(title='private group', member_ids=[self.cid]))['room_id']
        self.plan = dict(room_id=self.room, title='handbook')
        self.ref = dict(space_id=self.call(self.b, 'create-space', self.plan)['space_id'])

    def offer(self, peer, kind='invite', version=1, key='offer'):
        data = self.ref | dict(version=version, member_id=peer, kind=kind)
        return dict(offer_id=self.call(self.b, 'offer-space', data, key)['offer_id'])

    def board_item(self, version=1, key='test'):
        plan = self.ref | dict(version=version, title='chapter one', body='read the draft', share_with_future=True)
        return dict(work_id=self.call(self.b, 'open-work', plan, key)['work_id'])

    def test_work_lease_race_renew_expire_and_same_holder_reclaim(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        target = ref | dict(version=2, revision=1)
        lease = target | dict(duration_seconds=60, share_with_future=True)
        self.reject('invalid_fields', self.b, 'claim-work', target | dict(duration_seconds=60))
        self.reject('invalid_duration', self.b, 'claim-work', lease | dict(duration_seconds=604801))
        race = self.race((self.b, 'claim-work', lease), (self.c, 'claim-work', lease))
        self.assertEqual(race.count('work_changed'), 1)
        loser, holder = (self.b, self.c) if race[0] == 'work_changed' else (self.c, self.b)
        receipt = self.call(holder, 'claim-work', lease)
        self.assertIn(receipt, race)
        current = target | dict(revision=2)
        self.reject('work_changed', loser, 'return-work', current)
        self.reject('work_changed', loser, 'claim-work', lease | current)
        self.reject('invalid_duration', holder, 'renew-work', current | dict(duration_seconds=604800))
        renewed = self.call(holder, 'renew-work', current | dict(duration_seconds=30))
        self.assertEqual(renewed['expires_at'], '2030-01-02T03:05:35.000000+00:00')
        self.now = receipt['expires_at']
        note = target | dict(revision=3, kind='blocked', body='missing example', share_with_future=True)
        self.reject('work_changed', loser, 'update-work', note)
        self.reject('invalid_fields', holder, 'update-work', note | dict(share_with_future=False))
        self.reject('invalid_fields', holder, 'update-work', note | dict(kind='invalid'))
        blocked = self.call(holder, 'update-work', note)
        self.assertEqual((blocked['status'], blocked['expires_at']), ('blocked', renewed['expires_at']))
        self.now = renewed['expires_at']
        stale = target | dict(revision=4)
        for action, fields in [('return-work', {}), ('renew-work', dict(duration_seconds=1)), ('update-work', note)]:
            self.reject('work_changed', holder, action, fields | stale, 'expired')
        for row in (self.call(loser, 'work-item', ref), self.call(loser, 'space-work', self.ref | dict(before=0))['items'][0]):
            self.assertEqual((row['status'], row['claimant_id'], row['expires_at']), ('open', None, None))
        self.call(holder, 'claim-work', lease | stale, 'again')
        self.reject('work_changed', holder, 'renew-work', stale | dict(duration_seconds=30), 'old')
        self.call(holder, 'update-work', note | dict(revision=5, kind='progress', body='found it'), 'progress')
        self.assertEqual(self.call(holder, 'claim-work', lease), receipt)  # Replay cannot replace the new lease.
        self.reject('idempotency_conflict', holder, 'claim-work', lease | dict(duration_seconds=61))
        self.reject('work_changed', holder, 'update-work', note | stale, 'late')
        self.assertEqual(self.call(loser, 'work-item', ref)['note'], 'found it')
        self.call(holder, 'return-work', target | dict(revision=6))
        self.call(loser, 'claim-work', lease | dict(revision=7))
        self.reject('work_changed', holder, 'update-work', note | dict(revision=8), 'not-mine')
        self.call(loser, 'update-work', note | dict(revision=8, kind='done', body='checked'))
        self.reject('work_changed', loser, 'update-work', note | dict(revision=9), 'reopen')
        self.reject('work_changed', holder, 'claim-work', lease | dict(revision=9), 'final')
        self.assertEqual(self.call(holder, 'work-item', ref)['status'], 'done')
        self.assert_ledger(3000)

    def test_board_scope_pagination_and_exit_racing_claim(self):
        ref = self.board_item()
        plan = self.ref | dict(version=1, title='review', body='description')
        self.reject('invalid_fields', self.b, 'open-work', plan, 'missing')
        ids = [ref['work_id']] + [self.call(self.b, 'open-work', plan | dict(share_with_future=True), str(i))['work_id']
                                  for i in range(20)]
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        self.reject('not_found', self.b, 'space-work', dict(space_id=other, before=ids[0]))
        page = self.ref | dict(before=0)
        offer = self.offer(self.aid)
        lease = ref | dict(version=2, revision=1, share_with_future=True, duration_seconds=10)
        for actor in (self.a, self.c):
            self.reject('not_found', actor, 'space-work', page)
            self.reject('not_found', actor, 'work-item', ref)
            self.reject('not_found', actor, 'claim-work', lease)
        self.call(self.a, 'decide-space', offer | dict(response='accept'))
        first = self.call(self.a, 'space-work', page)
        last = self.call(self.a, 'space-work', page | dict(before=first['next_before']))
        self.assertEqual([r['work_id'] for r in first['items'] + last['items']], ids[::-1])
        self.assertNotIn('seq', last['items'][0])
        self.assertEqual(self.call(self.a, 'work-item', ref)['body'], 'read the draft')
        self.reject('space_changed', self.a, 'claim-work', lease | dict(version=1))
        race = self.race((self.a, 'claim-work', lease), (self.a, 'leave-space', self.ref | dict(version=2)))
        self.assertIsInstance(race[1], dict)
        self.assertTrue(isinstance(race[0], dict) or race[0] == 'not_found')
        self.assertEqual(self.call(self.b, 'work-item', ref)['status'], 'open')
        self.reject('not_found', self.a, 'work-item', ref)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=3, key='again') | dict(response='accept'), 'again')
        self.reject('space_changed', self.a, 'claim-work', lease, 'stale')
        self.assertIsNone(self.call(self.a, 'work-item', ref)['claimant_id'])

    def test_partner_invitation_consent_visibility_and_withdrawal_race(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        claim = ref | dict(version=2, revision=1, duration_seconds=60, share_with_future=True)
        lease = self.call(self.b, 'claim-work', claim)
        invite = ref | dict(version=2, revision=2, member_id=self.cid)
        self.reject('invalid_members', self.b, 'invite-work', invite | dict(member_id=self.bid))
        self.reject('invalid_members', self.b, 'invite-work', invite | dict(member_id=self.aid))
        self.reject('work_changed', self.c, 'invite-work', invite)
        self.call(self.b, 'invite-work', invite)
        join = claim | dict(revision=3)
        self.reject('not_found', self.a, 'join-work', join)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='more') | dict(response='accept'))
        self.reject('space_changed', self.c, 'join-work', join)
        join.update(version=3)
        current = ref | dict(version=3, revision=3)
        for actor in (self.a, self.b, self.c):
            for item in (self.call(actor, 'work-item', ref), self.call(actor, 'space-work', self.ref | dict(before=0))['items'][0]):
                expected = (None, None, None) if actor == self.a else (self.cid, 'invited', lease['expires_at'])
                self.assertEqual((item['partner_id'], item['partner_state'], item['partner_until']), expected)
        self.reject('work_changed', self.b, 'invite-work', invite | current, 'again')
        self.reject('work_changed', self.a, 'join-work', join)
        self.reject('work_changed', self.a, 'cancel-work-invite', current)
        self.reject('work_changed', self.c, 'return-work', current)
        self.reject('invalid_fields', self.c, 'join-work', join | dict(share_with_future=False))
        race = self.race((self.c, 'join-work', join), (self.b, 'cancel-work-invite', current))
        self.assertEqual(race.count('work_changed'), 1)
        item = self.call(self.a, 'work-item', ref)
        self.assertEqual(item['partner_id'], self.cid if isinstance(race[0], dict) else None)
        self.assertEqual(item['revision'], 4)

    def test_partner_shares_note_but_not_completion_dependencies_or_independent_review(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        claim = ref | dict(version=2, revision=1, duration_seconds=60, share_with_future=True)
        self.call(self.b, 'claim-work', claim)
        note = ref | dict(version=2, revision=2, kind='progress', body='draft', share_with_future=True)
        saved = self.call(self.b, 'update-work', note)
        self.call(self.b, 'invite-work', ref | dict(version=2, revision=3, member_id=self.cid))
        review = ref | dict(version=2, revision=4, body='check', share_with_future=True, note_id=saved['event_id'])
        self.call(self.c, 'review-work', review)  # Neither invitation nor review means acceptance.
        self.reject('work_changed', self.c, 'update-work', note | dict(revision=4))
        join = claim | dict(revision=4, duration_seconds=120)
        joined = self.call(self.c, 'join-work', join)
        self.assertEqual(joined['partner_until'], joined['expires_at'])
        current = ref | dict(version=2, revision=5)
        self.reject('not_independent', self.c, 'review-work', review | current, 'again')
        self.reject('work_changed', self.b, 'cancel-work-invite', current)
        self.reject('work_changed', self.c, 'work-dependency', current | dict(operation='add', share_with_future=True,
                                                                             prerequisite_id=ref['work_id']))
        self.reject('work_changed', self.c, 'update-work', note | current | dict(kind='done'))
        self.call(self.c, 'update-work', note | current | dict(kind='blocked', body='wait'))
        self.reject('work_changed', self.b, 'update-work', note | current, 'stale')
        item = self.call(self.b, 'work-item', ref)
        self.assertEqual((item['status'], item['note_author_id'], item['note']), ('blocked', self.cid, 'wait'))
        self.call(self.b, 'update-work', note | dict(revision=6, kind='done'), 'final')
        self.assertEqual(self.call(self.c, 'join-work', join), joined)
        self.assertIsNone(self.call(self.c, 'work-item', ref)['partner_id'])
        self.reject('work_changed', self.c, 'update-work', note | dict(revision=7), 'closed')
        self.assert_ledger(3000)

    def test_partner_expiry_does_not_release_lead_or_revive_after_renewal(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        target = ref | dict(version=2)
        lease = target | dict(revision=1, duration_seconds=60, share_with_future=True)
        first = self.call(self.b, 'claim-work', lease)
        invite = target | dict(member_id=self.cid, revision=2)
        self.call(self.b, 'invite-work', invite)
        self.call(self.b, 'renew-work', target | dict(revision=3, duration_seconds=90))
        self.now = first['expires_at']
        self.reject('work_changed', self.c, 'join-work', lease | dict(revision=4))
        self.call(self.b, 'invite-work', invite | dict(revision=4), 'again')
        joined = self.call(self.c, 'join-work', lease | dict(revision=5))
        later = self.call(self.b, 'renew-work', target | dict(revision=6, duration_seconds=30), 'later')
        self.assertEqual(later['partner_until'], joined['partner_until'])
        renewed = self.call(self.c, 'renew-work', target | dict(revision=7, duration_seconds=10))
        self.assertLess(joined['partner_until'], renewed['partner_until'])
        self.assertLess(renewed['partner_until'], renewed['expires_at'])
        self.now = renewed['partner_until']
        self.reject('work_changed', self.c, 'renew-work', target | dict(revision=8, duration_seconds=1), 'late')
        item = self.call(self.b, 'space-work', self.ref | dict(before=0))['items'][0]
        self.assertEqual((item['claimant_id'], item['partner_id']), (self.bid, None))
        self.call(self.b, 'invite-work', invite | dict(revision=8), 'new')
        self.call(self.c, 'join-work', lease | dict(revision=9), 'new')
        self.now = renewed['expires_at']
        item = self.call(self.c, 'work-item', ref)
        self.assertEqual((item['status'], item['partner_id']), ('open', None))
        self.call(self.b, 'claim-work', lease | dict(revision=10), 'next')
        self.reject('work_changed', self.c, 'return-work', target | dict(revision=11))

    def test_partner_leaving_space_drops_invitations_and_claims_not_notes(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        active, pending = self.board_item(2), self.board_item(2, 'pending')
        lease = dict(version=2, revision=1, duration_seconds=60, share_with_future=True)
        for ref in (active, pending):
            self.call(self.b, 'claim-work', ref | lease, ref['work_id'])
            self.call(self.b, 'invite-work', ref | dict(version=2, revision=2, member_id=self.cid), ref['work_id'])
        self.call(self.c, 'join-work', active | lease | dict(revision=3))
        self.call(self.c, 'update-work', active | dict(version=2, revision=4, kind='progress', body='ok', share_with_future=True))
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.c, 'work-item', active)
        self.call(self.c, 'decide-space', self.offer(self.cid, version=3, key='again') | dict(response='accept'), 'again')
        self.reject('work_changed', self.c, 'join-work', pending | lease | dict(version=4, revision=4), 'old')
        item = self.call(self.c, 'work-item', active)
        self.assertEqual((item['claimant_id'], item['partner_id'], item['note_author_id']), (self.bid, None, self.cid))
        self.assert_ledger(3000)

    def test_dependencies_follow_live_work_across_expiry_and_handoff(self):
        ref, other = self.board_item(), self.board_item(key='other')
        claim = dict(version=1, revision=1, duration_seconds=60, share_with_future=True)
        link = ref | dict(version=1, revision=2, operation='add', prerequisite_id=other['work_id'], share_with_future=True)
        self.reject('work_changed', self.b, 'work-dependency', link | dict(revision=1))
        lease = self.call(self.b, 'claim-work', ref | claim)
        self.reject('invalid_fields', self.b, 'work-dependency', link | dict(share_with_future=False))
        self.reject('invalid_fields', self.b, 'work-dependency', link | dict(operation='swap'))
        receipt = self.call(self.b, 'work-dependency', link)
        self.assertEqual((receipt['revision'], receipt['expires_at']), (3, lease['expires_at']))
        self.reject('work_changed', self.b, 'work-dependency', link, 'stale')
        self.reject('duplicate_dependency', self.b, 'work-dependency', link | dict(revision=3), 'dup')
        done = dict(version=1, revision=3, kind='done', body='checked', share_with_future=True)
        self.reject('unfinished_prerequisites', self.b, 'update-work', ref | done)
        self.call(self.b, 'update-work', ref | done | dict(kind='blocked'), 'blocked')
        self.call(self.b, 'claim-work', other | claim, 'other')
        self.now = lease['expires_at']
        self.reject('work_changed', self.b, 'work-dependency', link | dict(revision=4, operation='remove'), 'late')
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        item = self.call(self.c, 'work-item', ref)
        first, = item['prerequisites']
        self.assertEqual((first['status'], first['claimant_id'], first['work_id']), ('open', None, other['work_id']))
        self.assertNotIn('body', first)
        page = self.ref | dict(before=0)
        self.assertEqual(self.call(self.c, 'space-work', page)['items'][1]['pending_prerequisites'], 1)
        self.call(self.c, 'claim-work', ref | claim | dict(version=2, revision=4))
        self.reject('space_changed', self.c, 'work-dependency', link | dict(revision=5))
        self.reject('work_changed', self.b, 'work-dependency', link | dict(version=2, revision=5), 'wrong')
        self.call(self.b, 'claim-work', other | claim | dict(version=2, revision=2), 'again')
        self.call(self.b, 'update-work', other | done | dict(version=2))
        self.assertEqual(self.call(self.c, 'space-work', page)['items'][1]['pending_prerequisites'], 0)
        item = self.call(self.c, 'work-item', ref)
        self.assertEqual((item['status'], item['revision'], item['note_kind']), ('claimed', 5, 'blocked'))
        self.assertEqual(item['prerequisites'][0]['status'], 'done')
        self.call(self.c, 'update-work', ref | done | dict(version=2, revision=5))
        self.assertEqual(self.call(self.b, 'work-dependency', link), receipt)
        self.reject('idempotency_conflict', self.b, 'work-dependency', link | dict(operation='remove'))
        self.assert_ledger(3000)

    def test_dependency_scope_bound_and_concurrent_cycles(self):
        a, b, c = [self.board_item(key=k)['work_id'] for k in 'abc']
        claim = dict(version=1, revision=1, duration_seconds=60, share_with_future=True)
        for ref in (a, b, c):
            self.call(self.b, 'claim-work', claim | dict(work_id=ref), ref)
        data = dict(version=1, revision=2, operation='add', share_with_future=True)
        link = data | dict(work_id=a, prerequisite_id=b)
        self.reject('not_found', self.a, 'work-dependency', link)
        self.reject('dependency_cycle', self.b, 'work-dependency', link | dict(prerequisite_id=a))
        space = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        plan = dict(space_id=space, version=1, title='secret', body='text', share_with_future=True)
        outside = self.call(self.b, 'open-work', plan, 'outside')['work_id']
        self.reject('not_found', self.b, 'work-dependency', link | dict(prerequisite_id=outside))
        self.call(self.b, 'work-dependency', link)
        race = self.race((self.b, 'work-dependency', data | dict(work_id=b, prerequisite_id=c), 'bc'),
                         (self.b, 'work-dependency', data | dict(work_id=c, prerequisite_id=a), 'ca'))
        self.assertEqual(race.count('dependency_cycle'), 1)
        self.assertEqual(sum(isinstance(result, dict) for result in race), 1)
        self.call(self.b, 'work-dependency', link | dict(revision=3, operation='remove'), 'remove')
        self.assertFalse(self.call(self.b, 'work-item', dict(work_id=a))['prerequisites'])
        for i in range(10):
            extra = self.board_item(key=str(i))['work_id']
            self.call(self.b, 'work-dependency', link | dict(revision=4+i, prerequisite_id=extra), str(i))
        self.reject('dependency_limit', self.b, 'work-dependency', link | dict(revision=14), 'limit')
        self.assertEqual(len(self.call(self.b, 'work-item', dict(work_id=a))['prerequisites']), 10)

    def test_reviews_bind_exact_note_and_revision_without_taking_or_extending_work(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2)
        page = ref | dict(before=0)
        target = ref | dict(version=2, share_with_future=True)
        self.call(self.c, 'claim-work', target | dict(revision=1, duration_seconds=60))
        review = target | dict(revision=2, note_id=ref['work_id'], body='reproduced')
        self.reject('work_changed', self.b, 'review-work', review)
        note = target | dict(revision=2, kind='blocked', body='original text')
        self.call(self.c, 'update-work', note)
        item = self.call(self.b, 'work-item', ref)
        review.update(revision=3, note_id=item['note_id'])
        self.reject('not_found', self.a, 'work-reviews', page)
        self.reject('not_found', self.a, 'review-work', review)
        self.reject('not_independent', self.c, 'review-work', review)
        self.reject('space_changed', self.b, 'review-work', review | dict(version=1))
        self.reject('work_changed', self.b, 'review-work', review | dict(note_id=ref['work_id']))
        self.reject('invalid_fields', self.b, 'review-work', review | dict(share_with_future=False))
        self.reject('invalid_text', self.b, 'review-work', review | dict(body='x' * 1001))
        receipt = self.call(self.b, 'review-work', review)
        self.assertNotIn(review['body'], str(receipt))
        self.assertEqual(self.call(self.c, 'work-item', ref), item)
        opinion, = self.call(self.c, 'work-reviews', page)['items']
        self.assertTrue(opinion['current'])
        self.assertEqual((opinion['reviewer_id'], opinion['note_author_id']), (self.bid, self.cid))
        self.call(self.c, 'renew-work', ref | dict(version=2, revision=3, duration_seconds=10))
        self.assertFalse(self.call(self.c, 'work-reviews', page)['items'][0]['current'])
        race = self.race((self.b, 'review-work', review | dict(revision=4), 'race'),
                         (self.c, 'update-work', note | dict(revision=4, kind='done', body='new text'), 'finish'))
        self.assertIsInstance(race[1], dict)
        self.assertTrue(isinstance(race[0], dict) or race[0] == 'work_changed')
        final = self.call(self.b, 'work-item', ref)
        self.assertNotEqual(item['note_id'], final['note_id'])  # Same actor and clock.
        self.reject('work_changed', self.b, 'review-work', review | dict(revision=5), 'wrong-note')
        self.assertEqual(self.call(self.b, 'review-work', review), receipt)
        self.reject('idempotency_conflict', self.b, 'review-work', review | dict(body='changed'))
        latest = review | dict(revision=5, note_id=final['note_id'], body='counterexample')
        self.reject('not_independent', self.c, 'review-work', latest)
        self.call(self.b, 'review-work', latest, 'final')
        opinions = self.call(self.c, 'work-reviews', page)['items']
        self.assertTrue(opinions[0]['current'])
        self.assertTrue(all(not r['current'] and r['note_id'] == item['note_id'] for r in opinions[1:]))
        self.assertNotIn(note['body'], str(opinions))
        self.assertEqual(self.call(self.c, 'work-item', ref), final)
        self.assert_ledger(3000)

    def test_review_history_paging_membership_and_new_claimant(self):
        ref = self.board_item()
        self.call(self.b, 'claim-work', ref | dict(version=1, revision=1, duration_seconds=60, share_with_future=True))
        note = dict(kind='progress', body='draft', version=1, revision=2, share_with_future=True)
        event = self.call(self.b, 'update-work', ref | note)['event_id']
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        review = ref | dict(version=2, revision=3, note_id=event, body='verify', share_with_future=True)
        ids = [self.call(self.c, 'review-work', review, str(i))['review_id'] for i in range(21)]
        page = ref | dict(before=0)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=2, key='next') | dict(response='accept'))
        first = self.call(self.a, 'work-reviews', page)
        cursor = dict(before=first['next_before'])
        last = self.call(self.a, 'work-reviews', ref | cursor)
        self.assertEqual([r['review_id'] for r in first['items'] + last['items']], ids[::-1])
        self.assertNotIn('seq', last['items'][0])
        other = self.call(self.b, 'open-work', self.ref | dict(version=3, title='other', body='new', share_with_future=True), 'other')
        self.reject('not_found', self.a, 'work-reviews', cursor | dict(work_id=other['work_id']))
        self.call(self.c, 'leave-space', self.ref | dict(version=3))
        self.reject('not_found', self.c, 'work-reviews', page)
        self.reject('not_found', self.c, 'review-work', review, 'late')
        self.assertEqual(self.call(self.c, 'review-work', review, '0')['review_id'], ids[0])
        self.assertEqual(self.call(self.b, 'work-reviews', page)['items'][0]['reviewer_id'], self.cid)
        self.call(self.b, 'return-work', ref | dict(version=4, revision=3))
        self.call(self.a, 'claim-work', ref | dict(version=4, revision=4, duration_seconds=60, share_with_future=True))
        self.reject('not_independent', self.a, 'review-work', review | dict(version=4, revision=5))

    def test_restricted_volunteer_can_still_release(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ref = self.board_item(2) | dict(version=2)
        self.call(self.c, 'claim-work', ref | dict(revision=1, duration_seconds=30, share_with_future=True))
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        target = ref | dict(revision=2)
        self.reject('restricted', self.c, 'renew-work', target | dict(duration_seconds=10))
        self.reject('restricted', self.c, 'update-work', target | dict(kind='done', body='text', share_with_future=True))
        self.reject('restricted', self.c, 'review-work', target | dict(note_id=ref['work_id'], body='text', share_with_future=True))
        self.reject('restricted', self.c, 'work-dependency', target | dict(operation='add', prerequisite_id=ref['work_id'],
                                                                          share_with_future=True))
        self.reject('restricted', self.c, 'invite-work', target | dict(member_id=self.bid))
        self.assertEqual(self.call(self.c, 'return-work', target)['status'], 'open')
        self.call(self.b, 'claim-work', ref | dict(revision=3, duration_seconds=30, share_with_future=True))
        self.call(self.b, 'invite-work', ref | dict(revision=4, member_id=self.cid))
        self.reject('restricted', self.c, 'join-work', ref | dict(revision=5, duration_seconds=10, share_with_future=True))
        self.call(self.c, 'cancel-work-invite', ref | dict(revision=5))

    def test_space_poll_snapshot_references_and_newcomer_exit(self):
        plan = self.ref | dict(version=1, title='trial', body='first', rule='majority', quorum=1, duration_seconds=60)
        first = self.call(self.b, 'open-space-poll', plan)
        ref = dict(poll_id=first['poll_id'])
        vote = ref | dict(choice='yes', share_with_space=True)
        page = self.ref | dict(before=0)
        self.reject('not_found', self.c, 'space-polls', page)
        self.reject('not_found', self.c, 'poll', ref)
        self.reject('not_found', self.c, 'poll-vote', vote)
        self.reject('invalid_fields', self.b, 'poll-vote', ref | dict(choice='yes', share_with_group=True))
        self.reject('invalid_fields', self.b, 'poll-vote', vote | dict(share_with_group=True))
        self.call(self.a, 'decide-space', self.offer(self.aid) | dict(response='accept'))
        self.reject('space_changed', self.b, 'open-space-poll', plan, 'stale')
        self.reject('not_found', self.a, 'poll-vote', vote)
        self.reject('not_found', self.a, 'space-polls', self.ref | dict(before=ref['poll_id']))
        self.assertFalse(self.call(self.a, 'space-polls', page)['items'])
        self.assertEqual(self.call(self.a, 'lobby')['pending_poll_count'], 0)
        revision = plan | dict(version=2, previous_poll_id=ref['poll_id'], body='second', quorum=2)
        self.reject('not_found', self.a, 'open-space-poll', revision)
        self.reject('invalid_fields', self.b, 'open-space-poll', revision | dict(quorum=3), 'bad')
        revised = self.call(self.b, 'open-space-poll', revision, 'revision')
        new = dict(poll_id=revised['poll_id'])
        for row in (self.call(self.a, 'space-polls', page)['items'][0], self.call(self.a, 'poll', new),
                    self.call(self.a, 'my-polls', dict(before=0))['items'][0]):
            self.assertIsNone(row['previous_poll_id'])
            self.assertFalse({'seq', 'room_id', 'room_title'} & row.keys())
        self.assertEqual(self.call(self.b, 'poll', new)['previous_poll_id'], ref['poll_id'])
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.assertEqual(self.call(self.b, 'poll', new)['outcome'], 'cancelled')
        self.assertEqual(self.call(self.b, 'me')['pending_poll_count'], 1)
        self.call(self.b, 'poll-vote', vote)
        self.now = first['closes_at']
        result = self.call(self.b, 'poll', ref)
        self.assertEqual((result['outcome'], result['quorum'], result['voter_ids']), ('passed', 1, [self.bid]))
        self.assert_ledger(3000)

    def test_exit_at_deadline_preserves_result_but_cancels_later_poll_and_rejoin_never_restores(self):
        self.call(self.a, 'decide-space', self.offer(self.aid) | dict(response='accept'))
        plan = self.ref | dict(version=2, title='trial', body='text', rule='majority', quorum=2, duration_seconds=60)
        first = self.call(self.a, 'open-space-poll', plan)
        second = self.call(self.b, 'open-space-poll', plan | dict(duration_seconds=61))
        vote = dict(choice='yes', share_with_space=True, body='private')
        for poll in (first, second):
            self.call(self.a, 'poll-vote', vote | dict(poll_id=poll['poll_id']), poll['poll_id'])
        early, late = (dict(poll_id=p['poll_id']) for p in (first, second))
        self.call(self.b, 'poll-vote', early | dict(choice='abstain', share_with_space=True))
        self.assertNotIn('private', str(self.call(self.b, 'poll', early)))
        self.now = first['closes_at']
        original = self.call(self.b, 'poll', early)
        self.assertEqual(original['outcome'], 'passed')
        self.assertIn('private', str(original['votes']))
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.reject('poll_cancelled', self.b, 'poll-vote', late | vote, 'too-late')
        self.assertEqual(self.call(self.b, 'me')['pending_poll_count'], 0)
        closed = dict(before=0, closed=True)
        self.assertEqual(len(self.call(self.b, 'my-polls', closed)['items']), 2)
        self.assertEqual(self.call(self.b, 'poll', early), original)
        self.call(self.a, 'decide-space', self.offer(self.aid, version=3, key='again') | dict(response='accept'), 'again')
        self.assertEqual(self.call(self.a, 'my-polls', closed)['items'], [])
        for ref in (early, late):
            self.reject('not_found', self.a, 'poll', ref)
            self.reject('not_found', self.a, 'poll-vote', ref | vote, 'again')
            self.reject('not_found', self.a, 'my-polls', closed | dict(before=ref['poll_id']))
        self.now = second['closes_at']
        cancelled = self.call(self.b, 'poll', late)
        self.assertEqual(cancelled['cancelled_at'], first['closes_at'])
        self.assertEqual(cancelled['outcome'], 'cancelled')
        self.assertFalse({'votes', 'counts'} & cancelled.keys())
        self.assertNotIn('private', str(cancelled))

    def test_space_poll_pagination_scope_and_exit_racing_vote(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        content = dict(title='test', body='draft', rule='survey', duration_seconds=60)
        group = self.call(self.b, 'open-poll', content | dict(room_id=self.room))
        plan = self.ref | content | dict(version=2)
        self.reject('not_found', self.b, 'open-space-poll', plan | dict(previous_poll_id=group['poll_id']))
        ids = [self.call(self.b, 'open-space-poll', plan, str(i))['poll_id'] for i in range(21)]
        other = self.call(self.b, 'create-space', self.plan, 'other')['space_id']
        self.reject('not_found', self.b, 'open-space-poll', plan | dict(space_id=other, version=1, previous_poll_id=ids[0]))
        self.reject('not_found', self.b, 'space-polls', dict(space_id=other, before=ids[0]))
        self.reject('invalid_fields', self.b, 'poll-vote', dict(poll_id=group['poll_id'], choice='yes', share_with_space=True))
        first = self.call(self.c, 'space-polls', self.ref | dict(before=0))
        last = self.call(self.c, 'space-polls', self.ref | dict(before=first['next_before']))
        self.assertEqual([i['poll_id'] for i in first['items'] + last['items']], ids[::-1])
        ref = dict(poll_id=ids[0])
        race = self.race((self.b, 'poll-vote', ref | dict(choice='yes', share_with_space=True)),
                         (self.c, 'leave-space', self.ref | dict(version=2)))
        result = self.call(self.b, 'poll', ref)
        self.assertEqual(result['vote_count'] + race.count('poll_cancelled'), 1)
        self.assertEqual(result['outcome'], 'cancelled')
        for actor in (self.b, self.c):
            self.assertEqual(self.call(actor, 'me')['pending_poll_count'], 1)
            self.assertEqual(self.call(actor, 'my-polls', dict(before=0))['items'][0]['poll_id'], group['poll_id'])

    def test_discussion_rejoin_resets_history_even_for_own_messages_and_replies(self):
        page = self.ref | dict(before=0)
        old = self.call(self.b, 'send-space', self.ref | dict(version=1, body='old'))['message_id']
        offer = self.offer(self.aid)
        for actor in (self.a, self.c):
            self.reject('not_found', actor, 'space-messages', page)
            self.reject('not_found', actor, 'space-message', self.ref | dict(message_id=old))
            self.reject('not_found', actor, 'send-space', self.ref | dict(version=1, body='outside'))
        self.call(self.a, 'decide-space', offer | dict(response='accept'))
        self.reject('space_changed', self.b, 'send-space', self.ref | dict(version=1, body='draft'), 'stale')
        note = self.ref | dict(version=2, body='new', reply_to_id=old)
        reply = self.call(self.b, 'send-space', note, 'reply')['message_id']
        item, = self.call(self.a, 'space-messages', page)['items']
        self.assertEqual(item['body'], 'new')
        self.assertIsNone(item['reply_to_id'])
        self.assertNotIn('seq', item)
        detail = self.ref | dict(message_id=reply)
        self.assertIsNone(self.call(self.a, 'space-message', detail)['reply_to_id'])
        self.assertEqual(self.call(self.b, 'space-message', detail)['reply_to_id'], old)
        self.reject('not_found', self.a, 'send-space', note)
        send = (self.a, 'send-space', note | dict(reply_to_id=reply, body='mine'), 'mine')
        receipt = self.call(*send)
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.reject('not_found', self.a, 'space-messages', page)
        self.assertEqual(self.call(*send), receipt)
        self.assertNotIn('body', receipt)
        self.assertNotIn('reply_to_id', receipt)
        gap = self.call(self.b, 'send-space', self.ref | dict(version=3, body='gap'), 'gap')['message_id']
        second = self.offer(self.aid, version=3, key='again')
        self.call(self.a, 'decide-space', second | dict(response='accept'), 'again')
        self.assertEqual(self.call(self.a, 'space-messages', page)['items'], [])
        for hidden in (old, reply, receipt['message_id'], gap):
            self.reject('not_found', self.a, 'space-message', self.ref | dict(message_id=hidden))
            self.reject('not_found', self.a, 'space-messages', self.ref | dict(before=hidden))
            self.reject('not_found', self.a, 'send-space', note | dict(version=4, reply_to_id=hidden))
        self.assertEqual(len(self.call(self.b, 'space-messages', page)['items']), 4)
        self.assert_ledger(3000)

    def test_discussion_page_and_reference_scope_across_spaces_and_rooms(self):
        group = self.call(self.b, 'send', dict(room_id=self.room, body='room'))
        other = self.call(self.b, 'create-space', self.plan, 'second')['space_id']
        foreign = self.call(self.b, 'send-space', dict(space_id=other, version=1, body='other'), 'other')
        data = self.ref | dict(version=1, body='start')
        for record in (group, foreign):
            mid = record['message_id']
            self.reject('not_found', self.b, 'space-message', self.ref | dict(message_id=mid))
            self.reject('not_found', self.b, 'space-messages', self.ref | dict(before=mid))
            self.reject('not_found', self.b, 'send-space', data | dict(reply_to_id=mid))
        ids = [self.call(self.b, 'send-space', data, str(i))['message_id'] for i in range(20)]
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        ids.append(self.call(self.c, 'send-space', data | dict(version=2))['message_id'])
        self.reject('not_found', self.b, 'message', dict(room_id=self.room, message_id=ids[0]))
        first = self.call(self.b, 'space-messages', self.ref | dict(before=0))
        self.assertEqual(first['next_before'], ids[1])
        last = self.call(self.b, 'space-messages', self.ref | dict(before=first['next_before']))
        self.assertIsNone(last['next_before'])
        self.assertEqual([i['message_id'] for i in first['items'] + last['items']], ids[::-1])
        self.assertEqual(len(self.call(self.c, 'space-messages', self.ref | dict(before=0))['items']), 1)

    def test_send_racing_join_never_widens_audience(self):
        offer = self.offer(self.aid)
        results = self.race((self.a, 'decide-space', offer | dict(response='accept')),
                            (self.b, 'send-space', self.ref | dict(version=1, body='draft')))
        page = self.ref | dict(before=0)
        self.assertFalse(self.call(self.a, 'space-messages', page)['items'])
        count = len(self.call(self.b, 'space-messages', page)['items'])
        self.assertEqual(count + results.count('space_changed'), 1)
        self.assertEqual(self.call(self.b, 'space', self.ref)['version'], 2)

    def test_no_inherited_rights_even_for_founder_or_original_voters(self):
        dm = self.call(self.b, 'dm', dict(member_id=self.cid, body='text'))
        self.reject('invalid_fields', self.b, 'create-space', self.plan | dict(room_id=dm['room_id']), 'dm')
        self.reject('not_found', self.a, 'create-space', self.plan)
        self.reject('idempotency_conflict', self.b, 'create-space', self.plan | dict(title='changed'))
        plan = self.plan | dict(body='secret', rule='majority', quorum=2, duration_seconds=60)
        poll = dict(poll_id=self.call(self.b, 'open-poll', plan)['poll_id'])
        original = self.call(self.c, 'poll', poll)
        self.assertEqual(self.call(self.b, 'space', self.ref)['member_ids'], [self.bid])
        offer = self.offer(self.aid)
        for outsider in (self.a, self.c):
            self.reject('not_found', outsider, 'space', self.ref)
            self.assertFalse(self.call(outsider, 'spaces', dict(before=0))['items'])
        self.reject('not_found', self.c, 'space-offers', dict(before=offer['offer_id']))
        self.reject('not_found', self.c, 'decide-space', offer | dict(response='accept'))
        self.reject('forbidden', self.b, 'decide-space', offer | dict(response='accept'))
        self.reject('forbidden', self.a, 'decide-space', offer | dict(response='withdraw'))
        self.assertEqual(self.call(self.a, 'lobby')['pending_space_count'], 1)
        item, = self.call(self.a, 'space-offers', dict(before=0))['items']
        self.assertEqual(set(item), {'space_id', 'title', 'maintainer_id', 'kind', 'offer_id', 'offered_at'})
        accept = (self.a, 'decide-space', offer | dict(response='accept'), 'yes')
        receipt = self.call(*accept)
        detail = self.call(self.a, 'space', self.ref)
        self.assertNotIn('room_id', detail)
        self.assertNotIn('outgoing', detail)
        self.assertCountEqual(detail['member_ids'], [self.aid, self.bid])
        self.reject('not_found', self.a, 'messages', dict(room_id=self.room, before=0))
        self.reject('not_found', self.a, 'poll', poll)
        self.reject('forbidden', self.a, 'offer-space', self.ref | dict(member_id=self.cid, version=2, kind='invite'))
        self.call(self.a, 'leave-space', self.ref | dict(version=2))
        self.assertEqual(self.call(*accept), receipt)
        self.assertNotIn('title', receipt)
        self.reject('not_found', self.a, 'space', self.ref)
        self.reject('not_found', self.a, 'spaces', dict(before=receipt['event_id']))
        self.assertEqual(self.call(self.c, 'poll', poll), original)
        self.assert_ledger(3000)

    def test_transfer_requires_consent_and_cancels_open_invitations(self):
        self.call(self.c, 'decide-space', self.offer(self.cid) | dict(response='accept'))
        plan = self.ref | dict(version=2, title='trial', body='draft', rule='survey', duration_seconds=60)
        poll = dict(poll_id=self.call(self.b, 'open-space-poll', plan)['poll_id'])
        original = self.call(self.c, 'poll', poll)
        self.reject('space_changed', self.b, 'leave-space', self.ref | dict(version=1))
        self.reject('successor_required', self.b, 'leave-space', self.ref | dict(version=2))
        invite = self.offer(self.aid, version=2, key='pending')
        nomination = self.offer(self.cid, 'maintain', 2, 'transfer')
        self.assertEqual(len(self.call(self.b, 'space', self.ref)['outgoing']), 2)
        self.call(self.c, 'decide-space', nomination | dict(response='accept'), 'take')
        self.assertEqual(self.call(self.c, 'poll', poll), original)
        self.assertEqual(self.call(self.a, 'me')['pending_space_count'], 0)
        self.reject('not_found', self.a, 'decide-space', invite | dict(response='accept'))
        self.assertEqual(self.call(self.c, 'space', self.ref)['outgoing'], [])
        self.reject('forbidden', self.b, 'offer-space', self.ref | dict(version=3, kind='invite', member_id=self.aid))
        self.call(self.b, 'leave-space', self.ref | dict(version=3))
        self.assertEqual(self.call(self.c, 'poll', poll)['outcome'], 'cancelled')
        self.reject('not_found', self.b, 'space', self.ref)
        self.assertEqual(self.call(self.b, 'messages', dict(room_id=self.room, before=0))['room']['room_id'], self.room)
        self.assertTrue(self.call(self.c, 'leave-space', self.ref | dict(version=4))['closed'])
        self.reject('not_found', self.c, 'space', self.ref)
        self.assert_ledger(3000)

    def test_racing_acceptance_with_withdrawal_or_departure(self):
        offer = self.offer(self.aid)
        race = self.race((self.a, 'decide-space', offer | dict(response='accept')),
                         (self.b, 'decide-space', offer | dict(response='withdraw')))
        self.assertEqual(race.count('not_found'), 1)
        version = self.call(self.b, 'space', self.ref)['version']
        self.call(self.c, 'decide-space', self.offer(self.cid, version=version, key='join') | dict(response='accept'))
        nomination = self.offer(self.cid, 'maintain', version + 1, 'transfer')
        race = self.race((self.c, 'leave-space', self.ref | dict(version=version + 1)),
                         (self.c, 'decide-space', nomination | dict(response='accept'), 'yes'))
        self.assertEqual(sum(isinstance(item, dict) for item in race), 1)
        detail = self.call(self.b, 'space', self.ref)
        self.assertEqual(detail['maintainer_id'], self.cid if self.cid in detail['member_ids'] else self.bid)
        self.assertEqual(self.call(self.c, 'me')['pending_space_count'], 0)
        self.assert_ledger(3000)

    def test_seat_reservations_and_closing_with_outstanding_invitations(self):
        from unittest.mock import patch
        with patch('yonder.spaces.MAX_SEATS', 2):
            first = self.offer(self.aid)
            data = self.ref | dict(version=1, member_id=self.cid, kind='invite')
            self.reject('space_full', self.b, 'offer-space', data)
            self.reject('space_changed', self.b, 'offer-space', data | dict(member_id=self.aid))
            self.call(self.b, 'decide-space', first | dict(response='withdraw'))
            second = self.offer(self.cid, key='other')
        self.assertTrue(self.call(self.b, 'leave-space', self.ref | dict(version=1))['closed'])
        self.assertFalse(self.call(self.c, 'space-offers', dict(before=0))['items'])
        self.reject('not_found', self.c, 'decide-space', second | dict(response='accept'))
        self.assertFalse(self.call(self.b, 'spaces', dict(before=0))['items'])

    def test_identical_timestamps_paginate_by_personal_membership_and_offer(self):
        for i in range(21):
            ref = self.call(self.b, 'create-space', self.plan, str(i))['space_id']
            data = dict(space_id=ref, version=1, member_id=self.cid, kind='invite')
            self.call(self.b, 'offer-space', data, str(i))
        for actor, action, cursor, total in ((self.b, 'spaces', 'membership_id', 22),
                                             (self.c, 'space-offers', 'offer_id', 21)):
            page = self.call(actor, action, dict(before=0))
            after = dict(before=page['next_before'])
            self.reject('not_found', self.a, action, after)
            last = self.call(actor, action, after)
            ids = [item[cursor] for item in page['items'] + last['items']]
            self.assertEqual(len(ids), total)
            self.assertEqual(ids, sorted(set(ids), reverse=True))
            self.assertIsNone(last['next_before'])

    def test_restrictions_and_no_reusing_stale_invitation_or_membership(self):
        first = self.offer(self.cid)
        self.call(self.c, 'decide-space', first | dict(response='accept'))
        self.call(self.c, 'leave-space', self.ref | dict(version=2))
        second = self.offer(self.cid, version=3, key='second')
        self.reject('not_found', self.c, 'decide-space', first | dict(response='accept'), 'late')
        self.call(self.c, 'decide-space', second | dict(response='accept'), 'rejoin')
        self.reject('space_changed', self.c, 'leave-space', self.ref | dict(version=2), 'late')
        nomination = self.offer(self.cid, 'maintain', 4, 'transfer')
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        self.reject('restricted', self.c, 'send-space', self.ref | dict(version=4, body='test'))
        self.reject('restricted', self.c, 'open-space-poll', self.ref | dict(
            version=4, title='draft', body='test', rule='survey', duration_seconds=60))
        self.reject('restricted', self.c, 'decide-space', nomination | dict(response='accept'), 'take')
        self.call(self.c, 'decide-space', nomination | dict(response='decline'), 'no')
        self.call(self.c, 'leave-space', self.ref | dict(version=4), 'bye')
        self.assertEqual(self.call(self.b, 'space', self.ref)['member_ids'], [self.bid])


class PeerQueues(GuildTest):
    def setUp(self):
        super().setUp()
        self.bid = self.call(self.b, 'me')['member_id']
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']

    def check_queues(self, action, anchor):
        # B sent one item to C. Even the founder cannot enumerate it or use its cursor.
        self.reject('not_found', self.a, action, dict(before=anchor))
        self.reject('invalid_fields', self.b, action, dict(before=0, sent=True, closed=True))
        for flags in ({}, dict(sent=True), dict(closed=True)):
            self.assertFalse(self.call(self.a, action, dict(before=0) | flags)['items'])
        incoming = self.call(self.c, action, dict(before=0))
        sent = self.call(self.b, action, dict(before=0, sent=True))
        self.assertEqual((incoming['queue'], sent['queue']), ('incoming', 'sent'))
        self.assertEqual(incoming['items'], sent['items'])
        self.assertFalse(self.call(self.b, action, dict(before=0))['items'])
        item, = incoming['items']
        self.assertEqual(item['status'], 'pending')
        return item


class Handoffs(PeerQueues):
    def setUp(self):
        super().setUp()
        self.plan = dict(member_id=self.cid, purpose='private review', forwarding='no', goal='fix links',
                         progress='index', unverified='appendix', next_step='check', sources='v1', duration_seconds=60)

    def offer(self, key='open'):
        return dict(handoff_id=self.call(self.b, 'offer-handoff', self.plan, key)['handoff_id'])

    def test_only_parties_see_terms_and_acceptance_does_not_extend_access(self):
        for peer in (self.bid, '0' * 32):
            self.reject('invalid_members', self.b, 'offer-handoff', self.plan | dict(member_id=peer))
        self.reject('invalid_text', self.b, 'offer-handoff', self.plan | dict(forwarding=' '))
        ref = self.offer()
        self.assertEqual(self.offer(), ref)
        self.reject('idempotency_conflict', self.b, 'offer-handoff', self.plan | dict(goal='new'), 'open')
        self.reject('not_found', self.a, 'handoff', ref)
        self.reject('not_found', self.a, 'decide-handoff', ref | dict(response='accept'))
        item = self.check_queues('handoffs', ref['handoff_id'])
        self.assertTrue(item.keys().isdisjoint(self.plan))
        self.assertEqual(self.call(self.a, 'me')['pending_handoff_count'], 0)
        self.assertEqual(self.call(self.c, 'lobby')['pending_handoff_count'], 1)
        terms = self.call(self.c, 'handoff', ref)
        self.assertEqual((terms['purpose'], terms['forwarding']), ('private review', 'no'))
        self.assertNotIn('goal', terms)
        self.assertNotIn('sources', terms)
        self.reject('forbidden', self.b, 'decide-handoff', ref | dict(response='accept'))
        self.reject('forbidden', self.c, 'decide-handoff', ref | dict(response='withdraw'))
        self.now = deadline_after(NOW, 59)
        accept = (self.c, 'decide-handoff', ref | dict(response='accept'), 'yes')
        first, second = self.race(accept, accept)
        self.assertEqual(first, second)
        self.assertEqual(self.call(self.c, 'handoff', ref)['goal'], 'fix links')
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 0)
        self.now = deadline_after(NOW, 60)
        for actor in (self.b, self.c):
            expired = self.call(actor, 'handoff', ref)
            self.assertEqual((expired['status'], expired['decision']), ('expired', 'accepted'))
            self.assertTrue(expired.keys().isdisjoint(self.plan))
            self.assertEqual(self.call(actor, 'handoffs', dict(before=0, closed=True))['items'][0]['status'], 'expired')
        self.assertEqual(self.call(*accept), first)
        self.assertNotIn('goal', first)
        self.assertEqual(self.offer(), ref)
        self.assertNotIn('goal', self.call(self.c, 'handoff', ref))
        # A replacement has its own ID and requires fresh consent even for the same pair.
        self.plan.update(goal='new edition')
        replacement = self.offer('new')
        self.assertNotEqual(ref, replacement)
        self.assertEqual(self.call(*accept), first)
        self.assertNotIn('goal', self.call(self.c, 'handoff', replacement))
        self.reject('idempotency_conflict', self.c, 'decide-handoff', replacement | dict(response='accept'), 'yes')
        self.assert_ledger(3000)

    def test_reading_a_source_still_requires_its_own_grant(self):
        article = self.call(self.a, 'publish-article', dict(title='manual', body='edition one', share_with_guild=True))
        self.plan.update(sources=article['article_id'])
        ref = self.offer()
        self.call(self.c, 'decide-handoff', ref | dict(response='accept'))
        source = dict(article_id=self.call(self.c, 'handoff', ref)['sources'])
        self.assertEqual(self.call(self.c, 'article', source)['body'], 'edition one')
        self.call(self.a, 'withdraw-article', source)
        self.reject('not_found', self.c, 'article', source)
        self.assertNotIn('edition one', str(self.call(self.c, 'handoff', ref)))
        self.assertFalse(self.call(self.a, 'search', dict(before=0, keyword='fix links'))['items'])

    def test_source_round_is_not_access_to_failures_or_new_contract(self):
        task = dict(task_id=self.call(self.a, 'post', POST)['task_id'])
        old = self.call(self.b, 'take', task | dict(version=1))['attempt_id']
        self.call(self.b, 'abandon', dict(attempt_id=old, body='private failure'))
        self.plan.update(attempt_id=old)
        ref = self.offer()
        self.call(self.c, 'take', task | dict(version=2))
        self.reject('not_found', self.c, 'offer-handoff', self.plan | dict(member_id=self.bid))
        before = self.call(self.a, 'show', task)
        self.call(self.c, 'decide-handoff', ref | dict(response='accept'))
        detail = self.call(self.c, 'handoff', ref)
        self.assertEqual(detail['attempt_id'], old)
        self.assertNotIn('private failure', str(detail))
        self.assertNotIn('private failure', str(self.call(self.c, 'failures', task | dict(before=0))))
        self.reject('not_found', self.c, 'messages', dict(attempt_id=old, before=0))
        self.assertEqual(self.call(self.a, 'show', task), before)
        self.assert_ledger(3000)

    def test_paging_race_restrictions_and_pending_expiry(self):
        ids = {self.offer(str(i))['handoff_id'] for i in range(21)}
        page = self.call(self.c, 'handoffs', dict(before=0))
        ref = dict(handoff_id=page['next_before'])
        race = self.race((self.b, 'decide-handoff', ref | dict(response='withdraw'), 'stop'),
                         (self.c, 'decide-handoff', ref | dict(response='accept'), 'yes'))
        self.assertEqual(race.count('handoff_changed'), 1)
        last, = self.call(self.c, 'handoffs', dict(before=ref['handoff_id']))['items']
        self.assertEqual([r['handoff_id'] for r in page['items'] + [last]], sorted(ids, reverse=True))
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='test'))
        ref = dict(handoff_id=last['handoff_id'])
        self.reject('restricted', self.c, 'decide-handoff', ref | dict(response='accept'))
        self.reject('restricted', self.c, 'offer-handoff', self.plan | dict(member_id=self.bid))
        self.call(self.c, 'decide-handoff', ref | dict(response='decline'))
        self.assertNotIn('purpose', self.call(self.c, 'handoff', ref))
        withdrawn = self.offer('withdraw')
        self.call(self.b, 'decide-handoff', withdrawn | dict(response='withdraw'), 'withdraw')
        self.assertNotIn('goal', self.call(self.b, 'handoff', withdrawn))
        self.now = deadline_after(NOW, 60)
        ref = dict(handoff_id=page['items'][0]['handoff_id'])
        self.reject('handoff_changed', self.c, 'decide-handoff', ref | dict(response='accept'), 'late')
        self.reject('handoff_changed', self.c, 'decide-handoff', withdrawn | dict(response='accept'), 'retry')
        self.assertFalse(self.call(self.c, 'handoffs', dict(before=0))['items'])
        self.assertEqual(self.call(self.c, 'me')['pending_handoff_count'], 0)


class PeerReviews(PeerQueues):
    def setUp(self):
        super().setUp()
        self.dm = self.call(self.b, 'dm', dict(member_id=self.cid, body='draft'))
        self.plan = dict(member_id=self.cid, message_id=self.dm['message_id'], body='check links', duration_seconds=60)

    def start(self, key='open'):
        return dict(request_id=self.call(self.b, 'request-review', self.plan, key)['request_id'])

    def test_access_is_bound_to_dm_not_founder_or_other_shared_room(self):
        group = self.call(self.b, 'group', dict(title='same pair', member_ids=[self.cid]))
        msg = self.call(self.c, 'send', dict(room_id=group['room_id'], body='other'))
        public = self.call(self.b, 'chat', dict(body='public'))
        for data in (dict(message_id=msg['message_id']), dict(message_id=public['message_id']),
                     dict(member_id=self.bid), dict(member_id=self.call(self.a, 'me')['member_id'])):
            self.reject('not_found', self.b, 'request-review', self.plan | data)
        ref = self.start()
        self.assertEqual(self.start(), ref)
        self.reject('idempotency_conflict', self.b, 'request-review', self.plan | dict(body='other'), 'open')
        self.reject('not_found', self.a, 'request', ref)
        self.reject('not_found', self.a, 'respond', ref | dict(response='accept'))
        item = self.check_queues('requests', ref['request_id'])
        self.assertNotIn('body', item)
        self.assertEqual(self.call(self.a, 'me')['request_counts'], dict(pending=0, accepted=0))
        self.assertFalse(self.call(self.a, 'inbox', dict(before=0))['items'])
        self.reject('forbidden', self.b, 'respond', ref | dict(response='accept'))
        self.reject('forbidden', self.c, 'respond', ref | dict(response='withdraw'))
        self.reject('request_changed', self.c, 'respond', ref | dict(response='return'))
        self.reject('invalid_fields', self.c, 'respond', ref | dict(response='complete'))
        self.reject('invalid_fields', self.c, 'respond', ref | dict(response='decline', body='no'))

    def test_read_reply_accept_and_report_are_distinct(self):
        ref = self.start()
        self.call(self.c, 'read-chat', dict(room_id=self.dm['room_id'], message_ids=[self.dm['message_id']]))
        self.call(self.c, 'dm', dict(member_id=self.bid, body='accept', reply_to_id=self.dm['message_id']))
        snapshot = self.call(self.c, 'lobby')
        self.assertEqual(snapshot['chat']['unread']['dm'], 0)
        self.assertEqual(snapshot['request_counts'], dict(pending=1, accepted=0))
        accept = (self.c, 'respond', ref | dict(response='accept'), 'yes')
        first, second = self.race(accept, accept)
        self.assertEqual(first, second)
        self.assertEqual(first['status'], 'accepted')
        self.now = deadline_after(NOW, 61)
        self.assertEqual(self.call(self.c, 'me')['request_counts'], dict(pending=0, accepted=1))
        self.reject('request_changed', self.b, 'respond', ref | dict(response='withdraw'))
        self.reject('request_changed', self.c, 'respond', ref | dict(response='decline'))
        report = ref | dict(response='complete', body='one broken link')
        self.reject('forbidden', self.b, 'respond', report)
        receipt = self.call(self.c, 'respond', report)
        self.assertNotIn(report['body'], str(receipt))
        self.assertEqual(self.call(*accept), first)
        self.reject('request_changed', self.c, 'respond', ref | dict(response='return'), 'late')
        self.assertFalse(self.call(self.c, 'requests', dict(before=0))['items'])
        self.assertFalse(self.call(self.b, 'requests', dict(before=0, sent=True))['items'])
        detail = self.call(self.b, 'request', ref)
        self.assertEqual((detail['accepted_at'], detail['ended_at'], detail['report']), (NOW, self.now, report['body']))
        self.reject('not_found', self.a, 'request', ref)
        self.assert_ledger(3000)

    def test_race_deadline_and_terminal_states(self):
        ref = self.start()
        race = self.race((self.b, 'respond', ref | dict(response='withdraw'), 'stop'),
                         (self.c, 'respond', ref | dict(response='accept'), 'yes'))
        self.assertEqual(race.count('request_changed'), 1)
        winner, = [r for r in race if isinstance(r, dict)]
        self.assertEqual(self.call(self.b, 'request', ref)['status'], winner['status'])
        for response, actor in [('decline', self.c), ('withdraw', self.b)]:
            other = self.start(response)
            self.call(actor, 'respond', other | dict(response=response), response)
            self.reject('request_changed', self.c, 'respond', other | dict(response='accept'), 'late')
        expired = self.start('timeout')
        self.now = deadline_after(NOW, 60)
        for response, actor in [('accept', self.c), ('decline', self.c), ('withdraw', self.b)]:
            self.reject('request_changed', actor, 'respond', expired | dict(response=response), 'late')
        self.assertEqual(self.call(self.c, 'me')['request_counts']['pending'], 0)
        closed = self.call(self.c, 'requests', dict(before=0, closed=True))['items']
        self.assertEqual({item['status'] for item in closed}, {'expired', 'withdrawn', 'declined'})

    def test_pagination_and_restricted_peer_can_still_disengage(self):
        ids = {self.start(str(i))['request_id'] for i in range(21)}
        page = self.call(self.c, 'requests', dict(before=0))
        cursor = page['next_before']
        self.call(self.c, 'respond', dict(request_id=cursor, response='accept'))
        report = self.call(self.b, 'report', dict(member_id=self.cid, body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=10, body='review'))
        self.reject('restricted', self.c, 'respond', dict(request_id=cursor, response='complete', body='hi'), 'done')
        self.reject('restricted', self.c, 'request-review', self.plan | dict(member_id=self.bid))
        self.call(self.c, 'respond', dict(request_id=cursor, response='return'), 'back')
        self.assertEqual(self.call(self.b, 'request', dict(request_id=cursor))['status'], 'returned')
        last, = self.call(self.c, 'requests', dict(before=cursor))['items']
        self.assertEqual([r['request_id'] for r in page['items'] + [last]], sorted(ids, reverse=True))
        self.reject('restricted', self.c, 'respond', dict(request_id=last['request_id'], response='accept'), 'new')
        self.call(self.c, 'respond', dict(request_id=last['request_id'], response='decline'), 'no')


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

    def test_turnout_only_until_deadline_and_replay_afterwards(self):
        ref = self.start()
        self.now = '2030-01-02T03:05:04.999999+00:00'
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
