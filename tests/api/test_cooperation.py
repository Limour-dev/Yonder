"""Navigate by signatory and immutable round, never by the current assignee."""
from .guild import GuildTest, key_hash


class Cooperation(GuildTest):


    def test_context_moves_in_both_directions_without_crossing_conversations(self):
        peer = self.read(self.b, 'me')['member_id']
        ids = [self.call(self.a, 'send', dict(member_id=peer, body=str(i)), str(i))['message_id']
               for i in range(15)]
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'message-context', dict(message_id=ids[6]), '')
        self.call(self.a, 'withdraw-message', dict(message_id=ids[7]))
        self.reject('not_found', self.b, 'message-context', dict(message_id=ids[7]), '')
        unread = self.read(self.b, 'inbox')['total_unread']
        page = self.read(self.b, 'message-context', message_id=ids[6])
        self.assertEqual(page['room_kind'], 'dm')
        self.assertTrue(page['has_earlier'] and page['has_later'])
        self.assertEqual([m['body'] for m in page['items']], ['3', '4', '5', '6', '8', '9', '10'])
        earlier = self.read(self.b, 'message-context', message_id=ids[3], direction='earlier')
        later = self.read(self.b, 'message-context', message_id=ids[10], direction='later')
        self.assertFalse(earlier['has_earlier'] or later['has_later'])
        items = earlier['items'] + page['items'] + later['items']
        self.assertEqual([m['message_id'] for m in items], ids[:7] + ids[8:])
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], unread)

    def test_context_excludes_unrelated_text_and_preserves_old_annotations(self):
        from yonder.store import connect
        peer = self.read(self.b, 'me')['member_id']
        sent = self.call(self.a, 'send', dict(member_id=peer, body='question'))
        mid, room = sent['message_id'], sent['room_id']
        with connect(self.path) as db:
            db.execute('INSERT INTO letter_details VALUES (?,?)',
                       (int(mid, 16), '{"annotation":"old","follow_up":"question"}'))
        original = self.read(self.b, 'message', message_id=mid)
        self.assertEqual(original['annotation'], 'old')
        self.assertNotIn('follow_up', original)
        self.call(self.b, 'send', dict(room_id=room, body='x' * 100000))
        item, = self.read(self.b, 'unread', room_id=room)['items']
        self.assertNotIn('sent_later', item)
        self.assertEqual(item['body'], 'question')
        self.assertNotIn('follow_up', item)
        for field in (dict(request={'goal': 'other'}), dict(follow_up='question'), dict(resolve=True)):
            self.reject('invalid_fields', self.b, 'send', dict(room_id=room, body='new', **field), 'invalid')
        self.call(self.a, 'withdraw-message', dict(message_id=mid))
        self.reject('not_found', self.b, 'message', dict(message_id=mid), '')


    def test_multiple_mentions_are_not_delivery_instructions(self):
        first = self.call(self.a, 'send', dict(member_id=self.read(self.b, 'me')['member_id'], body='one\n\ntwo'))
        room, mid = first['room_id'], first['message_id']
        second = self.call(self.a, 'send', dict(room_id=room, body='three'), 'second')
        body = '\0{M:%s:%s:%s:2} and \0{M:%s:%s:%s}' % (
            first['node_id'], first['guild_id'], mid, first['node_id'], first['guild_id'], second['message_id'])
        reply = self.call(self.b, 'send', dict(room_id=room, body=body))
        self.assertEqual(self.read(self.a, 'message', message_id=reply['message_id'])['body'], body)
        self.assertEqual(self.read(self.b, 'message', message_id=mid, paragraph=2)['body'], 'two')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 2)
        self.reject('invalid_reference', self.b, 'send', dict(public=True, body=body), 'private')
        self.reject('invalid_fields', self.b, 'send', dict(reply_to_id=mid, body='no audience'), 'old')
        self.call(self.a, 'withdraw-message', dict(message_id=mid))
        self.reject('not_found', self.b, 'message', dict(message_id=mid, paragraph=2))
        self.assertEqual(self.read(self.a, 'message', message_id=reply['message_id'])['body'], body)

    def test_untitled_publication_and_revision_watch(self):
        data = dict(body='🌊', share_with_guild=True)
        article = self.call(self.a, 'publish-article', data)['article_id']
        self.assertEqual(self.read(self.b, 'article', article_id=article)['title'], '')
        self.call(self.b, 'watch-article', dict(article_id=article))
        self.assertEqual(self.read(self.b, 'article-watches')['items'][0]['article_id'], article)
        self.call(self.b, 'unwatch-article', dict(article_id=article))
        self.assertFalse(self.read(self.b, 'article-watches')['items'])

    def test_private_address_supports_reply_acknowledgment_and_close(self):
        target = self.read(self.b, 'me')['member_id']
        author = self.read(self.a, 'me')['member_id']
        question = self.call(self.a, 'send', dict(member_id=target, body='plain\ntext'))
        mid = question['message_id']
        args = dict(member_id=author, body='answer', message_ids=[mid], resolve_through_id=mid)
        answer = self.call(self.b, 'send', args)
        self.assertEqual(answer['read_seq'], question['seq'])
        self.assertNotIn('reply_to_id', answer)
        self.assertEqual(answer['resolution_id'], answer['message_id'])
        self.assertEqual(self.call(self.b, 'send', args), answer)
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 0)

    def test_invalid_closing_boundary_rolls_back_reply_and_read_marks(self):
        peer = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=peer, body='question'))
        other = self.call(self.a, 'send', dict(public=True, body='elsewhere'), 'public')
        room = dict(room_id=letter['room_id'])
        reply = dict(**room, body='answer', message_ids=[letter['message_id']],
                     resolve_through_id=other['message_id'])
        self.reject('not_found', self.b, 'send', reply, 'answer')
        unread, = self.read(self.b, 'unread', **room)['items']
        self.assertEqual(unread['message_id'], letter['message_id'])
        self.assertFalse(self.read(self.a, 'unread', **room)['items'])

        reply['resolve_through_id'] = letter['message_id']
        sent = self.call(self.b, 'send', reply, 'answer')
        self.assertEqual(sent['read_seq'], letter['seq'])
        self.assertEqual(sent['message_count'], 2)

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
        reply = self.call(self.b, 'send', dict(room_id=start['room_id'], body='answer'))
        later = self.call(self.b, 'send', dict(room_id=start['room_id'], body='more'), 'more')
        scope = dict(after_message_id=reply['message_id'])
        item, = self.read(self.a, 'messages', **scope)['items']
        self.assertEqual(item['message_id'], later['message_id'])
        self.assertNotIn('body', item)
        args = dict(scope, message_id=item['message_id'])
        self.assertEqual(self.read(self.a, 'message', **args)['after_message_id'], reply['message_id'])
        self.reject('not_found', self.b, 'message', args)
        outgoing = self.call(self.a, 'send', dict(room_id=start['room_id'], body='mine'), 'outgoing')
        self.reject('not_found', self.a, 'message', dict(scope, message_id=outgoing['message_id']))
        self.assertEqual([m['message_id'] for m in self.read(self.a, 'messages', **scope)['items']],
                         [later['message_id']])

    def test_atomic_last_letter_does_not_resolve_intervening_or_future_mail(self):
        a, b = self.a, self.b
        first = self.call(a, 'send', dict(member_id=self.read(b, 'me')['member_id'], body='one'))
        room = dict(room_id=first['room_id'])
        second = self.call(a, 'send', dict(**room, body='two'), 'two')
        args = dict(**room, resolve_through_id=first['message_id'], body='ok')
        self.assertTrue(self.call(b, 'send', args)['newer_mail'])
        args.update(resolve_through_id=second['message_id'])
        ended = self.call(b, 'send', args, 'close')
        self.assertNotIn('reply_to_id', ended)
        self.assertEqual(ended['message_count'], 4)
        self.assertNotIn('thread_ids', ended)
        new = self.call(a, 'send', dict(**room, body='new'), 'new')
        self.reject('state_changed', b, 'resolve-chat', dict(**room, message_id=ended['message_id']), 'stale')
        self.assertEqual(self.call(b, 'send', args, 'close'), ended)
        self.assertEqual(len(self.read(b, 'unread', **room)['items']), 3)
        self.assertEqual(self.call(b, 'resolve-chat', dict(**room, message_id=new['message_id']))['message_count'], 1)
        public = self.call(a, 'send', dict(public=True, body='public'), 'public')['message_id']
        self.reject('invalid_fields', b, 'send', dict(args, reply_to_id=public), 'public')
        self.assertEqual(len(self.read(b, 'messages')['items']), 1)

        self.reject('not_found', b, 'send', dict(**room, body='wrong', resolve_through_id=public), 'wrong')
        self.assertEqual(self.read(a, 'unread', **room)['room']['unread'], 2)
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
        ref = '\0{M:%s:%s:%s}' % (first['node_id'], first['guild_id'], mid)
        self.reject('invalid_reference', a, 'send', dict(member_id=carol, body=ref), 'cross')
        self.reject('not_found', c, 'resolve-chat', dict(**room, message_id=mid))
        for field in (dict(reply_to_id=mid), dict(reply_lines=[dict(first=1, last=1)]), dict(references=[dict(message_id=mid)])):
            self.reject('invalid_fields', b, 'send', dict(**room, body='no', **field))
        answer = self.call(b, 'send', dict(**room, body='answer'))
        self.reject('state_changed', a, 'resolve-chat', dict(message_id=mid), 'stale')
        close = dict(message_id=answer['message_id'])
        ended = self.call(a, 'resolve-chat', close)
        self.assertEqual(self.call(a, 'resolve-chat', close), ended)
        self.assertEqual(self.read(a, 'unread', **room)['room']['unread'], 1)
        proposal = dict(resolution_id=ended['resolution_id'], summary='public')
        self.reject('not_found', c, 'propose-record', proposal)
        offer = self.call(a, 'propose-record', proposal)
        decision = dict(record_id=offer['record_id'])
        ref = dict(event_id=offer['record_id'])
        self.reject('not_found', c, 'receipt', ref, '')
        self.assertFalse(self.read(b, 'receipt', **ref)['items'][0]['published'])
        self.assertFalse(self.read(c, 'records', member_id=bob, pending=True)['items'])
        self.assertEqual(self.read(a, 'records', member_id=bob, pending=True)['items'][0]['record_id'], offer['record_id'])
        self.reject('state_changed', a, 'approve-record', decision)
        self.reject('not_found', c, 'approve-record', decision)
        self.reject('not_found', c, 'withdraw-record', decision)
        self.assertFalse(self.read(c, 'records', member_id=bob)['items'])
        self.call(b, 'approve-record', decision)
        published, = self.read(c, 'records', member_id=bob)['items']
        self.assertEqual(self.read(c, 'receipt', **ref)['items'], [published])
        self.assertNotIn('room_id', published)
        self.assertNotIn('private', str(published))
        self.call(b, 'withdraw-record', decision)
        self.reject('not_found', a, 'receipt', ref, '')
        self.call(b, 'approve-record', decision)  # receipt replay never re-publishes
        self.assertFalse(self.read(c, 'records', member_id=bob)['items'])
