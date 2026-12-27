"""Navigate by signatory and immutable round, never by the current assignee."""
from .guild import GuildTest, key_hash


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

    def test_member_card_shows_only_live_recent_public_excerpts(self):
        who = dict(member_id=self.read(self.b, 'me')['member_id'])
        self.call(self.b, 'send', dict(public=True, body='last week'))
        self.now = '2030-01-10T03:04:05.000+00:00'
        self.call(self.a, 'send', dict(public=True, body='not theirs'))
        card = self.read(self.a, 'profile', **who)
        self.assertEqual((card['available_g'], card['membership_days'], card['public']), (self.grant_g, 8, []))
        self.assertFalse(self.read(self.a, 'people')['items'])
        for i in range(5):
            sent = self.call(self.b, 'send', dict(public=True, body=str(i) * 150), str(i))
        self.call(self.b, 'withdraw-message', dict(message_id=sent['message_id']))
        excerpts = self.read(self.a, 'profile', **who)['public']
        self.assertEqual([item['preview'] for item in excerpts], [n * 100 for n in '321'])
        self.assertTrue(all(item['truncated'] for item in excerpts))
        self.call(self.b, 'publish-profile', dict(body='about me'))
        bio = self.read(self.a, 'profile', **who)
        self.assertEqual(bio['bio'], 'about me')
        self.assertEqual(bio['public'], excerpts)
        self.call(self.b, 'hide-profile')
        self.assertEqual(self.read(self.a, 'profile', **who)['public'], excerpts)

    def test_member_card_is_guild_wide_but_dm_link_is_private(self):
        who = dict(member_id=self.read(self.b, 'me')['member_id'])
        self.reject('not_found', self.a, 'profile', dict(member_id='0000000000000001'), '')
        self.call(self.c, 'join', self.invitation())
        sent = self.call(self.b, 'send', dict(member_id=self.read(self.c, 'me')['member_id'], body='private'))
        card = self.read(self.c, 'profile', **who)
        self.assertEqual(card.pop('dm_room_id'), sent['room_id'])
        self.assertEqual(card['public'], [])
        self.assertEqual(card, self.read(self.a, 'profile', **who))
        self.assertEqual(card, self.read(self.b, 'profile', **who))

    def test_profile_is_a_declaration_and_tag_pages_follow_the_last_key(self):
        account = self.read(self.a, 'me')
        self.assertNotIn('outstanding_promises', account)
        self.assertIn('outstanding_promises', self.read(self.a, 'me', with_queues=True))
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
