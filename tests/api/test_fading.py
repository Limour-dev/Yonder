"""Time passes without a scanner. Only synthetic guilds run the eraser."""
import sqlite3
from unittest.mock import patch
from yonder import audit, guest_library, originals, questions, service, store
from yonder.common import DAY_MS, encode, epoch_ms, hex_id
from .guild import GuildTest
from .queries import ask
from .test_mentions import REMOTE, address


class Fading(GuildTest):
    def setUp(self):
        super().setUp()
        self.now = epoch_ms(self.now) + 357
        self.peer = self.read(self.b, 'me')['member_id']

    def clock(self):
        return self.now

    def step(self):
        return originals.reclaim(self.path, clock=self.clock, budget=1)

    def drain(self):
        for _ in range(100):
            if not self.step():
                break
        self.assertFalse(self.step())
        with store.connect(self.path, readonly=True) as db:
            store.check_database(db)
        self.assert_ledger(1000 + getattr(self, 'claimed', 0))

    def test_recheck_read_grant_between_download_blocks(self):
        space = self.call(self.a, 'create-space')['space_id']
        draft = self.call(self.a, 'write-draft', dict(space_id=space, body='甲' * 100_000,
                                                      space_access='none', share_with_future=True))['draft_id']
        self.call(self.a, 'draft-access', dict(draft_id=draft, read_member_id=self.peer))
        args = dict(draft_id=draft)
        handle = self.read(self.b, 'draft', **args)['body']['source']
        stream = service.invoke(self.path, self.b, 'draft', args, source=handle, clock=self.clock)
        chunks = stream.chunks(self.path)
        self.assertTrue(next(chunks))
        self.call(self.a, 'draft-access', dict(draft_id=draft, revoke_member_id=self.peer), 'revoke')
        with self.assertRaises(store.Problem):
            next(chunks)

    def test_command_address_cannot_keep_private_words_alive(self):
        form = encode(['command', dict(type='dm', values={'正文': '岛上的雾'})]).decode()
        key = hex_id(questions.identity(form))
        self.call(self.a, 'register-question', dict(definitions=[form]))
        self.assertIn('岛上的雾', self.read(self.b, 'question', question_id=key, with_source=True)['source'])
        self.now += 30 * DAY_MS
        self.reject('not_found', self.b, 'question', dict(question_id=key), '')
        self.drain()
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM definitions').fetchone())

    def test_public_registration_and_letter_have_independent_lifetimes(self):
        text = encode(['search', dict(keyword='灯塔词')]).decode()
        key = hex_id(questions.identity(text))
        mid = self.call(self.a, 'send', dict(member_id=self.peer, body='私下寄给你', enclosures=[text]))['message_id']
        self.now += DAY_MS
        receipt = self.call(self.b, 'register-question', dict(definitions=[text]))
        self.assertNotEqual(mid, receipt['event_id'])
        self.now += 29 * DAY_MS
        self.drain()
        self.assertIn('灯塔词', self.read(self.a, 'question', question_id=key, with_source=True)['source'])
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM enclosures').fetchone())
        self.now += DAY_MS
        self.reject('not_found', self.a, 'question', dict(question_id=key), '')
        self.drain()
        with store.connect(self.path, readonly=True) as db:
            self.assertFalse(db.execute('SELECT 1 FROM definitions').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM originals WHERE event_id=?', (int(receipt['event_id'], 16),)).fetchone())

    def test_late_disclosure_holds_only_the_answer_not_its_public_source(self):
        first = self.call(self.a, 'send', dict(public=True, body='我愿意' + REMOTE))
        room = self.circle(self.a, '读书', self.peer)['room_id']
        opening = self.call(self.a, 'send', dict(room_id=room, body='一起吗？', invite_responses_seconds=45 * 86400), 'ask')
        self.now += 29 * DAY_MS
        reply = self.call(self.a, 'respond', dict(message_id=opening['message_id'], share_with_group=True,
                                                  original_id=first['message_id']))
        self.assertEqual(reply['original_expires_at'], self.read(self.a, 'original-life', use_id=first['event_id'])['expires_at'])
        self.now += 2 * DAY_MS
        self.drain()
        self.assertEqual(self.read(self.b, 'message', message_id=first['event_id'])['body'], {'faded': True})
        self.reject('not_found', self.b, 'original-life', dict(use_id=reply['event_id']), '')
        self.now += 14 * DAY_MS
        self.assertEqual(self.read(self.b, 'receipt', event_id=reply['event_id'])['body'], '我愿意' + REMOTE)
        self.now += 30 * DAY_MS
        self.drain()
        self.assertEqual(self.read(self.b, 'receipt', event_id=reply['event_id'])['body'], {'faded': True})

    def test_first_disclosure_gives_new_words_their_reading_time(self):
        room = self.circle(self.a, '远方', self.peer)['room_id']
        invitation = self.call(self.a, 'send', dict(room_id=room, body='何时？', invite_responses_seconds=60 * 86400))
        response = self.call(self.b, 'respond', dict(message_id=invitation['message_id'], share_with_group=True, body='今夜'))
        self.now += 60 * DAY_MS
        self.drain()
        use = response['event_id']
        self.assertEqual(self.read(self.a, 'receipt', event_id=use)['body'], '今夜')
        life = self.read(self.b, 'original-life', use_id=use)
        self.assertEqual(epoch_ms(life['expires_at']), self.now + 30 * DAY_MS)
        self.assertEqual(life['cost_g'], 1)
        again = self.call(self.b, 'make-promise', dict(original_id=use))
        self.assertEqual(again['original_expires_at'], life['expires_at'])
        self.now += 30 * DAY_MS
        self.drain()

    def test_a_parcel_uses_its_own_envelope(self):
        first = self.call(self.a, 'send', dict(public=True, body='取件'))
        data = dict(member_id=self.peer, original_id=first['event_id'], object_ids=[self.seed])
        parcel = self.call(self.a, 'send', data, 'parcel')
        self.assertEqual(self.call(self.a, 'send', data, 'parcel'), parcel)
        self.assert_ledger(1000)
        self.now += 31 * DAY_MS
        self.drain()
        self.call(self.b, 'take-object', dict(object_id=self.seed, message_id=parcel['message_id']))
        self.assert_ledger(1000)

    def test_one_birth_many_audiences_and_a_new_inscription(self):
        text = '夏日' + REMOTE + '\n\n' + '岸' * 100_000
        mid = self.call(self.a, 'send', dict(member_id=self.peer, body=text))['message_id']
        self.now += 29 * DAY_MS
        self.assertEqual(self.read(self.b, 'message', message_id=mid, paragraph=1)['body'], '夏日' + REMOTE)
        space = self.call(self.a, 'create-space')['space_id']
        draft = self.call(self.a, 'write-draft', dict(original_id=mid, space_id=space, share_with_future=True))['draft_id']
        article = self.call(self.a, 'publish-article', dict(original_id=draft, share_with_guild=True))['article_id']
        self.call(self.a, 'send', dict(describe='self', original_id=article), 'profile')
        public = dict(scope='guild', targets=[REMOTE])
        self.assertTrue(self.read(self.b, 'mentions', **public)['items'])
        new = self.call(self.a, 'send', dict(member_id=self.peer, body=text), 'new')['message_id']
        self.now += DAY_MS - 1
        args = dict(article_id=article)
        handle = self.read(self.b, 'article', **args)['body']['source']
        stream = service.invoke(self.path, self.b, 'article', args, source=handle, clock=self.clock)
        chunks = stream.chunks(self.path)
        self.assertTrue(next(chunks))
        self.assertFalse(self.step())
        self.now += 1
        with self.assertRaises(store.Problem):
            next(chunks)
        with self.assertRaises(store.Problem):
            service.invoke(self.path, self.b, 'article', args, source=handle, clock=self.clock)
        self.reject('not_found', self.a, 'send', dict(original_id=article, public=True), 'late')
        for action, query in [('article', args), ('draft', dict(draft_id=draft)), ('message', dict(message_id=mid))]:
            self.assertEqual(self.read(self.a, action, **query)['body'], {'faded': True})
        self.assertEqual(self.read(self.b, 'article', **args, paragraph=2)['body'], {'faded': True})
        self.assertFalse(self.read(self.b, 'mentions', **public)['items'])
        for action in ('people', 'search'):
            self.assertFalse(self.read(self.b, action, keyword='夏日')['items'])
        self.assertEqual([m['message_id'] for m in self.read(self.a, 'messages', member_id=self.peer,
                         keyword='夏日', preview=True)['items']], [new])
        self.assertEqual(self.read(self.a, 'messages', member_id=self.peer, preview=True)['items'][1]['body'], {'faded': True})
        self.assertTrue(self.step())
        with store.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM originals WHERE event_id=?', (int(mid, 16),)).fetchone()[0], 1)
        self.drain()
        for action, query in [('article', args), ('draft', dict(draft_id=draft))]:
            page = self.read(self.a, action, **query, paragraph=2)
            self.assertEqual(page['body'], {'faded': True})
            self.assertEqual(page['paragraph_count'], 0)
        with store.connect(self.path) as db:
            self.assertFalse(db.execute('SELECT 1 FROM originals WHERE event_id=?', (int(mid, 16),)).fetchone())
            self.assertEqual(originals.root(db, int(article, 16)), int(mid, 16))
        later = self.call(self.a, 'send', dict(public=True, body='秋分'), 'later')
        self.assertNotEqual(later['message_id'], mid)
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], {'faded': True})
        self.assertIn('source', self.read(self.b, 'message', message_id=new)['body'])

    def test_missing_birth_is_neither_a_publication_right_nor_custody_evidence(self):
        letter = self.call(self.a, 'send', dict(member_id=self.peer, body='原文' + REMOTE, object_ids=[self.seed]))
        mid = letter['message_id']
        self.assert_ledger(1000)
        with store.connect(self.path) as db:
            db.setconfig(sqlite3.SQLITE_DBCONFIG_ENABLE_TRIGGER, False)
            db.execute('PRAGMA foreign_keys=OFF')  # Simulate storage corruption, bypassing both guards.
            db.execute('DELETE FROM original_lives WHERE root_id=?', (int(mid, 16),))
            db.commit()
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], {'faded': True})
        self.reject('not_found', self.a, 'original-life', dict(use_id=mid), '')
        self.reject('not_found', self.a, 'make-eternal', dict(use_id=mid, cost_g=1))
        self.reject('not_found', self.a, 'make-promise', dict(original_id=mid))
        with store.connect(self.path, readonly=True) as db:
            db.execute('BEGIN')
            self.assertIsNotNone(db.execute('PRAGMA foreign_key_check').fetchone())
            with self.assertRaisesRegex(audit.AuditError, 'mail'):
                audit.verify(db)

    def test_interrupted_cleanup_rolls_back_the_whole_turn(self):
        mid = self.call(self.a, 'send', dict(public=True, body='一封信' + REMOTE))['message_id']
        self.now += 30 * DAY_MS
        with store.connect(self.path) as db:
            db.execute('''CREATE TEMP TRIGGER interrupt_cleanup BEFORE DELETE ON main.originals
                          BEGIN SELECT RAISE(ABORT, 'power loss'); END''')
            with patch.object(originals, 'connect', return_value=db):
                with self.assertRaisesRegex(sqlite3.IntegrityError, 'power loss'):
                    originals.reclaim(self.path, clock=self.clock)
        with store.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT state FROM original_lives').fetchone()[0], 'waiting')
            self.assertTrue(db.execute('SELECT 1 FROM original_references').fetchone())
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], {'faded': True})
        self.drain()

    def test_authority_survives_but_prose_does_not(self):
        self.call(self.c, 'join', self.invitation())
        method = encode(['search', {'keyword': 'private phrase'}]).decode()
        key = dict(question_id=hex_id(questions.identity(method)))
        target = address('Q', self.read(self.b, 'me') | key, 'question_id')
        sent = self.call(self.a, 'send', dict(member_id=self.peer, body='交给你' + target, object_ids=[self.seed],
                                              enclosures=[method]))
        self.assertTrue(self.read(self.b, 'question', **key)['enclosed'])
        with store.connect(self.path, readonly=True) as db:
            self.assertNotIn('private phrase', db.execute('SELECT header FROM deliveries WHERE header IS NOT NULL').fetchone()[0])
        self.assert_ledger(1000)
        envelope = dict(message_id=sent['message_id'])
        self.now += 31 * DAY_MS
        for _ in range(2):
            self.reject('not_found', self.b, 'question', key, '')
            self.reject('not_found', self.c, 'message', envelope, '')
            self.reject('not_found', self.c, 'message', dict(message_id='7fffffffffffffff'), '')
            item = self.read(self.b, 'message', **envelope)
            self.assertEqual(item['body'], {'faded': True})
            self.assertEqual(item['attachments'][0]['object_id'], self.seed)
            if self.step():
                self.assert_ledger(1000)
            self.drain()
        with store.connect(self.path, readonly=True) as db:
            self.assertNotIn('private phrase', db.execute('SELECT header FROM deliveries WHERE header IS NOT NULL').fetchone()[0])
            self.assertFalse(db.execute('SELECT 1 FROM enclosures').fetchone())
        self.call(self.b, 'take-object', dict(object_id=self.seed, **envelope))
        self.assertGreater(self.read(self.b, 'object', object_id=self.seed)['held']['available_g'], 0)
        self.assert_ledger(1000)

    def test_parcel_and_escrow_cross_the_same_deadline(self):
        self.now += DAY_MS
        self.call(self.a, 'claim-ubi', dict(amount_g=5))
        self.claimed = 5
        note = self.call(self.a, 'send', dict(member_id=self.peer, object_ids=[self.seed], body='随信寄来'))
        chat = self.call(self.b, 'send', dict(room_id=note['room_id'], body='收到'))
        work = self.call(self.b, 'make-promise', dict(statement='画一幅地图'))['promise_id']
        backing = self.call(self.a, 'back-promise', dict(work_id=work, recipient_id=self.peer, amount_g=5,
                            reviewer_ids=[self.read(self.a, 'me')['member_id']], statement='亲自验收',
                            duration_seconds=40 * 86400))['promise_id']
        self.now += 30 * DAY_MS
        self.drain()
        for letter in (chat, note):
            self.assertEqual(self.read(self.b, 'message', message_id=letter['message_id'])['body'], {'faded': True})
        self.assertEqual(self.read(self.a, 'wallet')['escrow_g'], 5)
        self.assertEqual(self.read(self.b, 'promise', promise_id=backing)['statement'], {'faded': True})
        self.call(self.b, 'take-object', dict(message_id=note['message_id'], object_id=self.seed))
        sent = self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='地图'))
        self.call(self.a, 'confirm-delivery', dict(delivery_id=sent['event_id'], promise_ids=[backing]))
        self.assertEqual(self.read(self.b, 'wallet')['available_g'], 5)
        self.assert_ledger(1005)

    def test_preserve_the_signature_not_the_publication(self):
        text = '等雨停了' + REMOTE
        mid = self.call(self.a, 'send', dict(public=True, body=text))['message_id']
        space = self.call(self.a, 'create-space')['space_id']
        signed = self.call(self.a, 'make-promise', dict(space_id=space, original_id=mid))['promise_id']
        self.now += 40 * DAY_MS
        self.drain()
        self.assertFalse(self.read(self.b, 'messages', keyword='雨')['items'])
        self.assertFalse(self.read(self.b, 'mentions', scope='guild', targets=[REMOTE])['items'])
        self.assertEqual(self.read(self.a, 'promise', promise_id=signed)['statement'], {'faded': True})
        self.reject('not_found', self.b, 'promise', dict(promise_id=signed), '')
        self.reject('not_found', self.a, 'send', dict(public=True, original_id=signed), 'reuse')
        self.call(self.a, 'fulfil-promise', dict(promise_id=signed, body='雨停了'))
        self.assert_ledger(1000)

    def test_guest_downloads_and_protection_use_the_root(self):
        self.now += DAY_MS
        self.call(self.a, 'claim-ubi', dict(amount_g=1))
        self.claimed = 1
        ids = []
        for key in ('first', 'second'):
            mid = self.call(self.a, 'send', dict(public=True, body='风声'), key)['message_id']
            aid = self.call(self.a, 'publish-article', dict(original_id=mid, share_with_guild=True), f'publish:{key}')['article_id']
            self.call(self.a, 'article-access', dict(article_id=aid, share_with_guests=True), f'guest:{key}')
            ids.append(aid)
        self.call(self.a, 'make-eternal', dict(use_id=aid, cost_g=1))
        policy = dict(clock=self.clock)
        old = guest_library.article(self.path, ids[0], **policy)
        self.now += 30 * DAY_MS
        with self.assertRaises(store.Problem):
            next(old.chunks(self.path))
        self.assertIsNone(guest_library.article(self.path, ids[0], **policy))
        self.drain()
        self.assertEqual([row['article_id'] for row in guest_library.catalogue(self.path, '风', **policy)['items']], ids[1:])
        self.assertEqual(b''.join(guest_library.article(self.path, ids[1], **policy).chunks(self.path)), '风声'.encode())
        page = self.read(self.b, 'article', article_id=ids[1])
        self.assertEqual(page['body'], '风声')


    def test_inline_claims_and_scalar_indexes(self):
        relation = self.call(self.a, 'publish-article', dict(body='称作', share_with_guild=True, roles=[
            dict(name='所指', kind='U'), dict(name='名字', kind='text')]))
        ref = address('U', self.read(self.b, 'me'), 'member_id')
        table = address('D', relation, 'article_id')
        self.call(self.a, 'send', dict(public=True, body=f"{table}（所指：{ref}，名字：'雾'）"))
        key = ask(f'SELECT * FROM bindings WHERE 关系={table}')
        self.assertTrue(self.read(self.b, 'answers', **key)['items'])
        self.now += 30 * DAY_MS
        self.assertFalse(self.read(self.b, 'answers', **key)['items'])
        self.assertFalse(self.read(self.b, 'mentions', targets=[ref])['items'])
        self.reject('not_found', self.b, 'answers', ask(f'SELECT * FROM {table}'))
        self.drain()
        with store.connect(self.path) as db:
            for table in ('claims', 'original_references'):
                self.assertFalse(db.execute(f'SELECT 1 FROM {table}').fetchone())
