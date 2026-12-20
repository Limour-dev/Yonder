"""Offline discussion delivery and explicit cursors in isolated guilds."""

import json
import subprocess
import sys

from tests.guild import GuildTest, key_hash
from tests.test_discussions import ARTICLE, POST, reply


class DiscussionInbox(GuildTest):
    def setUp(self):
        super().setUp()
        self.call(self.c, 'join', self.invitation())
        article = self.call(self.a, 'publish-article', ARTICLE)['article_id']
        self.source = dict(article_id=article)
        self.opening = POST | self.source

    def updates(self, who):
        return self.read(who, 'discussion-updates', before=0)['items']

    def unread(self, who, topic):
        return self.read(who, 'discussion-unread', discussion_id=topic)

    def watches(self, who):
        return self.read(who, 'discussion-watches', before=0)

    def test_recipients_overlap_and_independent_author_setting(self):
        self.assertEqual(self.watches(self.a)['author_topics'], 'on')
        self.call(self.a, 'watch-article', self.source)
        self.call(self.c, 'watch-article', self.source)
        opening = self.b, 'discuss', self.opening
        first = self.call(*opening)
        self.assertEqual(self.call(*opening), first)
        topic = first['discussion_id']
        self.assertEqual(self.updates(self.a), self.updates(self.c))
        self.assertEqual(self.updates(self.a)[0]['unread'], 1)
        self.assertFalse(self.updates(self.b))
        self.call(self.b, 'watch-discussion', dict(discussion_id=topic))
        answer = self.call(self.c, 'reply-discussion', reply(topic))['post_id']
        self.call(self.b, 'reply-discussion', reply(topic, answer))
        self.assertEqual([self.updates(who)[0]['unread'] for who in (self.a, self.b, self.c)], [1, 1, 2])
        self.assertEqual(self.updates(self.b)[0]['last_post_id'], answer)
        self.assertEqual(self.read(self.c, 'inbox', before=0)['discussion_unread'], 2)
        self.assertEqual(self.read(self.c, 'inbox', before=0)['total_unread'], 0)

        self.call(self.a, 'set-discussion-alerts', dict(author_topics='off'))
        self.assertEqual(self.watches(self.a)['author_topics'], 'off')
        self.call(*opening, 'explicit')  # The author's explicit article watch still applies.
        self.call(self.a, 'drop-discussion-watch', dict(watch_id=self.watches(self.a)['items'][0]['watch_id']))
        self.call(*opening, 'muted')
        self.assertEqual(len(self.updates(self.a)), 2)
        self.call(self.a, 'set-discussion-alerts', dict(author_topics='on'), 'enable')
        self.call(*opening, 'enabled')
        self.call(self.a, 'discuss', self.opening)  # Never notify myself.
        self.assertEqual(len(self.updates(self.a)), 3)
        self.assertEqual(len(self.updates(self.c)), 5)

    def test_watch_lifetime_and_private_operations(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        follow = self.c, 'watch-discussion', dict(discussion_id=topic)
        watch = self.call(*follow)
        self.assertEqual(self.call(*follow), watch)
        self.reject('state_changed', *follow, 'duplicate')
        self.assertFalse(self.updates(self.c))  # No backfill.
        self.assertFalse(self.watches(self.a)['items'])
        ref = dict(watch_id=watch['watch_id'])
        self.reject('not_found', self.a, 'drop-discussion-watch', ref)
        self.reject('invalid_fields', self.a, 'discussion-updates', dict(before=0, member_id=self.read(self.c, 'me')['member_id']))
        self.reject('invalid_fields', self.a, 'set-discussion-alerts', dict(author_topics='yes'))
        self.reject('not_found', self.c, 'watch-article', dict(article_id=topic))
        self.reject('not_found', self.c, 'watch-discussion', dict(discussion_id=self.source['article_id']), 'bad')
        self.call(self.a, 'reply-discussion', reply(topic))
        self.call(self.c, 'drop-discussion-watch', ref)
        self.call(self.a, 'reply-discussion', reply(topic), 'gap')
        again = self.call(*follow, 'again')
        self.assertNotEqual(again['watch_id'], watch['watch_id'])
        self.reject('not_found', self.c, 'drop-discussion-watch', ref, 'stale')
        self.call(self.a, 'reply-discussion', reply(topic), 'new')
        self.assertEqual(self.updates(self.c)[0]['unread'], 2)

    def test_incremental_confirmation_after_reopen_and_concurrent_arrival(self):
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        send = self.c, 'reply-discussion', reply(topic)
        posts = [self.call(*send, str(i))['post_id'] for i in range(22)]
        self.assertEqual(self.updates(self.b), [dict(discussion_id=topic, unread=22, first_post_id=posts[0], last_post_id=posts[-1])])
        first = self.unread(self.b, topic)
        self.assertIsNone(first['read_post_id'])
        self.assertTrue(first['more'])
        self.assertEqual([item['post_id'] for item in first['items']], posts[:20])
        self.read(self.b, 'discussion-post', post_id=posts[19])
        self.assertEqual(self.unread(self.b, topic), first)
        mark = self.b, 'mark-discussion', dict(discussion_id=topic, post_id=posts[19])
        self.reject('not_found', self.a, *mark[1:])  # Author got the opening, not these replies.
        self.reject('not_found', self.b, 'mark-discussion', dict(discussion_id=posts[0], post_id=posts[19]))
        confirmed, later = self.race(mark, (*send, 'later'))
        self.assertEqual(self.call(*mark), confirmed)  # Lost confirmation receipt.
        self.reject('not_found', self.b, 'mark-discussion', dict(discussion_id=topic, post_id=posts[0]), 'older')
        rest = self.unread(self.b, topic)
        self.assertFalse(rest['more'])
        self.assertEqual(rest['read_post_id'], posts[19])
        self.assertEqual([item['post_id'] for item in rest['items']], [*posts[20:], later['post_id']])
        script = '''import json, sys
from pathlib import Path
from yonder.service import execute
print(json.dumps(execute(Path(sys.argv[1]), sys.argv[2], 'discussion-unread', dict(discussion_id=sys.argv[3]))))'''
        restarted = subprocess.check_output([sys.executable, '-c', script, self.path, self.b, topic], timeout=20)
        self.assertEqual(json.loads(restarted), rest)
        self.call(self.b, 'mark-discussion', dict(discussion_id=topic, post_id=later['post_id']), 'end')
        self.assertFalse(self.updates(self.b))
        self.assertEqual(self.unread(self.b, topic)['read_post_id'], later['post_id'])
        self.assertEqual(self.updates(self.a)[0]['unread'], 1)
        self.assert_ledger(3000)

    def test_withdrawals_rotation_and_retry_never_reconstruct_text(self):
        watch = self.c, 'watch-article', self.source
        receipt = self.call(*watch)
        topic = self.call(self.b, 'discuss', self.opening)['discussion_id']
        self.call(self.c, 'watch-discussion', dict(discussion_id=topic))
        kept = self.call(self.a, 'reply-discussion', reply(topic))['post_id']
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=topic))
        self.call(self.a, 'withdraw-article', self.source)
        current = key_hash()
        self.call(self.c, 'rotate', dict(credential_id=self.read(self.c, 'me')['credential_id'], new_key_hash=current))
        for op, data in [('discussion-watches', dict(before=0)), ('discussion-updates', dict(before=0)),
                         ('discussion-unread', dict(discussion_id=topic)), ('discussion-post', dict(post_id=kept)),
                         ('mark-discussion', dict(discussion_id=topic, post_id=topic)), watch[1:]]:
            self.reject('unauthorized', self.c, op, data)
        self.assertFalse(self.watches(current)['items'])
        self.assertEqual(self.call(current, *watch[1:]), receipt)
        self.reject('not_found', current, *watch[1:], 'new')
        self.reject('not_found', current, 'watch-discussion', dict(discussion_id=topic), 'new')
        pending = self.unread(current, topic)
        self.assertEqual(pending['article_status'], 'withdrawn')
        self.assertEqual([item['withdrawn'] for item in pending['items']], [True, False])
        for text in (ARTICLE['title'], ARTICLE['body'], POST['body'], reply(topic)['body']):
            self.assertNotIn(text, str((pending, self.updates(current), receipt)))
        self.call(current, 'mark-discussion', dict(discussion_id=topic, post_id=topic))
        self.assertEqual(self.updates(current)[0]['first_post_id'], kept)
        self.assertEqual(self.read(current, 'discussion-post', post_id=kept)['post']['body'], reply(topic)['body'])

    def test_stable_topic_and_watch_pages(self):
        topics = [self.call(self.b, 'discuss', self.opening, str(i))['discussion_id'] for i in range(21)]
        for topic in topics:
            self.call(self.a, 'watch-discussion', dict(discussion_id=topic), topic)
        for op in ('discussion-updates', 'discussion-watches'):
            self.reject('invalid_fields', self.a, op, dict(before=1))
            first = self.read(self.a, op, before=0)
            self.assertEqual([row['discussion_id'] for row in first['items']], topics[:0:-1])
            self.call(self.c, 'reply-discussion', reply(topics[0]), op)
            last = self.read(self.a, op, before=first['next_before'])
            self.assertIsNone(last['next_before'])
            self.assertEqual([row['discussion_id'] for row in last['items']], topics[:1])
        self.assertEqual(self.updates(self.a)[0]['discussion_id'], topics[-1])
        self.assertEqual(len(self.unread(self.a, topics[0])['items']), 3)
