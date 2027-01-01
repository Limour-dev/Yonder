"""An invitation is a message. Its independent replies are not chat history."""
import sqlite3
from unittest.mock import patch

from yonder import originals, service, store
from .guild import GuildTest, key_hash
from .test_counts import query, rows
from .test_mentions import address
from .test_questions import search


LAST = '2030-01-02T03:04:34.999+00:00'
CLOSE = '2030-01-02T03:04:35.000+00:00'


class Expressions(GuildTest):
    def setUp(self):
        super().setUp()
        self.peer = self.read(self.b, 'me')['member_id']
        group = self.circle(self.a, 'Library', self.peer)
        self.scope = dict(room_id=group['room_id'])
        self.plan = dict(self.scope, body='你会把书带到哪里？', invite_responses_seconds=30)

    def ask(self, who, sql):
        return rows(self.read(who, 'answers', **query(search('ask', scope=self.scope, sql=sql))))

    def test_world_facts_are_reader_scoped(self):
        def facts(who, sql):
            return rows(self.read(who, 'answers', **query(search('ask', sql=sql))))

        self.assertNotEqual(facts(self.a, 'SELECT 主体 FROM 自身'), facts(self.b, 'SELECT 主体 FROM 自身'))
        self.assertEqual(facts(self.a, 'SELECT 主体 FROM 公会主体'), facts(self.b, 'SELECT 主体 FROM 公会主体'))
        self.assertEqual(facts(self.a, 'SELECT 状态 FROM 我的邀请'), [("'used'",)])
        self.assertFalse(facts(self.b, 'SELECT 状态 FROM 我的邀请'))
        self.assertFalse(set(facts(self.a, 'SELECT 事件 FROM 我的行动')) & set(facts(self.b, 'SELECT 事件 FROM 我的行动')))
        self.assertEqual(facts(self.a, 'SELECT 可用 FROM 自身余额'), [("'0'",)])
        self.assertIn(("'454'",), facts(self.a, 'SELECT 可用 FROM 随身余额'))
        self.assertEqual(facts(self.b, 'SELECT 可用 FROM 随身余额'), [("'0'",)])
        private = self.call(self.a, 'create-space', {})['space_id']
        for sql in ('SELECT 空间,方式 FROM 我的所在', 'SELECT 空间 FROM 可进入', 'SELECT 空间,主体 FROM 在场',
                    'SELECT 外部,空间 FROM 内部', 'SELECT 资源,权利 FROM 我的权利'):
            self.assertIn(private, str(facts(self.a, sql)))
            self.assertNotIn(private, str(facts(self.b, sql)))
        self.assertTrue(facts(self.a, 'SELECT 物品 FROM 我持有'))
        self.assertFalse(facts(self.a, 'SELECT 空间,目标 FROM 陈列'))

    def test_independent_originals_and_reopening(self):
        msg = self.call(self.a, 'send', self.plan)
        key = dict(message_id=msg['message_id'])
        receipt = dict(event_id=msg['event_id'])
        self.assertEqual(self.read(self.b, 'message', **key)['respond_until'], CLOSE)
        submit = dict(key, share_with_group=True)
        self.reject('invalid_fields', self.b, 'respond', submit)
        self.reject('invalid_fields', self.b, 'respond', dict(key, share_with_space=True, body='湖边'))
        count = f"SELECT COUNT(*) AS 人 FROM 回应 WHERE 问题={address('E', msg, 'event_id')}"
        self.now = LAST
        data = dict(submit, body='我愿留下，等最后一封信。')
        answer = self.call(self.b, 'respond', data)
        self.assertEqual(self.ask(self.a, count), [('0',)])
        self.assertEqual(self.read(self.a, 'receipt', **receipt)['items'], [])
        self.reject('not_found', self.a, 'receipt', dict(event_id=answer['event_id']), '')
        self.reject('not_found', self.a, 'uses', dict(event_id=answer['event_id']), '')
        self.call(self.a, 'respond', dict(submit, body='湖边'))
        for reader, text in [(self.a, '湖边'), (self.b, data['body'])]:
            self.assertEqual(self.ask(reader, count), [('1',)])
            page = self.read(reader, 'receipt', **receipt)
            self.assertEqual([item['body'] for item in page['items']], [text])
            self.assertIsNone(page['next_before'])
        # A new credential and a fresh connection still have the same seat and receipt.
        new = key_hash()
        self.call(self.b, 'rotate', dict(credential_id=self.read(self.b, 'me')['credential_id'], new_key_hash=new))
        self.reject('already_responded', new, 'respond', data, 'again')
        self.reject('idempotency_conflict', new, 'respond', dict(data, body='另一封信'))
        self.now = CLOSE
        self.assertEqual(self.call(new, 'respond', data), answer)
        self.assertEqual(self.ask(self.a, count), [('2',)])
        first = self.read(new, 'receipt', **receipt, page_size=1)
        second = self.read(new, 'receipt', **receipt, page_size=1, before=first['next_before'])
        self.assertIsNone(second['next_before'])
        self.assertEqual({x['body'] for x in first['items'] + second['items']}, {data['body'], '湖边'})
        self.assertEqual(self.read(self.a, 'receipt', event_id=answer['event_id'])['member_id'], self.peer)
        self.reject('forbidden', new, 'give-object', dict(object_id=self.seed, member_id=self.read(self.a, 'me')['member_id']))
        with store.connect(self.path) as db:
            self.assertFalse(db.execute('SELECT 1 FROM transfers WHERE event_id IN (SELECT event_id FROM answers_given)').fetchone())
            self.assertFalse(db.execute('SELECT 1 FROM promises').fetchone())
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("DELETE FROM expressions WHERE audience='response'")

    def test_race_silence_and_deadline(self):
        msg = self.call(self.a, 'send', self.plan)
        key = dict(message_id=msg['message_id'], share_with_group=True)
        attempts = self.race(*[(self.b, 'respond', dict(key, body=text), str(i))
                               for i, text in enumerate(('湖边', '山上'))])
        self.assertEqual(attempts.count('already_responded'), 1)
        self.now = CLOSE
        self.reject('response_closed', self.a, 'respond', dict(key, body='海边'))
        item, = self.read(self.a, 'receipt', event_id=msg['message_id'])['items']
        self.assertEqual(item['member_id'], self.peer)

    def test_only_invited_readers_can_respond_and_cite_the_message(self):
        plain = self.call(self.a, 'send', dict(self.scope, body='普通来信'), 'plain')
        self.reject('not_found', self.b, 'respond', dict(message_id=plain['message_id'], share_with_group=True, body='回信'))
        dm = self.call(self.a, 'send', dict(member_id=self.peer, body='私信'), 'dm')
        self.reject('invalid_fields', self.a, 'send', dict(self.plan, room_id=dm['room_id']))
        msg = self.call(self.a, 'send', self.plan)
        target = address('M', msg, 'message_id')
        data = dict(message_id=msg['message_id'], share_with_group=True, body='回信：' + target)
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'respond', data)
        self.reject('invalid_reference', self.b, 'respond', dict(data, body=address('M', dm, 'message_id')))
        answer = self.call(self.b, 'respond', data)
        self.assertFalse(self.read(self.a, 'mentions', targets=[target])['items'])
        self.now = CLOSE
        hit, = self.read(self.a, 'mentions', targets=[target])['items']
        self.assertEqual(hit['source'], address('E', answer, 'event_id'))
        for event in (msg, answer):
            self.reject('not_found', self.c, 'receipt', dict(event_id=event['event_id']), '')

    def test_a_handle_does_not_authorize_a_download(self):
        msg = self.call(self.a, 'send', self.plan)
        text = '松林' * 100
        answer = self.call(self.b, 'respond', dict(message_id=msg['message_id'], share_with_group=True, body=text))
        with patch.object(originals, 'INLINE_BYTES', 1):
            source = self.read(self.b, 'receipt', event_id=answer['event_id'])['body']['source']
        self.assertFalse(self.read(self.a, 'messages', **self.scope, keyword='松林')['items'])
        self.assertEqual(len(self.read(self.a, 'messages', **self.scope, preview=True)['items']), 1)
        self.reject('not_found', self.a, 'message', dict(message_id=answer['event_id']), '')
        for event in (msg, answer):
            args = self.path, self.a, 'receipt', dict(event_id=event['event_id'])
            with self.assertRaises(store.Problem) as failure:
                service.invoke(*args, source=source, clock=lambda: LAST)
            self.assertEqual(failure.exception.code, 'not_found')
            stream = service.invoke(*args, source=source, clock=lambda: CLOSE)
            self.assertEqual(b''.join(stream.chunks(self.path)), text.encode())

    def test_invitees_return_but_newcomers_only_read_the_letter(self):
        self.scope = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        self.call(self.a, 'grant-entry', dict(self.scope, member_id=self.peer))
        self.call(self.b, 'enter-space', self.scope)
        plan = dict(self.scope, body='写给明天', invite_responses_seconds=30)
        msg = self.call(self.a, 'send', plan)
        data = dict(message_id=msg['message_id'], share_with_space=True, body='旧信')
        answer = self.call(self.b, 'respond', data)
        self.call(self.b, 'leave-space', self.departure(self.b, **self.scope))
        self.call(self.c, 'join', self.invitation())
        third = self.read(self.c, 'me')['member_id']
        self.call(self.a, 'grant-entry', dict(self.scope, member_id=third), 'third')
        self.call(self.c, 'enter-space', self.scope)
        self.call(self.b, 'enter-space', self.scope, 'again')
        self.assertEqual(self.call(self.b, 'respond', data), answer)
        self.reject('already_responded', self.b, 'respond', data, 'answer-again')
        self.reject('not_found', self.c, 'respond', data, 'answer-again')
        self.assertEqual(self.read(self.b, 'receipt', event_id=answer['event_id'])['body'], '旧信')
        self.reject('not_found', self.a, 'receipt', dict(event_id=answer['event_id']), '')
        self.now = CLOSE
        sql = 'SELECT 回应 FROM 回应'
        self.assertEqual(self.ask(self.c, sql), [])
        self.assertEqual(self.ask(self.b, sql), [(address('E', answer, 'event_id'),)])
        self.assertEqual(self.read(self.c, 'message', message_id=msg['message_id'])['body'], '写给明天')
        self.reject('not_found', self.c, 'receipt', dict(event_id=answer['event_id']), '')
        self.reject('not_found', self.c, 'original-life', dict(use_id=answer['event_id']), '')
        self.assertEqual(self.ask(self.a, sql), [(address('E', answer, 'event_id'),)])
        detail = self.read(self.a, 'receipt', event_id=msg['event_id'])
        self.assertEqual(set(detail['audience_ids']), {self.peer, self.read(self.a, 'me')['member_id']})
        self.assertEqual(detail['items'][0]['body'], '旧信')
