"""A new use is neither a copy nor a grant on the source."""
import sqlite3
from unittest.mock import patch

from yonder import audit, originals, service, store
from .guild import GuildTest
from .test_mentions import REMOTE, address


class Originals(GuildTest):
    personal = 10
    def test_private_history_across_audiences_and_delivery(self):
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        text = '青豆' * 100_000 + REMOTE
        letter = self.call(self.a, 'send', dict(member_id=peer, body=text))['message_id']
        article = self.call(self.a, 'publish-article', dict(share_with_guild=True, original_id=letter))['article_id']
        space = self.call(self.a, 'create-space')['space_id']
        post = dict(space_id=space, original_id=article)
        signature = self.call(self.a, 'make-promise', post)['promise_id']
        submit = dict(promise_id=signature, original_id=signature)
        with patch.object(originals, 'wire_chunks', side_effect=AssertionError('already signed')):
            delivery = self.call(self.a, 'fulfil-promise', submit)
        done = delivery['event_id']
        last = self.call(self.a, 'send', dict(describe='self', original_id=done), 'bio')['event_id']
        for action, args, field in [('make-promise', post, 'statement'), ('fulfil-promise', submit, 'body')]:
            self.reject('invalid_fields', self.a, action, args | {field: text}, 'both')
            self.reject('invalid_fields', self.a, action, {k: v for k, v in args.items() if k != 'original_id'}, 'neither')
            self.reject('idempotency_conflict', self.a, action, args | dict(original_id=letter))
        with patch.object(originals, 'INLINE_BYTES', 1):
            for field in ('statement', 'delivery'):
                action, args = 'promise', dict(promise_id=signature)
                handle = self.read(self.a, action, **args)[field]['source']
                stream = service.invoke(self.path, self.a, action, args, source=handle, clock=lambda: self.now)
                self.assertEqual(b''.join(stream.chunks(self.path)), text.encode())
                self.reject('not_found', self.b, action, args, '')
        history = self.read(self.a, 'uses', event_id=signature)['items']
        self.assertEqual([(x['kind'], x['event_id']) for x in history], [
            ('description', last), ('delivery', done), ('signature', signature),
            ('article', article), ('message', letter)])
        self.assertEqual(history[1]['record_id'], signature)
        for actor in (self.b, self.c):
            for event in (last, article):
                self.assertEqual([x['event_id'] for x in self.read(actor, 'uses', event_id=event)['items']],
                                 [last, article, letter] if actor == self.b else [last, article])
            for event in (signature, self.seed) if actor == self.b else (signature, letter, self.seed):
                self.reject('not_found', actor, 'uses', dict(event_id=event), '')
        self.call(self.a, 'leave-space', dict(space_id=space, grant_id=space))
        self.assertEqual(self.call(self.a, 'fulfil-promise', submit), delivery)
        for event in (signature, done):
            self.assertEqual(self.read(self.a, 'uses', event_id=event)['items'], history)
            self.assertEqual(self.read(self.a, 'original', event_id=event)['body']['size'], len(text.encode()))
        page = self.read(self.a, 'uses', event_id=last, page_size=2)
        self.assertEqual([x['event_id'] for x in page['items']], [last, done])
        page = self.read(self.a, 'uses', event_id=article, before=page['next_before'])
        self.assertEqual([x['event_id'] for x in page['items']], [signature, article, letter])
        self.assertIsNone(page['next_before'])
        self.assert_ledger(1000)
        with store.connect(self.path) as db:
            db.execute('BEGIN')
            db.execute('DROP TRIGGER immutable_events_update')
            db.execute("UPDATE events SET result=json_set(result,'$.text_digest','wrong') WHERE id=?", (int(done, 16),))
            with self.assertRaisesRegex(audit.AuditError, 'signed original'):
                audit.verify(db)

    def test_public_room_and_responses_use_identity_not_equality(self):
        letter = self.call(self.a, 'send', dict(public=True, body='同意'))['message_id']
        space = self.call(self.a, 'create-space')['space_id']
        invitation = dict(space_id=space, invite_responses_seconds=60, original_id=letter)
        message = self.call(self.a, 'send', invitation, 'invite')['message_id']
        answer = dict(message_id=message, share_with_space=True, original_id=message)
        self.reject('invalid_fields', self.a, 'respond', answer | dict(body='also'))
        reason = self.call(self.a, 'respond', answer)['event_id']
        self.assertEqual(self.read(self.a, 'receipt', event_id=reason)['body'], '同意')
        first = self.call(self.a, 'make-promise', dict(original_id=reason), 'first')['promise_id']
        second = self.call(self.a, 'make-promise', dict(statement='同意'), 'new')['promise_id']
        self.call(self.b, 'make-promise', dict(statement='同意'))
        self.assertEqual([x['event_id'] for x in self.read(self.a, 'uses', event_id=reason)['items']],
                         [first, reason, message, letter])
        self.assertEqual([x['event_id'] for x in self.read(self.a, 'uses', event_id=second)['items']], [second])
        self.call(self.a, 'leave-space', dict(space_id=space, grant_id=space))
        self.assertEqual([x['event_id'] for x in self.read(self.a, 'uses', event_id=first)['items']], [first, reason, message, letter])
        self.assertEqual(self.read(self.a, 'receipt', event_id=reason)['body'], '同意')
        self.call(self.a, 'make-promise', dict(original_id=reason))

    def test_one_text_distinct_audiences_and_stable_editions(self):
        peer = self.read(self.b, 'me')['member_id']
        self.call(self.c, 'join', self.invitation())
        text = '岸' * (100_000 // 3) + REMOTE + '\r\n\r\n守约。\n'
        letter = self.call(self.a, 'send', dict(member_id=peer, body=text))
        mid = letter['message_id']
        scope = dict(space_id=self.call(self.a, 'create-space', dict(title='room'))['space_id'])
        draft = self.call(self.a, 'write-draft', dict(scope, original_id=mid, space_access=['read']))
        signature = dict(scope, original_id=draft['draft_id'])
        signed = self.call(self.a, 'make-promise', signature)
        promise = dict(promise_id=signed['promise_id'])
        self.assertFalse(self.read(self.c, 'search', keyword='守约')['items'])
        self.assertEqual(self.call(self.a, 'make-promise', signature), signed)
        self.reject('idempotency_conflict', self.a, 'make-promise', dict(scope, original_id=mid))
        with patch.object(originals, 'paragraphs', side_effect=AssertionError('already indexed')):
            book = self.call(self.a, 'publish-article', dict(original_id=mid, share_with_guild=True))
        article = dict(article_id=book['article_id'])
        page = self.read(self.c, 'article', **article, paragraph=2)
        self.assertEqual(page['body'], '守约。')
        self.assertEqual(page['draft_sources'], [])
        self.assertNotIn(mid, str(page))
        self.assertEqual(self.read(self.c, 'search', keyword='守约')['items'][0]['matched_paragraph'], 2)
        self.reject('not_found', self.c, 'message', dict(message_id=mid), '')
        self.reject('not_found', self.b, 'promise', promise, '')
        self.call(self.a, 'publish-article', dict(body='new words', share_with_guild=True,
                  relations=[dict(source_article_id=book['article_id'], relation='revision')]), 'edit')
        with patch.object(originals, 'INLINE_BYTES', 1):
            for actor, action, query, field in [(self.a, 'promise', promise, 'statement'),
                                                 (self.c, 'article', article, 'body'),
                                                 (self.b, 'message', dict(message_id=mid), 'body')]:
                handle = self.read(actor, action, **query)[field]['source']
                source = service.invoke(self.path, actor, action, query, source=handle, clock=lambda: self.now)
                self.assertEqual(b''.join(source.chunks(self.path)), text.encode())
                if action == 'message':
                    with self.assertRaises(store.Problem):
                        service.invoke(self.path, self.c, 'article', article, source=handle, clock=lambda: self.now)
        with store.connect(self.path) as db:
            root = int(mid, 16)
            self.assertEqual(db.execute('SELECT count(*) FROM expressions WHERE root_id=? AND source_id IS NOT NULL', (root,)).fetchone()[0], 3)
            self.assertFalse(db.execute('SELECT 1 FROM expressions JOIN originals USING(event_id) WHERE source_id IS NOT NULL').fetchone())
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute('DELETE FROM originals WHERE event_id=?', (root,))
        self.assert_ledger(1000)

    def test_other_writers_and_private_references(self):
        dest = dict(member_id=self.read(self.b, 'me')['member_id'])
        first = self.call(self.a, 'send', dict(dest, body='private'))
        private = address('M', first, 'message_id')
        second = self.call(self.a, 'send', dict(dest, body=private), 'reply')
        source = dict(original_id=second['message_id'])
        work = self.call(self.a, 'make-promise', dict(statement='work'), 'work')
        for action, fields in [('make-promise', {}), ('publish-article', dict(share_with_guild=True)),
                               ('fulfil-promise', dict(promise_id=work['promise_id'])),
                               ('send', dict(public=True))]:
            self.reject('not_found', self.b, action, source | fields, 'other')
            self.call(self.a, action, source | fields, 'wider:' + action)
        again = self.call(self.a, 'send', source | dest, 'same')
        self.assertEqual(self.read(self.b, 'message', message_id=again['message_id'])['body'], private)
        self.reject('invalid_fields', self.a, 'make-promise', dict(source, statement='another'))
        self.reject('invalid_fields', self.a, 'publish-article', dict(source, share_with_guild=True, body='another'))
