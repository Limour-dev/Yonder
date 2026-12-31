"""One address can occur in many audiences. Only the source grants discovery."""
from .guild import GuildTest
from yonder import originals, store


REMOTE = '\0{D:0000000000000001:0000000000000002:0000000000000003}'


def address(kind, receipt, field, suffix=''):
    return f"\0{{{kind}:{receipt['node_id']}:{receipt['guild_id']}:{receipt[field]}{suffix}}}"


class Mentions(GuildTest):
    def test_same_original_is_not_equal_words_or_a_way_to_read_private_sources(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        text = '我怕打雷。'
        letter = self.call(self.a, 'send', dict(member_id=bob, body=text))['message_id']
        bio = self.call(self.a, 'send', dict(describe='self', original_id=letter, skills=['翻译'], keep_public=True), 'bio')
        self.call(self.a, 'hide-profile')
        equal = self.call(self.a, 'send', dict(describe=self.seed, body=text, keep_public=True), 'copy')
        note = dict(describe=self.seed, original_id=bio['event_id'], keep_public=True)
        linked = self.call(self.a, 'send', note, 'use')
        self.assertTrue(self.call(self.a, 'send', note | dict(original_id=letter), 'same')['unchanged'])
        hidden = self.call(self.a, 'send', dict(describe=self.seed, original_id=letter), 'private')
        self.call(self.a, 'give-object', dict(object_id=self.seed, member_id=bob))
        self.call(self.b, 'send', dict(describe=self.seed, body='豆包'))
        uses = self.read(self.c, 'story', event_id=linked['event_id'], oldest=True)
        self.assertEqual(uses['total'], 2)
        first, second = uses['items']
        self.assertEqual((first['member_id'], second['object_id']), (alice, self.seed))
        self.assertNotIn('skills', first)
        self.assertEqual(first['event_id'], bio['event_id'])
        self.assertEqual(second['event_id'], linked['event_id'])
        self.assertEqual(self.read(self.c, 'receipt', event_id=linked['event_id'])['items'], [second])
        self.reject('not_found', self.c, 'receipt', dict(event_id=hidden['event_id']), '')
        self.assertEqual(self.read(self.c, 'story', event_id=equal['event_id'])['total'], 1)
        for source in (letter, hidden['event_id']):
            self.reject('not_found', self.c, 'story', dict(event_id=source), '')
        self.reject('not_found', self.c, 'send', dict(describe='self', original_id=linked['event_id']))
        self.assertFalse(self.read(self.b, 'objects', keyword='打雷')['items'])
        self.assertEqual(self.read(self.b, 'objects', keyword='豆包')['items'][0]['object_id'], self.seed)
        page = dict(object_id=self.seed, oldest=True, page_size=2)
        old = self.read(self.c, 'story', **page)
        self.assertEqual(old['total'], 3)
        self.assertEqual(old['items'][-1], second)
        last = self.read(self.c, 'story', **page, before=old['next_before'])
        self.assertEqual([item['body'] for item in last['items']], ['豆包'])
        self.assertIsNone(last['next_before'])
        self.assertFalse(self.read(self.c, 'movements', **page)['items'])
        self.assertEqual(self.read(self.a, 'movements', **page)['items'][0]['action'], 'take-object')
        self.assert_ledger(1000)

    def test_story_is_not_a_custody_log_or_a_public_archive(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        obj = dict(object_id=self.seed)
        mark = self.read(self.a, 'object', **obj)['mark']
        space = self.call(self.a, 'open-interior', dict(**obj, seal_id=self.seed))['space_id']
        self.call(self.a, 'enter-space', dict(space_id=space))
        first = self.call(self.a, 'send', dict(describe=self.seed, body='渡口 ' + REMOTE))
        self.call(self.a, 'give-object', dict(**obj, member_id=bob))
        self.assertEqual(self.read(self.a, 'story', space_id=space), self.read(self.b, 'story', mark=mark))
        self.reject('forbidden', self.b, 'story', dict(space_id=space), '')
        self.reject('not_found', self.b, 'send', dict(describe='self', original_id=first['event_id']))
        self.call(self.b, 'send', dict(describe=self.seed, body='新港'))
        current, old = self.read(self.a, 'story', **obj)['items']
        self.assertEqual((current['author_id'], old['author_id']), (bob, alice))
        self.assertTrue(current['current'])
        self.assertFalse(old['current'])
        self.assertEqual(old['body'], '渡口 ' + REMOTE)
        self.assertIsNone(self.read(self.b, 'story', **obj, page_size=1)['next_before'])
        self.assertFalse(self.read(self.b, 'mentions', scope='guild', targets=[REMOTE])['items'])
        self.call(self.b, 'hide-profile', obj)
        self.assertEqual(self.read(self.a, 'story', **obj)['items'], [old])
        self.assertFalse(self.read(self.b, 'movements', **obj)['items'])
        move, take = self.read(self.a, 'movements', **obj)['items']
        self.assertEqual((move['action'], move['member_id'], take['action']), ('give-object', bob, 'take-object'))
        self.assertIn(space, [m['space_id'] for m in self.read(self.a, 'movements', member_id=alice)['items']])
        self.assertFalse(self.read(self.b, 'movements', member_id=alice)['items'])
        self.assert_ledger(1000)

    def test_return_to_an_old_description_without_republishing_old_terms(self):
        alice = self.read(self.a, 'me')['member_id']
        publish = dict(describe='self', body='渡口', skills=['船工'], share_record=True)
        first = self.call(self.a, 'send', publish)
        rewrite = self.call(self.a, 'send', publish, 'same')
        self.assertTrue(rewrite['unchanged'])  # Same presentation, independent edition.
        self.assertNotEqual(first['event_id'], rewrite['event_id'])
        self.call(self.a, 'send', dict(describe='self', body='桥'), 'edit')
        self.call(self.a, 'hide-profile')
        self.call(self.a, 'hide-profile', {}, 'again')
        self.assertFalse(self.read(self.b, 'story', member_id=alice)['items'])
        restored = self.call(self.a, 'send', dict(describe='self', original_id=first['event_id']), 'return')
        page = self.read(self.a, 'story', member_id=alice, page_size=2)
        active, withdrawal = page['items']
        self.assertEqual(active['event_id'], restored['event_id'])
        self.assertNotIn('skills', active)
        self.assertFalse(active['share_record'])
        self.assertFalse(withdrawal['published'])
        self.assertNotIn('body', withdrawal)
        edit, repeated, old = self.read(self.a, 'story', object_id=alice, before=page['next_before'])['items']
        self.assertEqual(repeated['event_id'], rewrite['event_id'])
        self.assertEqual(edit['body'], '桥')
        self.assertEqual(old['body'], active['body'])
        self.assertEqual(old['skills'], ['船工'])
        self.assertTrue(old['share_record'])
        self.assertFalse(self.read(self.b, 'people', skill='船工')['items'])

    def test_one_original_on_a_resident_a_letter_a_space_and_a_seal(self):
        alice = self.read(self.a, 'me')['member_id']
        bob = self.read(self.b, 'me')['member_id']
        obj = dict(object_id=self.seed)
        body = '上游来信 ' + REMOTE
        letter = self.call(self.a, 'send', dict(member_id=bob, body=body))
        use = dict(original_id=letter['message_id'])
        space = self.call(self.a, 'create-space')['space_id']
        self.reject('idempotency_conflict', self.a, 'send', dict(describe='self', **use))
        self.call(self.a, 'send', dict(space_id=space, version=1, **use), 'space')
        self.call(self.a, 'send', dict(describe='self', **use), 'bio')
        self.assertTrue(self.call(self.a, 'send', dict(describe='self', **use), 'again')['unchanged'])
        self.reject('not_found', self.b, 'send', dict(describe='self', **use))
        self.reject('forbidden', self.b, 'send', dict(body=body, describe=self.seed))
        self.reject('forbidden', self.a, 'send', dict(body=body, describe=bob), 'peer')
        note = self.call(self.a, 'send', dict(describe=self.seed, **use), 'seal')
        self.assertEqual(self.read(self.b, 'profile', member_id=alice)['bio'], body)
        self.assertEqual(self.read(self.b, 'object', object_id=alice)['description']['body'], body)
        self.assertEqual(len(self.read(self.b, 'people')['items']), 1)
        card = self.read(self.b, 'object', **obj)
        self.assertNotIn('held', card)
        self.assertEqual(card['description'], dict(author_id=alice, written_at=note['at'], body=body))
        marks = dict(scope='guild', targets=[REMOTE])
        hit, profile = self.read(self.b, 'mentions', **marks)['items']
        self.assertEqual(profile['kind'], 'profile')
        source = '\0{' + card['mark'] + '}'
        self.assertEqual(hit['source'], source)
        links = dict(relation_id='0000000000000002', bindings=[dict(name='出处', value=source)])
        self.assertEqual(len(self.read(self.b, 'find', **links)['items']), 1)
        self.call(self.a, 'give-object', obj | dict(member_id=bob))
        self.reject('forbidden', self.a, 'hide-profile', obj)
        self.assertEqual(self.read(self.a, 'object', mark=card['mark']), card)
        self.call(self.b, 'send', dict(describe=self.seed, body=body), 'replace')
        self.assertEqual(self.read(self.a, 'object', **obj)['description']['author_id'], bob)
        self.call(self.b, 'hide-profile', obj)
        self.assertNotIn('description', self.read(self.b, 'object', **obj))
        self.assertFalse(self.read(self.b, 'find', **links)['items'])
        self.call(self.a, 'hide-profile')
        self.assertFalse(self.read(self.b, 'mentions', **marks)['items'])
        self.assertEqual(self.read(self.b, 'message', message_id=letter['message_id'])['body'], body)
        self.assert_ledger(1000)

    def test_reusing_text_does_not_make_a_private_mention_public(self):
        peer = self.read(self.b, 'me')['member_id']
        letter = self.call(self.a, 'send', dict(member_id=peer, body='private'))
        reply = self.call(self.a, 'send', dict(member_id=peer, body=address('M', letter, 'message_id')), 'reply')
        for target in ('self', self.seed):
            self.reject('invalid_reference', self.a, 'send', dict(describe=target, original_id=reply['message_id']), 'bio')

    def test_walk_both_ends_of_a_reference(self):
        book = self.call(self.a, 'publish-article', dict(body='一\n\n二', share_with_guild=True))
        target = address('D', book, 'article_id')
        second = target[:-1] + ':2}'
        long = '岸' * ((originals.BLOCK - 3) // 3) + '\n\n'
        text = long + second + '\n\n' + REMOTE + '\n\n' + target
        source = self.call(self.b, 'publish-article', dict(body=text, share_with_guild=True))
        self.call(self.b, 'send', dict(public=True, body=REMOTE))
        options = dict(targets=[second, REMOTE])
        self.reject('scope_required', self.a, 'mentions', options, '')
        hit, = self.read(self.a, 'mentions', **options, scope='guild')['items']
        self.assertEqual([p['at'] for p in hit['places']], [address('D', source, 'article_id', ':' + n) for n in '23'])
        self.assertEqual(hit['places'][0]['excerpt'], second)
        self.assertEqual(hit['places'][1]['excerpt'], REMOTE)
        page = self.read(self.a, 'mentions', targets=[target], scope=dict(article_id=source['article_id']))
        self.assertEqual([p['target'] for p in page['items'][0]['places']], [second, target])
        for bad in [target[1:], target + REMOTE, target + 'x', target[:-1] + ':I2}']:
            self.reject('invalid_reference', self.a, 'mentions', dict(targets=[bad]), '')

    def test_ordered_mentions_in_an_unindexed_letter_stay_in_their_paragraphs(self):
        middle = '🧭' * 60 + REMOTE + '岸' * 120
        body = 'first\r\n\r\n' + middle + '\n\n' + REMOTE + REMOTE + '\n\nlast'
        letter = self.call(self.a, 'send', dict(public=True, body=body))
        hit, = self.read(self.b, 'mentions', targets=[REMOTE], scope='guild')['items']
        self.assertEqual([p['at'] for p in hit['places']],
                         [address('M', letter, 'message_id', ':' + n) for n in '233'])
        self.assertEqual([p['excerpt'] for p in hit['places']],
                         ['…' + '🧭' * 48 + REMOTE + '岸' * 111 + '…', REMOTE * 2, REMOTE * 2])

    def test_visible_page_only_and_continuation_inside_a_book(self):
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.a, 'send', dict(member_id=peer, body='hidden ' + REMOTE))
        book = self.call(self.a, 'publish-article', dict(body='\n\n'.join([REMOTE] * 23), share_with_guild=True))
        self.call(self.a, 'send', dict(member_id=peer, body='also private ' + REMOTE), 'later')
        options = dict(targets=[REMOTE], scope='guild', page_size=1)
        page = self.read(self.b, 'mentions', **options)
        first, = page['items']
        self.assertEqual(first['source'], address('D', book, 'article_id'))
        last = self.read(self.b, 'mentions', before=page['next_before'], **options)
        self.assertIsNone(last['next_before'])
        hits = first['places'] + last['items'][0]['places']
        self.assertEqual([p['at'] for p in hits], [address('D', book, 'article_id', f':{n}') for n in range(1, 24)])

    def test_current_editions_and_inline_originals_only(self):
        q = dict(targets=[REMOTE], scope='guild')
        self.call(self.a, 'send', dict(describe='self', body=REMOTE), 'bio')
        issue = self.call(self.a, 'post-issue', dict(title='old', body=REMOTE))['issue_id']
        self.call(self.a, 'close-issue', dict(issue_id=issue))
        self.call(self.a, 'create-clause', dict(title='review', template='检查' + REMOTE))
        promise = self.call(self.a, 'make-promise', dict(statement='read ' + REMOTE))
        self.call(self.a, 'fulfil-promise', dict(promise_id=promise['promise_id'], body='checked ' + REMOTE))
        hits = self.read(self.b, 'mentions', **q)['items']
        self.assertEqual([h['kind'] for h in hits], ['delivery', 'promise', 'clause', 'issue', 'profile'])
        for hit in hits:
            self.assertIn(REMOTE, hit['places'][0]['excerpt'])
        self.call(self.a, 'hide-profile')
        self.assertEqual(len(self.read(self.b, 'mentions', **q)['items']), 4)

    def test_room_and_selected_lines_do_not_cross_audiences(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.call(self.a, 'group', dict(member_ids=[peer], title='study'))['room_id']
        msg = self.call(self.a, 'send', dict(room_id=room, body='one\n- two'))
        line = address('M', msg, 'message_id', ':L2')
        item = address('M', msg, 'message_id', ':I1')
        answer = self.call(self.b, 'send', dict(room_id=room, body='one\n\n' + line + REMOTE))
        q = dict(targets=[line])
        page = self.read(self.a, 'mentions', **q)
        self.assertEqual(page['scope'], address('R', msg, 'room_id'))
        self.assertEqual(page['items'][0]['places'][0]['at'], address('M', answer, 'message_id', ':2'))
        self.assertFalse(self.read(self.a, 'mentions', targets=[item])['items'])
        member = address('U', msg | dict(member_id=peer), 'member_id')
        self.reject('scope_required', self.a, 'mentions', dict(targets=[line, member]), '')
        self.assertTrue(self.read(self.a, 'mentions', targets=[line, REMOTE], scope=dict(room_id=room))['items'])
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'mentions', q, '')
        self.reject('not_found', self.c, 'mentions', dict(q, scope=dict(room_id=room)), '')
        self.assertEqual(len(self.read(self.a, 'unread', room_id=room)['items']), 1)
        poll = self.call(self.a, 'open-poll', dict(room_id=room, title='vote', body=REMOTE, rule='survey', duration_seconds=30))
        self.call(self.b, 'poll-vote', dict(poll_id=poll['poll_id'], choice='yes', share_with_group=True, body=REMOTE))

        def kinds():
            return [h['kind'] for h in self.read(self.a, 'mentions', targets=[REMOTE], scope=dict(room_id=room))['items']]

        self.assertEqual(kinds(), ['poll', 'message'])
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.assertEqual(kinds(), ['vote', 'poll', 'message'])

    def test_space_history_and_private_manuscript(self):
        space = self.call(self.a, 'create-space', dict(title='Studio'))['space_id']
        scope = dict(space_id=space)
        issue = self.call(self.a, 'post-issue', dict(scope, title='old', body=REMOTE))
        target = address('I', issue, 'issue_id')
        self.call(self.a, 'send', dict(scope, version=1, body=target + REMOTE))
        self.call(self.a, 'write-draft', dict(scope, body=REMOTE, share_with_future=True, space_access='none'))
        q = dict(targets=[REMOTE], scope=scope)
        self.assertFalse(self.read(self.a, 'mentions', targets=[REMOTE], scope='guild')['items'])
        self.assertEqual([i['kind'] for i in self.read(self.a, 'mentions', **q)['items']], ['draft', 'message', 'issue'])
        self.reject('not_found', self.b, 'mentions', q, '')
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(scope, member_id=peer))
        self.call(self.b, 'enter-space', scope)
        self.assertEqual([i['kind'] for i in self.read(self.b, 'mentions', **q)['items']], ['issue'])
        letter = self.call(self.a, 'send', dict(scope, version=2, body=target), 'later')
        hit, = self.read(self.b, 'mentions', targets=[target])['items']
        self.assertEqual(hit['source'], address('M', letter, 'message_id'))
        self.assertEqual(self.read(self.b, 'mentions', targets=[hit['source']])['scope'], address('S', issue | scope, 'space_id'))
        self.call(self.b, 'leave-space', dict(scope, version=2))
        self.reject('not_found', self.b, 'mentions', q, '')

    def test_detached_note_does_not_invent_an_offset_or_restore_a_hidden_locator(self):
        a = self.call(self.a, 'publish-article', dict(body='old', share_with_guild=True))
        b = self.call(self.b, 'publish-article', dict(body='new', share_with_guild=True))
        target = address('D', a, 'article_id')
        first = target[:-1] + ':1}'
        with store.connect(self.path) as db:
            # Seed a legacy detached note before enforcing today's append-only text guards.
            db.execute('DROP TRIGGER temp.immutable_refs_INSERT')
            db.execute('INSERT INTO object_addresses VALUES (1,?,?,?,?)', ('D', *(int(a[k], 16) for k in ('node_id', 'guild_id', 'article_id'))))
            db.execute('INSERT INTO original_references(event_id,address_id,paragraph,note_number) VALUES (?,1,1,3)', (int(b['article_id'], 16),))
            db.commit()
        hit, = self.read(self.a, 'mentions', targets=[first])['items']
        self.assertEqual(hit['places'], [dict(at=hit['source'], target=first, note_number=3)])
        # Simulate an old catalogue where the target had already been taken down.
        with store.connect(self.path) as db:
            db.execute('DELETE FROM articles WHERE article_id=?', (int(a['article_id'], 16),))
            db.commit()
        self.assertFalse(self.read(self.a, 'mentions', targets=[first])['items'])
        hit, = self.read(self.a, 'mentions', targets=[target])['items']
        self.assertEqual(hit['places'][0]['target'], target)
