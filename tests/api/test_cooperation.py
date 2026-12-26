"""Navigate by signatory and immutable round, never by the current assignee."""
from .guild import GuildTest, POST, key_hash


class Cooperation(GuildTest):

    def test_original_follows_post_not_list_position_and_rechecks_withdrawal(self):
        from yonder.service import invoke
        from yonder.store import Problem
        article = self.call(self.a, 'publish-article', dict(title='a', body='essay', share_with_guild=True))
        topic = self.call(self.a, 'discuss', dict(article_id=article['article_id'], body='topic', share_with_guild=True))
        query = dict(discussion_id=topic['discussion_id'], page_size=1)
        fields = dict(discussion_id=topic['discussion_id'], reply_to_id=topic['discussion_id'], share_with_guild=True)
        self.call(self.b, 'reply-discussion', dict(fields, body='x' * 80000))
        item, = self.read(self.a, 'discussion', **query)['items']
        self.call(self.b, 'reply-discussion', dict(fields, body='new'), 'next')

        def download():
            return invoke(self.path, self.a, 'discussion', query, source=item['body']['source'], clock=lambda: self.now)

        self.assertEqual(download().read(self.path, 0), b'x' * 65536)
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=item['post_id']))
        with self.assertRaisesRegex(Problem, 'not_found'):
            download()

    def test_context_excludes_unrelated_text_and_preserves_old_annotations(self):
        from yonder.store import connect
        peer = self.read(self.b, 'me')['member_id']
        sent = self.call(self.a, 'send', dict(member_id=peer, body='question'))
        mid, room = sent['message_id'], sent['room_id']
        with connect(self.path) as db:
            db.execute('INSERT INTO letter_details VALUES (?,NULL,?)',
                       (int(mid, 16), '{"annotation":"old","follow_up":"question"}'))
        original = self.read(self.b, 'message', message_id=mid)
        self.assertEqual(original['annotation'], 'old')
        self.assertNotIn('follow_up', original)
        self.call(self.b, 'send', dict(room_id=room, body='x' * 100000))
        item, = self.read(self.b, 'context', room_id=room)['context']['items']
        self.assertTrue(item['sent_later'])
        self.assertEqual(item['body'], 'question')
        self.assertNotIn('follow_up', item)
        for field in (dict(request={'goal': 'other'}), dict(follow_up='question'), dict(resolve=True)):
            self.reject('invalid_fields', self.b, 'send', dict(reply_to_id=mid, body='new', **field), 'invalid')
        self.call(self.a, 'withdraw-message', dict(message_id=mid))
        self.reject('not_found', self.b, 'message', dict(message_id=mid), '')

    def test_live_item_quotes_and_reverse_history(self):
        a, b, c = self.a, self.b, self.c
        self.call(c, 'join', self.invitation())
        report = self.call(a, 'send', dict(member_id=self.read(b, 'me')['member_id'],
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
        question = self.call(self.a, 'send', dict(member_id=target, body='plain\ntext'))
        mid = question['message_id']
        args = dict(member_id=author, body='answer', reply_to_id=mid, message_ids=[mid], resolve_through_id=mid,
                    reply_lines=[dict(first=2, last=2)])
        answer = self.call(self.b, 'send', args)
        self.assertEqual(answer['read_seq'], question['seq'])
        self.assertEqual(answer['item_excerpts'], ['text'])
        self.assertEqual(answer['resolution_id'], answer['message_id'])
        self.assertEqual(self.call(self.b, 'send', args), answer)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 0)

    def test_profile_is_a_declaration_and_tag_pages_follow_the_last_key(self):
        account = self.read(self.a, 'me')
        self.assertNotIn('review_counts', account)
        self.assertIn('review_counts', self.read(self.a, 'me', with_queues=True))
        who = dict(member_id=account['member_id'])
        profile = dict(body='原文' * 16000, skills=['B', 'C'], response={'first_response': 0, 'accepts_follow_up': False})
        self.call(self.a, 'publish-profile', profile)
        before = self.read(self.b, 'profile', **who)
        same = self.call(self.a, 'publish-profile', profile, 'sync')
        self.assertTrue(same['unchanged'])
        self.assertEqual(before, self.read(self.b, 'profile', **who))
        first = self.read(self.b, 'people', tags_only=True, page_size=1)
        self.assertEqual(first['items'][0]['skill'], 'b')
        self.call(self.a, 'publish-profile', profile | dict(skills=['A', 'B', 'C']), 'changed')
        self.assertEqual(self.call(self.a, 'publish-profile', profile, 'sync'), same)
        self.assertEqual(self.read(self.b, 'profile', **who)['skills'], ['A', 'B', 'C'])
        last = self.read(self.b, 'people', tags_only=True, before=first['next_before'])
        self.assertEqual([tag['skill'] for tag in last['items']], ['c'])
        self.assertIsNone(last['next_before'])

    def test_incoming_relations_recheck_direction_on_both_page_and_letter(self):
        bob = self.read(self.b, 'me')['member_id']
        start = self.call(self.a, 'send', dict(member_id=bob, body='question'))
        reply = self.call(self.b, 'send', dict(reply_to_id=start['message_id'], body='answer'))
        later = self.call(self.b, 'send', dict(room_id=start['room_id'], body='more'), 'more')
        for relation, anchor, expected in [('direct', start, reply), ('other', start, later), ('later', reply, later)]:
            scope = dict(relation=relation, after_message_id=anchor['message_id'])
            item, = self.read(self.a, 'messages', **scope)['items']
            self.assertEqual(item['message_id'], expected['message_id'])
            self.assertNotIn('body', item)
            args = dict(scope, message_id=item['message_id'])
            self.assertEqual(self.read(self.a, 'message', **args)['relation'], relation)
            self.reject('not_found', self.b, 'message', args)

    def test_atomic_last_letter_does_not_resolve_intervening_or_future_mail(self):
        a, b = self.a, self.b
        first = self.call(a, 'send', dict(member_id=self.read(b, 'me')['member_id'], body='one'))
        room = dict(room_id=first['room_id'])
        second = self.call(a, 'send', dict(**room, body='two'), 'two')
        args = dict(reply_to_id=second['message_id'], resolve_through_id=first['message_id'], body='ok')
        self.assertTrue(self.call(b, 'send', args)['newer_mail'])
        self.assertNotIn('resolution_id', self.read(a, 'context', **room)['context'])
        args.update(reply_to_id=first['message_id'], resolve_through_id=second['message_id'])
        ended = self.call(b, 'send', args, 'close')
        self.assertEqual(ended['reply_to_id'], first['message_id'])
        self.assertEqual(ended['message_count'], 4)
        self.assertEqual(set(ended['thread_ids']), {first['message_id'], second['message_id']})
        self.assertEqual(self.read(a, 'context', **room)['context']['resolution_id'], ended['resolution_id'])
        new = self.call(a, 'send', dict(**room, body='new'), 'new')
        self.reject('state_changed', b, 'resolve-chat', dict(**room, message_id=ended['message_id']), 'stale')
        self.assertEqual(self.call(b, 'send', args, 'close'), ended)
        view = self.read(b, 'context', **room)['context']
        self.assertNotIn('resolution_id', view)
        self.assertEqual(len(view['unread_ids']), 3)
        self.assertEqual(self.call(b, 'resolve-chat', dict(**room, message_id=new['message_id']))['message_count'], 1)
        public = self.call(a, 'send', dict(public=True, body='public'), 'public')['message_id']
        self.reject('invalid_fields', b, 'send', dict(args, reply_to_id=public), 'public')
        self.assertEqual(len(self.read(b, 'messages')['items']), 1)

        self.reject('not_found', b, 'send', dict(**room, body='wrong', resolve_through_id=public), 'wrong')
        self.assertEqual(self.read(a, 'context', **room)['context']['room']['unread'], 2)
        final = self.call(b, 'send', dict(**room, body='bye', resolve_through_id=new['message_id']), 'final')
        self.assertNotIn('reply_to_id', final)
        self.assertNotIn('thread_id', final)
        self.assertEqual(final['resolution_id'], final['message_id'])

    def test_round_visibility_and_revocation(self):
        a, b, c = self.a, self.b, self.c
        bob = self.read(b, 'me')['member_id']
        carol = self.call(c, 'join', self.invitation())['member_id']
        first = self.call(a, 'send', dict(member_id=bob, body='private'))
        room = dict(room_id=first['room_id'])
        mid = first['message_id']
        self.reject('invalid_reference', a, 'send', dict(member_id=carol, references=[dict(message_id=mid)], body='no'), 'cross')
        self.reject('not_found', c, 'resolve-chat', dict(**room, message_id=mid))
        for first, last in [(1, 2), (2, 1), (0, 1)]:
            self.reject('invalid_fields', b, 'send', dict(reply_to_id=mid, reply_lines=[dict(first=first, last=last)], body='no'))
        answer = self.call(b, 'send', dict(reply_to_id=mid, body='answer'))
        close = dict(**room, message_id=answer['message_id'])
        ended = self.call(a, 'resolve-chat', close)
        self.assertEqual(self.call(a, 'resolve-chat', close), ended)
        self.assertEqual(self.read(a, 'context', **room)['context']['room']['unread'], 1)
        offer = self.call(a, 'propose-record', dict(**room, resolution_id=ended['resolution_id'], summary='public'))
        decision = dict(record_id=offer['record_id'])
        self.assertFalse(self.read(c, 'records', member_id=bob, pending=True)['items'])
        self.assertEqual(self.read(a, 'records', member_id=bob, pending=True)['items'][0]['record_id'], offer['record_id'])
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
        room = self.call(self.a, 'send', dict(member_id=bob, attempt_id=old, body='first'))['room_id']
        self.call(self.b, 'send', dict(member_id=alice, body='unrelated'))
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
