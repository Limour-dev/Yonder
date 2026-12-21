"""Library request and transaction contracts, independent of the service wiring."""

import sqlite3
import unittest

from yonder import domains, library
from yonder.store import Problem, connect
from yonder.validation import validate
from .guild import GuildTest


class LibraryParameters(unittest.TestCase):
    def test_one_owner_for_all_library_operations(self):
        for action in library.FIELDS:
            self.assertIs(domains.BY_ACTION[action], library)
        with self.assertRaisesRegex(ValueError, 'duplicate action'):
            domains.index(library, library)

    def test_conditional_fields_do_not_leak_between_calls(self):
        article = dict(title='原文', body='正文', share_with_guild=True)
        cited = dict(cite_id='000000000000000a', relation='response', cite_post_id='000000000000000b')
        self.assertEqual(validate('publish-article', article | cited, 'k'),
                         article | dict(cite_id=10, relation='response', cite_post_id=11))
        self.assertEqual(validate('publish-article', article, 'k'), article)
        self.assertEqual(validate('questions', dict(before=0, keyword='字', mine=True, pending=True), ''),
                         dict(before=0, keyword='字', mine=True, pending=True))
        cursor = dict(before='000000000000000c', article_id=cited['cite_id'], kind='general')
        self.assertEqual(validate('discussions', cursor, ''), dict(before=12, article_id=10, kind='general'))
        self.assertEqual(cursor['before'], '000000000000000c')

    def test_rejections_before_authentication(self):
        article = dict(title='原文', body='正文', share_with_guild=True)
        for action, data, key, code in (
            ('publish-article', None, '', 'invalid_key'),
            ('publish-article', article | dict(relation='response'), 'k', 'invalid_fields'),
            ('publish-article', article | dict(share_with_guild=1), 'k', 'invalid_fields'),
            ('questions', dict(before=0, pending=True, unanswered=True), '', 'invalid_fields'),
            ('discussions', dict(before=10), '', 'invalid_fields'),
            ('article', dict(article_id='000000000000000a', paragraph=True), '', 'invalid_integer'),
            ('question', dict(question_id='bad', before=0), '', 'invalid_text'),
        ):
            with self.subTest(action=action, data=data), self.assertRaises(Problem) as error:
                validate(action, data, key)
            self.assertEqual(error.exception.code, code)


class LibraryTransaction(GuildTest):
    def test_receipt_failure_rolls_back_post_notice_and_sequence(self):
        article = self.call(self.a, 'publish-article', dict(title='原文', body='正文', share_with_guild=True))
        data = dict(article_id=article['article_id'], body='观点', share_with_guild=True)
        self.reject('unauthorized', self.c, 'discuss', data)
        self.reject('not_found', self.b, 'withdraw-article', dict(article_id=data['article_id']))
        with connect(self.path) as db:
            last = db.execute('SELECT last_id FROM id_sequence').fetchone()[0]
            db.execute("""CREATE TRIGGER fail_receipt BEFORE INSERT ON events
                          BEGIN SELECT RAISE(ABORT, 'receipt failed'); END""")
        with self.assertRaisesRegex(sqlite3.IntegrityError, 'receipt failed'):
            self.call(self.b, 'discuss', data)
        with connect(self.path) as db:
            db.execute('DROP TRIGGER fail_receipt')
            self.assertEqual(db.execute('SELECT last_id FROM id_sequence').fetchone()[0], last)
            self.assertIsNone(db.execute('SELECT 1 FROM discussion_posts').fetchone())
        for action in ('discussions', 'discussion-updates'):
            self.assertEqual(self.read(self.a, action, before=0)['items'], [])
        receipt = self.call(self.b, 'discuss', data)
        self.assertEqual(receipt['post_id'], receipt['event_id'])
        self.now = '2030-01-02T03:05:05.000+00:00'
        self.assertEqual(self.call(self.b, 'discuss', data), receipt)
        self.reject('idempotency_conflict', self.b, 'discuss', data | dict(body='改文'))
        notices = self.read(self.a, 'discussion-updates', before=0)['items']
        post = receipt['post_id']
        self.assertEqual(notices, [dict(discussion_id=post, first_post_id=post, last_post_id=post, unread=1)])
        self.assertEqual(self.read(self.a, 'discussion-post', post_id=post)['post']['body'], data['body'])
