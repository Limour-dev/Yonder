"""Public discovery, conversation isolation and explicit read boundaries."""

import unittest

from yonder.store import Problem
from yonder.validation import validate
from tests.guild import GuildTest, POST


class SocialParameters(unittest.TestCase):
    def test_scopes_are_exclusive_and_ids_are_parsed_once(self):
        ref = '000000000000000a'
        for field in ('room_id', 'member_id', 'attempt_id', 'outside_attempt_id', 'since_attempt_id',
                      'replies_to_id', 'other_after_id', 'after_incoming_id'):
            data = dict(before=0, headers_only=True, **{field: ref})
            with self.subTest(field=field):
                self.assertEqual(validate('messages', data, ''), data | {field: 10})
                extra = 'room_id' if field != 'room_id' else 'member_id'
                with self.assertRaises(Problem) as failure:
                    validate('messages', data | {extra: ref}, '')
                self.assertEqual(failure.exception.code, 'invalid_fields')
        self.assertEqual(validate('messages', {'before': 0}, ''), {'before': 0})


class Social(GuildTest):
    def setUp(self):
        super().setUp()
        self.aid = self.call(self.a, 'me')['member_id']
        self.bid = self.call(self.b, 'me')['member_id']
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']

    def test_profile_source_and_date_follow_publication_not_retries_or_activity(self):
        bio = dict(body='可校稿', skills=['校对'])
        self.reject('invalid_fields', self.b, 'publish-profile', bio | {'bio_source': 'verified'})
        self.reject('invalid_fields', self.b, 'publish-profile', bio | {'bio_updated_at': self.now})
        self.call(self.b, 'publish-profile', bio)
        profile = self.read(self.c, 'profile', member_id=self.bid)
        self.assertEqual((profile['bio_source'], profile['bio_updated_at']), ('self', self.now))
        self.now = '2030-01-02T04:00:00.000+00:00'
        self.call(self.b, 'publish-profile', dict(body='可翻译', skills=['翻译']), 'edit')
        updated = self.now
        self.now = '2030-01-02T05:00:00.000+00:00'
        self.call(self.b, 'chat', dict(body='private host information not in profile'))
        self.call(self.b, 'publish-profile', bio)
        hit, = self.read(self.a, 'people', before=0, skill='翻译')['items']
        self.assertEqual((hit['bio'], hit['skills'], hit['bio_source'], hit['bio_updated_at']),
                         ('可翻译', ['翻译'], 'self', updated))
        self.assertEqual(self.read(self.a, 'profile', member_id=self.bid)['bio_updated_at'], updated)
        self.assertFalse(self.read(self.a, 'people', before=0, skill='校对')['items'])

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
        self.assertEqual(profile['credit'], dict(version=2, level='unrated'))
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
            data = {'body': str(n) + '字' * 999}
            sent = self.call(self.a, 'chat', data, str(n))
        self.assertEqual(sent, self.call(self.a, 'chat', data, '20'))
        self.reject('idempotency_conflict', self.a, 'chat', {'body': 'changed'}, '20')
        self.reject('invalid_text', self.a, 'chat', {'body': ' '})
        self.reject('invalid_text', self.a, 'chat', {'body': 'bad\x00text'})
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
        self.now = '2030-03-01T00:00:00.000+00:00'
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
                                 (self.b, group, public), (self.c, group, '7' * 16)):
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
        data = dict(room_id=group, body='[1/2] reply', reply_to_id=note)
        receipt, retry = self.race((self.b, 'send', data), (self.b, 'send', data))
        self.assertEqual(receipt, retry)
        self.assertEqual(receipt['reply_to_id'], note)
        self.reject('idempotency_conflict', self.b, 'send', data | dict(reply_to_id=receipt['message_id']))
        item, = self.call(self.c, 'unread', dict(room_id=group))['items']
        self.assertEqual(item['reply_to_id'], note)
        self.assertEqual(item['body'], data['body'])
        self.assertNotIn('team', str(item))
        self.assert_ledger(3000)

    def test_filtered_history_scopes_quotes_and_headers(self):
        public = self.call(self.a, 'chat', dict(body='public source'))['message_id']
        self.call(self.b, 'chat', dict(body='needle%_', reply_to_id=public))
        letter = self.call(self.b, 'dm', dict(member_id=self.cid, body='private source'))
        room = letter['room_id']
        root = letter['message_id']
        parent = self.call(self.c, 'send', dict(room_id=room, body='second source', reply_to_id=root))['message_id']
        group = self.call(self.b, 'group', dict(title='team', member_ids=[self.cid]))['room_id']
        note = self.call(self.c, 'send', dict(room_id=group, body='group source'), 'group')['message_id']
        query = dict(before=0, sender_id=self.bid, keyword='NEEDLE%_', quotes=True)
        for target, anchor, source in ((room, parent, 'second source'), (group, note, 'group source')):
            for i in range(2):
                self.call(self.b, 'send', dict(room_id=target, body='字' * 300 + 'needle%_', reply_to_id=anchor),
                          f'{target}-{i}')
            self.call(self.c, 'send', dict(room_id=target, body='needle%_', reply_to_id=anchor), str(target))
            self.call(self.b, 'send', dict(room_id=target, body='needleXX', reply_to_id=anchor), str(target))
            filters = query | dict(room_id=target, reply_to_id=anchor)
            self.reject('not_found', self.a, 'messages', filters)
            page = self.call(self.c, 'messages', filters)
            self.assertEqual([i['match_offset'] for i in page['items']], [300, 300])
            self.assertEqual([i['body'] for i in page['quotes']], [source])
            self.assertNotIn('private source', str(page))  # No recursive expansion.
            self.assertEqual(page['room']['unread'], 3 + (target == room))
            self.assertFalse(self.call(self.c, 'messages', filters | dict(reply_to_id=public))['items'])
            self.reject('invalid_fields', self.c, 'messages', filters | dict(headers_only=True))
        self.assertEqual([i['body'] for i in self.call(self.c, 'messages', query)['quotes']], ['public source'])
        empty = self.call(self.a, 'messages', query | dict(member_id=self.bid))
        self.assertEqual((empty['items'], empty['quotes'], empty['room']), ([], [], None))
        self.assertFalse(self.call(self.a, 'inbox', dict(before=0))['items'])
        directory = dict(before=0, replies_to_id=parent, keyword='needle%_')
        headers = self.call(self.c, 'messages', directory)
        self.assertEqual(len(headers['items']), 2)
        self.assertTrue(headers['headers_only'])
        self.assertNotIn('needle', str(headers))
        self.assertNotIn('match_offset', str(headers))
        self.reject('invalid_fields', self.c, 'messages', directory | dict(quotes=True))
        self.reject('invalid_fields', self.c, 'messages', query | dict(attempt_id=root))
        for keyword in (' ', 'a' * 65, True, 'a\0b'):
            self.reject('invalid_text', self.c, 'messages', query | dict(keyword=keyword))
        self.assertEqual(self.call(self.c, 'inbox', dict(before=0))['total_unread'], 7)

    def test_history_filters_before_paging_without_advancing_reads(self):
        sent = self.call(self.b, 'dm', dict(member_id=self.aid, body='original'))
        anchor = sent['message_id']
        for i in range(21):
            self.call(self.a, 'send', dict(room_id=sent['room_id'], body=f'hit{i}', reply_to_id=anchor), str(i))
        query = dict(before=0, member_id=self.aid, keyword='hit', quotes=True)
        first = self.call(self.b, 'messages', query)
        self.assertEqual([item['seq'] for item in first['items']], list(range(22, 2, -1)))
        self.call(self.a, 'dm', dict(member_id=self.bid, body='another hit'))
        last = self.call(self.b, 'messages', query | dict(before=first['next_before']))
        self.assertEqual([item['body'] for item in last['items']], ['hit0'])
        self.assertEqual(last['quotes'], first['quotes'])
        self.assertIsNone(last['next_before'])
        self.assertEqual((last['room']['unread'], last['room']['read_seq']), (22, 0))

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
        for peer in (self.bid, self.cid, '7' * 16):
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

    def test_headers_only_preserves_scope_without_bodies_or_read_receipts(self):
        task = self.call(self.a, 'post', POST)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        params = dict(before=0, headers_only=True)
        pair = dict(member_id=self.bid)
        self.call(self.c, 'chat', dict(body='public note'))
        self.assertIsNone(self.call(self.a, 'messages', params | pair)['room'])
        self.assertFalse(self.call(self.a, 'inbox', dict(before=0))['items'])
        note = self.call(self.a, 'dm', pair | dict(body='price'))
        room = dict(room_id=note['room_id'])
        reply = self.call(self.b, 'send', room | dict(body='agreement', reply_to_id=note['message_id'],
                                                      attempt_id=attempt))
        group = self.call(self.b, 'group', dict(title='pair', member_ids=[self.aid]))['room_id']
        self.call(self.b, 'send', dict(room_id=group, body='group note'), 'group')
        for scope in ({}, room, pair, dict(room_id=group), dict(attempt_id=attempt), dict(outside_attempt_id=attempt)):
            full = self.call(self.a, 'messages', dict(before=0) | scope)
            headers = self.call(self.a, 'messages', params | scope)
            self.assertIs(headers['headers_only'], True)
            self.assertEqual(headers['room'], full['room'])
            fields = {'seq', 'sender', 'message_id', 'sent_at', 'attempt_id', 'reply_to_id'}
            self.assertEqual(headers['items'], [{k: v for k, v in m.items() if k in fields} for m in full['items']])
        self.assertEqual(self.call(self.a, 'message', room | dict(message_id=reply['message_id']))['body'], 'agreement')
        self.assertEqual(self.call(self.a, 'inbox', dict(before=0))['total_unread'], 2)
        for scope in (room, dict(room_id=group), dict(attempt_id=attempt), dict(outside_attempt_id=attempt)):
            self.reject('not_found', self.c, 'messages', params | scope)
        for flag in (False, 1, 'true'):
            self.reject('invalid_fields', self.a, 'messages', params | dict(headers_only=flag))
        self.reject('invalid_fields', self.a, 'unread', room | dict(headers_only=True))

    def test_direct_replies_and_other_later_mail_partition_incoming_dms(self):
        earlier = self.call(self.b, 'dm', dict(member_id=self.aid, body='before the question'))
        question = self.call(self.a, 'dm', dict(member_id=self.bid, body='which page?'))
        room = dict(room_id=question['room_id'])
        scope = dict(replies_to_id=question['message_id'])
        others = dict(other_after_id=question['message_id'])
        query = scope | dict(before=0)
        self.assertFalse(self.call(self.a, 'messages', query)['items'])
        link = room | dict(reply_to_id=question['message_id'])
        task = self.call(self.a, 'post', POST)['task_id']
        attempt = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        first = self.call(self.b, 'send', link | dict(body='page 3', attempt_id=attempt))
        own = self.call(self.a, 'send', link | dict(body='self'))
        nested = self.call(self.b, 'send', room | dict(body='nested', reply_to_id=first['message_id']), 'nested')
        plain = self.call(self.b, 'send', room | dict(body='no reference'), 'plain')
        self.call(self.a, 'read-chat', room | dict(message_ids=[m['message_id'] for m in (earlier, first, nested)]))
        replies = [self.call(self.b, 'send', link | dict(body='update'), str(i)) for i in range(20)]
        page = self.call(self.a, 'messages', query)
        self.assertIs(page['headers_only'], True)
        self.assertEqual(page['replies_to_id'], question['message_id'])
        self.assertEqual([m['message_id'] for m in page['items']], [m['message_id'] for m in reversed(replies)])
        self.assertNotIn('body', page['items'][0])
        tail = self.call(self.a, 'messages', query | dict(before=page['next_before'], headers_only=True))
        self.assertIsNone(tail['next_before'])
        self.assertEqual(tail['items'], [dict(message_id=first['message_id'], sender=self.bid, seq=first['seq'],
                                              sent_at=self.now, attempt_id=attempt, reply_to_id=question['message_id'])])
        selected = scope | dict(message_id=first['message_id'])
        result = self.call(self.a, 'message', selected)
        self.assertEqual(result, room | scope | self.call(self.a, 'message', room | dict(message_id=first['message_id'])))
        self.assertEqual(result['body'], 'page 3')

        # All timestamps are identical. Only sequence within this DM distinguishes earlier mail.
        followups = [self.call(self.b, 'send', room | dict(body='aside'), f'aside-{i}') for i in range(19)]
        page = self.call(self.a, 'messages', others | dict(before=0))
        self.assertIs(page['headers_only'], True)
        self.assertEqual(page['other_after_id'], question['message_id'])
        self.assertEqual([m['message_id'] for m in page['items']], [m['message_id'] for m in reversed([plain, *followups])])
        self.assertNotIn('body', page['items'][0])
        tail = self.call(self.a, 'messages', others | dict(before=page['next_before'], headers_only=True))
        self.assertIsNone(tail['next_before'])
        self.assertEqual(tail['items'], [dict(message_id=nested['message_id'], sender=self.bid, seq=nested['seq'],
                                              sent_at=self.now, reply_to_id=first['message_id'])])
        picked = others | dict(message_id=nested['message_id'])
        self.assertEqual(self.call(self.a, 'message', picked)['body'], 'nested')
        self.assertEqual(self.call(self.a, 'message', others | dict(message_id=plain['message_id']))['body'], 'no reference')
        self.assertEqual(self.call(self.a, 'inbox', dict(before=0))['total_unread'], 40)
        other = self.call(self.c, 'dm', dict(member_id=self.aid, body='another conversation'))
        public = self.call(self.a, 'chat', dict(body='public'))
        group = self.call(self.a, 'group', dict(title='also A and B', member_ids=[self.bid]))
        shared = self.call(self.a, 'send', dict(room_id=group['room_id'], body='group'), 'group')
        for excluded in (question, own, nested, plain, other, public, shared):
            self.reject('not_found', self.a, 'message', scope | dict(message_id=excluded['message_id']))
        for excluded in (earlier, question, own, first, other, public, shared):
            self.reject('not_found', self.a, 'message', others | dict(message_id=excluded['message_id']))
        for action, data in (('messages', query), ('message', selected),
                             ('messages', others | dict(before=0)), ('message', picked)):
            for outsider in (self.b, self.c):
                self.reject('not_found', outsider, action, data)
            field = 'replies_to_id' if 'replies_to_id' in data else 'other_after_id'
            for invalid in (first, other, public, shared):
                self.reject('not_found', self.a, action, data | {field: invalid['message_id']})
            self.reject('invalid_fields', self.a, action, data | scope | others)
            for extra in (room, dict(member_id=self.bid), dict(attempt_id=attempt), dict(outside_attempt_id=attempt),
                          dict(since_attempt_id=attempt), dict(headers_only=False)):
                self.reject('invalid_fields', self.a, action, data | extra)

    def test_after_incoming_uses_dm_order_and_rechecks_the_recipient_on_single_reads(self):
        early = self.call(self.b, 'dm', dict(member_id=self.aid, body='early'))
        room = dict(room_id=early['room_id'])
        start = self.call(self.b, 'send', room | dict(body='page two'))
        scope = dict(after_incoming_id=start['message_id'])
        query = scope | dict(before=0)
        own = self.call(self.a, 'send', room | dict(body='sure?'))
        self.assertFalse(self.call(self.a, 'messages', query)['items'])
        answer = self.call(self.b, 'send', room | dict(body='yes', reply_to_id=own['message_id']), 'yes')
        self.call(self.a, 'read-chat', room | dict(message_ids=[m['message_id'] for m in (early, start, answer)]))
        # Equal timestamps; a separate correction and a previously read reply both qualify.
        later = [self.call(self.b, 'send', room | dict(body='correction'), str(i)) for i in range(20)]
        page = self.call(self.a, 'messages', query)
        self.assertIs(page['headers_only'], True)
        self.assertEqual(page['after_incoming_id'], start['message_id'])
        self.assertEqual([m['message_id'] for m in page['items']], [m['message_id'] for m in reversed(later)])
        self.assertNotIn('body', page['items'][0])
        tail = self.call(self.a, 'messages', scope | dict(before=page['next_before'], headers_only=True))
        self.assertIsNone(tail['next_before'])
        self.assertEqual(tail['items'], [dict(message_id=answer['message_id'], sender=self.bid, seq=answer['seq'],
                                              sent_at=self.now, reply_to_id=own['message_id'])])
        picked = scope | dict(message_id=answer['message_id'])
        result = self.call(self.a, 'message', picked)
        self.assertEqual(result['body'], 'yes')
        self.assertEqual(result['after_incoming_id'], start['message_id'])
        self.assertEqual(self.call(self.a, 'message', scope | dict(message_id=later[0]['message_id']))['body'], 'correction')
        self.assertEqual(self.call(self.a, 'inbox', dict(before=0))['total_unread'], 20)

        other = self.call(self.c, 'dm', dict(member_id=self.aid, body='other'))
        public = self.call(self.b, 'chat', dict(body='public'))
        group = self.call(self.a, 'group', dict(title='also A and B', member_ids=[self.bid]))
        shared = self.call(self.b, 'send', dict(room_id=group['room_id'], body='group'), 'group')
        for excluded in (early, start, own, other, public, shared):
            self.reject('not_found', self.a, 'message', scope | dict(message_id=excluded['message_id']))
        for action, data in (('messages', query), ('message', picked)):
            for outsider in (self.b, self.c):
                self.reject('not_found', outsider, action, data)
            for invalid in (own, public, shared):
                self.reject('not_found', self.a, action, data | dict(after_incoming_id=invalid['message_id']))
            for extra in (room, dict(replies_to_id=own['message_id']), dict(other_after_id=own['message_id']),
                          dict(since_attempt_id=self.aid), dict(headers_only=False)):
                self.reject('invalid_fields', self.a, action, data | extra)

    def test_incoming_directory_uses_original_take_time_not_label_or_read_state(self):
        task = self.call(self.a, 'post', POST)['task_id']
        old = self.call(self.b, 'take', dict(task_id=task, version=1))['attempt_id']
        first = dict(before=0, since_attempt_id=old)
        self.assertIsNone(self.call(self.a, 'messages', first)['room'])
        public = self.call(self.b, 'chat', dict(body='public'))
        self.reject('not_found', self.a, 'message', dict(since_attempt_id=old, message_id=public['message_id']))
        self.assertFalse(self.call(self.a, 'inbox', dict(before=0))['items'])
        early = self.call(self.b, 'dm', dict(member_id=self.aid, body='old note'))
        room = dict(room_id=early['room_id'])
        self.call(self.b, 'abandon', dict(attempt_id=old, body='stopped'))
        self.now = '2030-01-02T03:04:06.000+00:00'
        current = self.call(self.b, 'take', dict(task_id=task, version=2), 'again')['attempt_id']
        query = dict(before=0, since_attempt_id=current)
        self.assertFalse(self.call(self.a, 'messages', query)['items'])
        wrong = self.call(self.b, 'send', room | dict(body='correction', attempt_id=old))
        self.call(self.a, 'read-chat', room | dict(message_ids=[early['message_id'], wrong['message_id']]))
        own = self.call(self.a, 'send', room | dict(body='question'))
        self.call(self.b, 'submit', dict(attempt_id=current, body='delivery'))
        answer = self.call(self.b, 'send', room | dict(body='reply', attempt_id=current), 'answer')
        for i in range(20):
            self.call(self.b, 'send', room | dict(body=str(i)), str(i))
        other = self.call(self.c, 'dm', dict(member_id=self.aid, body='different peer'))
        page = self.call(self.a, 'messages', query)
        self.assertEqual(page['taken_at'], self.now)
        self.assertIs(page['headers_only'], True)
        self.assertEqual(len(page['items']), 20)
        self.assertTrue(all('attempt_id' not in m and 'body' not in m for m in page['items']))
        tail = self.call(self.a, 'messages', query | dict(before=page['next_before'], headers_only=True))
        self.assertIsNone(tail['next_before'])
        self.assertEqual([(m['message_id'], m['attempt_id']) for m in tail['items']],
                         [(answer['message_id'], current), (wrong['message_id'], old)])
        self.assertNotIn('body', tail['items'][1])
        self.assertEqual(tail['room']['unread'], 21)
        self.assertEqual(self.call(self.a, 'messages', first | dict(before=wrong['seq']))['items'][0]['message_id'],
                         early['message_id'])
        reverse, = self.call(self.b, 'messages', query)['items']
        self.assertEqual(reverse['message_id'], own['message_id'])
        self.reject('not_found', self.c, 'messages', query)
        selected = dict(since_attempt_id=current, message_id=wrong['message_id'])
        item = self.call(self.a, 'message', selected)
        self.assertEqual((item['body'], item['attempt_id'], item['since_attempt_id'], item['taken_at']),
                         ('correction', old, current, self.now))
        reverse = selected | dict(message_id=own['message_id'])
        self.assertEqual(self.call(self.b, 'message', reverse)['body'], 'question')
        for excluded in (early, own, public, other):
            self.reject('not_found', self.a, 'message', selected | dict(message_id=excluded['message_id']))
        self.reject('not_found', self.c, 'message', selected)
        self.assertEqual(self.call(self.a, 'messages', query), page)
        for extra in (room, dict(member_id=self.bid), dict(attempt_id=current), dict(outside_attempt_id=current),
                      dict(headers_only=False), dict(taken_at=self.now)):
            self.reject('invalid_fields', self.a, 'messages', query | extra)
            self.reject('invalid_fields', self.a, 'message', selected | extra)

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
        directory = self.call(self.a, 'messages', query | dict(headers_only=True))
        self.assertEqual(directory['next_before'], first['next_before'])
        tail = self.call(self.a, 'messages', query | dict(headers_only=True, before=directory['next_before']))
        self.assertEqual([m['message_id'] for m in tail['items']], [correction['message_id']])
        self.assertNotIn('body', tail['items'][0])
        for page in (first, last):
            self.assertEqual(page['room']['unread_by_label'], dict(matching=1, other=0, unlabeled=20))
            self.assertEqual(page['room']['unread'], 21)
        self.assertEqual(self.call(self.a, 'unread', room)['items'][0]['body'], 'current')
        reply, = self.call(self.b, 'messages', query)['items']
        self.assertEqual(reply['body'], 'own reply')
        self.assertNotIn('attempt_id', reply)
        self.assertEqual(reply['reply_to_id'], current_note['message_id'])

    def test_reply_and_ack_are_atomic_across_devices(self):
        first = self.call(self.a, 'dm', dict(member_id=self.bid, body='one'))
        ref = dict(room_id=first['room_id'])
        reply = ref | dict(body='reply', message_ids=[first['message_id']])
        # A failed reply lookup must roll back the read mark, too.
        other = self.call(self.a, 'chat', dict(body='public'))
        self.reject('not_found', self.b, 'send', reply | dict(reply_to_id=other['message_id']))
        self.assertEqual(self.read(self.b, 'inbox', before=0)['total_unread'], 1)
        reply['reply_to_id'] = first['message_id']
        devices = [(self.b, 'send', reply, key) for key in ('phone', 'desktop')]
        results = self.race(*devices)
        self.assertEqual(results.count('unread_changed'), 1)
        winner = 1 - results.index('unread_changed')
        self.assertEqual(self.call(*devices[winner]), results[winner])
        self.assertEqual(self.read(self.b, 'inbox', before=0)['total_unread'], 0)
        self.assertEqual([m['message_id'] for m in self.read(self.a, 'unread', **ref)['items']],
                         [results[winner]['message_id']])

    def test_ack_exact_oldest_prefix_with_own_replies_and_late_arrivals(self):
        data = {'title': 'review', 'member_ids': [self.bid, self.cid]}
        group = self.call(self.a, 'group', data)
        self.assertEqual(group, self.call(self.a, 'group', data))
        ref = {'room_id': group['room_id']}
        self.assertIsNone(self.call(self.b, 'unread', ref)['latest_message_id'])
        ids = []
        for n in range(21):
            ids.append(self.call(self.a, 'send', ref | {'body': str(n)}, str(n))['message_id'])
            if n == 1:
                own = self.call(self.b, 'send', ref | {'body': 'own'})
                self.assertEqual(self.call(self.b, 'unread', ref)['latest_message_id'], own['message_id'])
        page = self.call(self.b, 'unread', ref)
        self.assertEqual([m['message_id'] for m in page['items']], ids[:20])
        self.assertEqual(page['latest_message_id'], ids[-1])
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
        for other in (self.aid, '7' * 16):
            self.reject('invalid_members', self.a, 'dm', {'member_id': other, 'body': 'test'})
            self.reject('invalid_members', self.a, 'group', {'title': 'test', 'member_ids': [self.bid, other]})
        self.reject('invalid_fields', self.a, 'group', {'title': 'x', 'member_ids': [self.bid, self.bid]})
        self.reject('invalid_text', self.a, 'send', {'body': 'private', 'room_id': 'public'})
        self.assertFalse(self.call(self.b, 'inbox', {'before': 0})['items'])
