"""Navigate by signatory and immutable round, never by the current assignee."""
from .guild import GuildTest, POST, key_hash


class Cooperation(GuildTest):
    def test_offline_round_and_reference_conversion_is_atomic(self):
        import sqlite3
        from unittest.mock import patch
        from yonder import store, upgrade

        peer = self.read(self.b, 'me')['member_id']
        task = self.call(self.a, 'post', POST)
        letter = self.call(self.a, 'dm', dict(member_id=peer, body='Intro\n- first\n- last'))
        room = dict(room_id=letter['room_id'])
        self.call(self.a, 'resolve-chat', room)
        reply = self.call(self.b, 'send', dict(reply_to_id=letter['message_id'], body='question'))
        closed = self.call(self.b, 'resolve-chat', room)
        account = self.read(self.a, 'wallet')
        with store.connect(self.path) as db:
            db.execute('ALTER TABLE resolutions DROP COLUMN after_seq')
            db.execute('UPDATE letter_details SET header=? WHERE message_id=?',
                       ('{"reply_items":[2]}', int(reply['message_id'], 16)))
            db.execute('PRAGMA user_version=114')
        with patch.object(store, 'check_database', side_effect=[None, ValueError('interrupted')]):
            with self.assertRaisesRegex(ValueError, 'interrupted'):
                upgrade.upgrade(self.path)
        with sqlite3.connect(self.path / store.DB_NAME) as db:
            self.assertEqual(db.execute('PRAGMA user_version').fetchone()[0], 114)
            self.assertNotIn('after_seq', [r[1] for r in db.execute('PRAGMA table_info(resolutions)')])
        db.close()
        upgrade.upgrade(self.path)
        self.assertEqual(self.read(self.b, 'me')['member_id'], peer)
        self.assertEqual(self.read(self.a, 'wallet'), account)
        self.assertEqual(self.read(self.a, 'show', task_id=task['task_id'])['criteria'], POST['criteria'])
        self.assertEqual(self.call(self.b, 'resolve-chat', room), closed)
        message = self.read(self.a, 'message', message_id=reply['message_id'])
        self.assertEqual(message['reply_lines'], [dict(first=3, last=3)])
        self.assertEqual(message['item_excerpts'], ['- last'])
        self.assertEqual(message['body'], 'question')
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'message', dict(message_id=reply['message_id']), '')

    def test_context_excludes_unrelated_text_and_preserves_old_annotations(self):
        from yonder.store import connect
        peer = self.read(self.b, 'me')['member_id']
        sent = self.call(self.a, 'dm', dict(member_id=peer, body='question'))
        mid, room = sent['message_id'], sent['room_id']
        with connect(self.path) as db:
            db.execute('INSERT INTO letter_details VALUES (?,NULL,?,?)',
                       (int(mid, 16), '{}', '{"request":{"goal":"old"},"evidence":[{"claim":"old"}]}'))
        old = self.read(self.b, 'message', message_id=mid)
        self.assertEqual(old['request'], {'goal': 'old'})
        self.assertEqual(old['evidence'], [{'claim': 'old'}])
        self.call(self.b, 'send', dict(room_id=room, body='x' * 100000))
        item, = self.read(self.b, 'context', room_id=room)['context']['items']
        self.assertTrue(item['sent_later'])
        self.assertEqual(item['body'], 'question')
        self.reject('invalid_fields', self.a, 'dm', dict(member_id=peer, body='new', request={'goal': 'other'}))
        self.call(self.a, 'withdraw-message', dict(message_id=mid))
        self.reject('not_found', self.b, 'message', dict(message_id=mid), '')

    def test_live_item_quotes_and_reverse_history(self):
        a, b, c = self.a, self.b, self.c
        self.call(c, 'join', self.invitation())
        report = self.call(a, 'dm', dict(member_id=self.read(b, 'me')['member_id'],
                                        body='- first\n```\n- ignore\n```\n|rank|name|\n|--|--|\n|8|private title|'))
        mid = report['message_id']
        room = dict(room_id=report['room_id'])
        first_line, last_line = dict(first=1, last=1), dict(first=7, last=7)
        args = dict(reply_to_id=mid, reply_lines=[last_line, first_line], body='check')
        receipt = self.call(b, 'send', args)
        self.assertEqual(receipt['item_excerpts'], ['|8|private title|', '- first'])
        self.assertEqual(self.read(a, 'message', message_id=receipt['message_id'])['body'], 'check')
        self.call(b, 'send', dict(**room, references=[dict(message_id=mid)], body='correction'), 'correct')
        self.call(b, 'send', dict(args, reply_lines=[first_line]), 'one')
        last = self.call(b, 'send', dict(args, reply_lines=[dict(first=6, last=7)]), 'two')
        query = dict(reply_to_id=mid, reply_lines=[last_line], page_size=1)
        first = self.read(a, 'messages', **query)
        self.assertEqual(first['items'][0]['message_id'], last['message_id'])
        next_page = self.read(a, 'messages', **query, before=first['next_before'])
        self.assertEqual(next_page['items'][0]['message_id'], receipt['message_id'])
        self.assertEqual(len(self.read(a, 'messages', cited_message_id=mid)['items']), 4)
        self.assertNotIn('private title', str(self.read(a, 'messages', **query, headers_only=True)))
        self.reject('not_found', c, 'messages', query, '')
        self.reject('not_found', c, 'messages', dict(cited_message_id=mid), '')
        self.assertEqual(self.read(a, 'context', **room)['context']['room']['unread'], 4)
        self.call(a, 'withdraw-message', dict(message_id=mid))
        self.assertNotIn('item_excerpts', self.call(b, 'send', args))
        self.assertNotIn('private title', str(self.read(b, 'context', **room)))
        self.reject('not_found', b, 'messages', query, '')

    def test_private_address_supports_reply_acknowledgment_and_close(self):
        target = self.read(self.b, 'me')['member_id']
        author = self.read(self.a, 'me')['member_id']
        question = self.call(self.a, 'dm', dict(member_id=target, body='plain\ntext'))
        mid = question['message_id']
        args = dict(member_id=author, body='answer', reply_to_id=mid, message_ids=[mid], resolve=True,
                    reply_lines=[dict(first=2, last=2)])
        answer = self.call(self.b, 'dm', args)
        self.assertEqual(answer['read_seq'], question['seq'])
        self.assertEqual(answer['item_excerpts'], ['text'])
        self.assertEqual(answer['resolution_id'], answer['message_id'])
        self.assertEqual(self.call(self.b, 'dm', args), answer)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 0)

    def test_atomic_last_letter_does_not_resolve_intervening_or_future_mail(self):
        a, b = self.a, self.b
        first = self.call(a, 'dm', dict(member_id=self.read(b, 'me')['member_id'], body='one'))
        room = dict(room_id=first['room_id'])
        second = self.call(a, 'send', dict(**room, body='two'))
        args = dict(reply_to_id=first['message_id'], resolve=True, body='ok')
        self.assertTrue(self.call(b, 'send', args)['newer_mail'])
        self.assertNotIn('resolution_id', self.read(a, 'context', **room)['context'])
        args.update(reply_to_id=second['message_id'])
        ended = self.call(b, 'send', args, 'close')
        self.assertEqual(ended['message_count'], 4)
        self.assertEqual(set(ended['thread_ids']), {first['message_id'], second['message_id']})
        self.assertEqual(self.read(a, 'context', **room)['context']['resolution_id'], ended['resolution_id'])
        self.call(a, 'send', dict(**room, body='new'), 'new')
        self.assertEqual(self.call(b, 'send', args, 'close'), ended)
        view = self.read(b, 'context', **room)['context']
        self.assertNotIn('resolution_id', view)
        self.assertEqual(len(view['unread_ids']), 3)
        self.assertEqual(self.call(b, 'resolve-chat', room)['message_count'], 1)
        public = self.call(a, 'chat', dict(body='public'))['message_id']
        self.reject('invalid_fields', b, 'send', dict(args, reply_to_id=public), 'public')
        self.assertEqual(len(self.read(b, 'messages')['items']), 1)

    def test_round_visibility_and_revocation(self):
        a, b, c = self.a, self.b, self.c
        bob = self.read(b, 'me')['member_id']
        carol = self.call(c, 'join', self.invitation())['member_id']
        first = self.call(a, 'dm', dict(member_id=bob, body='private'))
        room = dict(room_id=first['room_id'])
        mid = first['message_id']
        self.reject('invalid_reference', a, 'dm', dict(member_id=carol, references=[dict(message_id=mid)], body='no'), 'cross')
        self.reject('not_found', c, 'resolve-chat', room)
        for first, last in [(1, 2), (2, 1), (0, 1)]:
            self.reject('invalid_fields', b, 'send', dict(reply_to_id=mid, reply_lines=[dict(first=first, last=last)], body='no'))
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
