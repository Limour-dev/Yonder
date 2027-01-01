"""One body, explicit objects, across reads, storage and signed editions."""
import sqlite3
from unittest.mock import patch

from .guild import GuildTest
from yonder import originals, parameters, service, store


FOREIGN = '\0{D:0000000000000001:0000000000000002:0000000000000003}'


class References(GuildTest):
    def test_one_blob_for_dense_unicode_references_and_one_signature(self):
        body = '灯笼🪷' + (FOREIGN + '潮') * 16000 + '\n\n世界'
        receipt = self.call(self.a, 'send', dict(public=True, body=body))
        query = dict(message_id=receipt['event_id'])
        with store.connect(self.path) as db:
            row, = db.execute('SELECT content FROM originals WHERE event_id=?', (int(receipt['event_id'], 16),))
            self.assertEqual(row[0].decode(), body.replace(FOREIGN, '\ufffc'))
        handle = self.read(self.b, 'message', **query)['body']['source']
        source = service.invoke(self.path, self.b, 'message', query, source=handle, clock=lambda: self.now)
        self.assertEqual(b''.join(source.chunks(self.path)), body.encode())
        self.assertEqual(self.read(self.b, 'message', paragraph=2, **query)['body'], '世界')
        signature = self.call(self.a, 'make-promise', dict(original_id=receipt['event_id']))
        self.call(self.a, 'fulfil-promise', dict(promise_id=signature['promise_id'], original_id=signature['event_id']))
        self.assert_ledger(1000)

    def test_space_mentions_keep_the_original_audience(self):
        space = self.call(self.a, 'create-space', dict(title='Studio'))['space_id']
        audience = dict(space_id=space, version=1)
        promise = self.call(self.a, 'make-promise', dict(space_id=space, statement='private'))
        letter = self.call(self.a, 'send', dict(audience, body='first\n\n- second'), 'first')
        mid = letter['message_id']
        origin = f"{letter['node_id']}:{letter['guild_id']}"
        body = f"\0{{V:{origin}:{promise['promise_id']}}} \0{{M:{origin}:{mid}:I1}} \0{{M:{origin}:{mid}:L3}}"
        note = self.call(self.a, 'send', dict(audience, body=body), 'note')
        self.assertEqual(self.read(self.a, 'space-message', space_id=space, message_id=note['message_id'])['body'], body)
        self.assertEqual(self.read(self.a, 'space-message', space_id=space, message_id=mid, paragraph=2)['body'], '- second')
        other = self.call(self.a, 'create-space', dict(title='Elsewhere'), 'other')['space_id']
        opened = self.read(self.a, 'message', message_id=mid, paragraph=2)
        self.assertEqual((opened['space_id'], opened['body']), (space, '- second'))
        self.reject('not_found', self.b, 'message', dict(message_id=mid), '')
        self.reject('not_found', self.a, 'space-message', dict(message_id=mid, space_id=other), '')
        for ref in body.split():
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=ref))
            self.reject('invalid_reference', self.a, 'send', dict(audience, space_id=other, body=ref), 'cross')

    def test_text_and_objects_are_distinct(self):
        body = '见' + FOREIGN + '\ufffc' + FOREIGN[1:] + FOREIGN
        sent = self.call(self.a, 'send', dict(public=True, body=body))
        mid = sent['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], body)
        self.reject('idempotency_conflict', self.a, 'send', dict(public=True, body=body.replace(FOREIGN, '\ufffc')))
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT offset,kind,node_id,guild_id,object_id FROM mentions ORDER BY offset'))),
                             [(3, 'D', 1, 2, 3), (63, 'D', 1, 2, 3)])
            self.assertEqual(db.execute('SELECT count(*) FROM object_addresses').fetchone()[0], 1)
            raw = db.execute('SELECT content FROM originals WHERE event_id=?', (int(mid, 16),)).fetchone()[0]
            self.assertEqual(raw.decode(), body.replace(FOREIGN, '\ufffc'))
        for invalid in (FOREIGN[:-1], FOREIGN.replace('D:', 'M:'), FOREIGN.replace('3}', '0}'), '\0'):
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=invalid), 'bad')

    def test_message_locators_are_not_interchangeable_or_portable_between_rooms(self):
        peer = self.read(self.b, 'me')['member_id']
        room = self.circle(self.a, 'fieldwork', peer)['room_id']
        original = self.call(self.a, 'send', dict(room_id=room, body='first\n\n- last'))
        address = '\0{M:%s:%s:%s' % (original['node_id'], original['guild_id'], original['message_id'])
        line, item = address + ':L3}', address + ':I1}'
        self.call(self.b, 'send', dict(room_id=room, body=line))
        for keyword in (address + '}', line):
            hit, = self.read(self.a, 'messages', room_id=room, keyword=keyword)['items']
            self.assertEqual(hit['body'], line)
        self.assertFalse(self.read(self.a, 'messages', room_id=room, keyword=item)['items'])
        self.reject('invalid_reference', self.a, 'send', dict(member_id=peer, body=line), 'different-room')
        for suffix in ('L3-1', 'I0', 'I1-2', 'L00', 'L1-'):
            self.reject('invalid_reference', self.b, 'send', dict(room_id=room, body=address + ':' + suffix + '}'), 'bad')

    def test_search_compares_world_addresses_in_windows(self):
        other = FOREIGN.replace('2:', '4:')
        body = '前' + other * 400 + '\ufffc' + FOREIGN + other
        mid = self.call(self.a, 'send', dict(public=True, body=body))['message_id']
        with store.connect(self.path, readonly=True) as db:
            queries = []
            db.set_trace_callback(queries.append)
            self.assertEqual(originals.find(db, int(mid, 16), FOREIGN), 402)
            self.assertLessEqual(sum('FROM mentions' in sql for sql in queries), 1)
            self.assertEqual(originals.find(db, int(mid, 16), '\ufffc'), 401)
            self.assertEqual(originals.find(db, int(mid, 16), other + '\ufffc' + FOREIGN), 400)
            self.assertEqual(originals.find(db, int(mid, 16), other + FOREIGN), -1)
            self.assertEqual(originals.find(db, int(mid, 16), FOREIGN[1:]), -1)

    def test_paragraph_is_part_of_the_reference_not_the_address(self):
        third, eighth = [FOREIGN[:-1] + f':{n}}}' for n in (3, 8)]
        text = '🏮' + third + eighth + FOREIGN + third
        article = dict(title='Harbor', body='Notes\n\n' + text, share_with_guild=True)
        ref = self.call(self.a, 'publish-article', article)['article_id']
        self.assertEqual(self.read(self.b, 'article', article_id=ref, paragraph=2)['body'], text)
        with store.connect(self.path) as db:
            self.assertEqual(list(map(tuple, db.execute('SELECT offset,paragraph FROM mentions ORDER BY offset'))),
                             [(11, 3), (14, 8), (17, None), (20, 3)])
            self.assertEqual(db.execute('SELECT count(*) FROM object_addresses').fetchone()[0], 1)
        for keyword in (third, FOREIGN + eighth, '🏮' + FOREIGN, third + FOREIGN + FOREIGN + third):
            hit, = self.read(self.b, 'search', keyword=keyword)['items']
            self.assertEqual(hit['matched_paragraph'], 2)
        for keyword in (third + third, '🏮' + eighth, eighth + third, third.replace(':3}', ':30}')):
            self.assertFalse(self.read(self.b, 'search', keyword=keyword)['items'])

    def test_download_selects_the_visible_paragraph_not_its_event(self):
        # Split the compact object marker across I/O buffers, not the expanded wire frame.
        prefix = 'x' * (65536 - 8) + '\r\n\r\n'
        paragraph = '海' + FOREIGN + '\ufffc🧭'
        body = prefix + paragraph + '\n\n' + FOREIGN
        article = self.call(self.a, 'publish-article', dict(body=body, share_with_guild=True))
        query = dict(article_id=article['article_id'], paragraph=2)
        self.assertEqual(self.read(self.b, 'article', **query)['body'], paragraph)
        raw = paragraph.encode()
        with patch.object(originals, 'INLINE_BYTES', len(raw) - 1):
            ref = self.read(self.b, 'article', **query)['body']
        self.assertEqual(ref['size'], len(raw))

        def download(data):
            return service.invoke(self.path, self.b, 'article', data, source=ref['source'], clock=lambda: self.now)

        with patch.object(parameters, 'STREAM_CHUNK_BYTES', 5):
            self.assertEqual(b''.join(download(query).chunks(self.path)), raw)
        for other in (dict(query, paragraph=3), dict(article_id=query['article_id'])):
            with self.assertRaises(store.Problem) as failure:
                download(other)
            self.assertEqual(failure.exception.code, 'not_found')

    def test_keyword_checks_follow_authentication_even_on_empty_pages(self):
        for action in ('search', 'messages', 'people', 'drafts'):
            with self.subTest(action=action):
                self.reject('invalid_reference', self.a, action, dict(keyword=FOREIGN[:-1]), '')
        self.reject('unauthorized', self.c, 'search', dict(keyword=FOREIGN[:-1]), '')

    def test_conflicting_retry_precedes_new_body_checks(self):
        article = dict(body='first', share_with_guild=True)
        self.call(self.a, 'publish-article', article)
        changed = dict(article, body=FOREIGN[:-1])
        self.reject('idempotency_conflict', self.a, 'publish-article', changed)
        self.reject('invalid_reference', self.a, 'publish-article', changed, 'new')

    def test_signature_checks_precede_resolving_the_work(self):
        member = self.read(self.a, 'me')['member_id']
        backing = dict(work_id=member, recipient_id=member, amount_g=1, duration_seconds=300, reviewer_ids=[member])
        for action, terms in (('make-promise', {}), ('back-promise', backing)):
            with self.subTest(action=action):
                self.reject('invalid_reference', self.a, action, dict(terms, statement=FOREIGN[:-1]))

    def test_validate_expression_not_destination(self):
        for invalid in ('0', '03', '-1', '1-3', '9' * 5000, '1000000000000001', '４', ''):
            body = FOREIGN[:-1] + ':' + invalid + '}'
            self.reject('invalid_reference', self.a, 'send', dict(public=True, body=body))
        for kind in ('V', 'F', 'U', 'P', 'C'):
            body = FOREIGN.replace('D:', kind + ':')[:-1] + ':2}'
            self.reject('invalid_reference', self.a, 'search', dict(keyword=body))
        article = dict(title='old', body='first', share_with_guild=True)
        old = self.call(self.a, 'publish-article', article)
        ref = dict(article_id=old['article_id'])
        self.call(self.b, 'watch-article', ref)
        place = '\0{D:%s:%s:%s:7}' % (old['node_id'], old['guild_id'], old['article_id'])
        self.call(self.a, 'publish-article', dict(article, body=place), 'mention')
        self.assertFalse(self.read(self.b, 'revision-updates')['items'])
        self.reject('invalid_paragraph', self.b, 'article', dict(ref, paragraph=7))
        self.call(self.b, 'unwatch-article', ref)
        self.call(self.b, 'publish-article', dict(article, body=place), 'late')
        self.assertEqual(self.read(self.b, 'article', **ref)['body'], article['body'])
        page = self.read(self.a, 'search', keyword=place, page_size=1)
        self.assertTrue(page['next_before'])
        self.assertEqual(self.read(self.a, 'search', keyword=place, before=page['next_before'])['items'][0]['excerpt'], place)

    def test_signed_references_are_immutable(self):
        statement = FOREIGN + '见' + FOREIGN
        receipt = self.call(self.a, 'make-promise', dict(statement=statement))
        self.assertEqual(self.read(self.b, 'promise', promise_id=receipt['promise_id'])['statement'], statement)
        with store.connect(self.path) as db, self.assertRaises(sqlite3.IntegrityError):
            db.execute('DELETE FROM original_references WHERE event_id=?', (int(receipt['promise_id'], 16),))
