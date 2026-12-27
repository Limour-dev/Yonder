"""CLI business scenarios and a signed loopback restart drill."""

import asyncio
from datetime import datetime, timedelta
from http.client import HTTPConnection
import sys
import time
from unittest.mock import patch

from skills.yonder.scripts.client import client_rpc

from tests.client import SerialClientCase
from yonder.common import encode
from skills.yonder.scripts.client.identity import Member
from skills.yonder.scripts.client.transport import request
from yonder.store import utc_now
from yonder.service import execute


def serve_timed(offset=86_400_000):
    # Run the original writer in the past. Each periodic scan advances its
    # clock by the requested delay; recovery uses the normal UTC clock.
    from yonder import outages, server, store
    now = utc_now() - offset

    async def advance(seconds):
        nonlocal now
        await asyncio.sleep(.005)
        now += seconds * 1000

    store.time_ns = lambda: now * 1_000_000
    outages.monotonic = lambda: now / 1000
    server.sleep = advance
    server.main()


class TwoClients(SerialClientCase):
    def join_members(self, *others):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        ids = {}
        for member in others:
            path = self.root / f'{member}.invite'
            self.cli('A', 'invite', path)
            ids[member] = self.cli(member, 'join', member, path)['member_id']
        return ids

    def compensated(self, deadline):
        delta = self.inspect(self.guild)['outages']['compensated_ms']
        self.assertGreater(delta, 0)
        return (datetime.fromisoformat(deadline) + timedelta(milliseconds=delta)).isoformat(timespec='milliseconds')

    def test_profile_download_cannot_cross_replacement_or_withdrawal(self):
        peer = self.join_members('B')['B']
        reader = Member.load(self.root / 'A/member.key')
        query = dict(member_id=peer)

        def reference():
            status, profile = request(self.port, reader, 'profile', query, '')
            self.assertEqual(status, 200)
            return dict(query=query, source=profile['bio']['source'])

        original = b'first' * 20000
        first = self.cli('B', 'publish-profile', '--retry', 'first', body=original)
        old = reference()
        self.cli('B', 'publish-profile', body=b'other' * 20000)
        new = reference()
        self.assertEqual(request(self.port, reader, 'download-profile', old, '')[0], 404)
        self.cli('B', 'hide-profile')
        self.assertEqual(self.cli('B', 'publish-profile', '--retry', 'first', body=original), first)
        self.assertEqual(request(self.port, reader, 'download-profile', new, '')[0], 404)

    def test_private_retry_does_not_post_again_after_losing_the_receipt(self):
        peer = self.join_members('B')['B']
        self.cli('B', 'set-dm-retention', 'temporary')
        args = ('dm', peer, '--retry', 'only-once')
        self.assertEqual(self.cli('A', *args, body=b'private')['retention'], 'temporary')
        self.stop()
        self.start(self.guild)
        self.cli('B', 'set-dm-retention', 'persistent')
        self.cli('A', *args, body=b'private', error='receipt_lost')
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 0)

    def test_meet_chat_and_resume_unread_after_restart(self):
        ids = self.join_members('B', 'C')
        self.cli('B', 'chat', '--retry', 'public', body=b'hello')
        peer = self.cli('A', 'lobby', '--chat-limit', '1')['chat']['public'][0]['sender']
        self.assertIsNone(self.cli('A', 'messages', '--with', peer)['room'])
        first = self.cli('A', 'dm', peer, '--retry', 'ask', body=b'interested?')
        room = first['room_id']
        args = ('send', '--reply-to', first['message_id'], '--retry', 'answer')
        answer = self.cli('B', *args, body=b'yes')
        group = self.cli('A', 'group', 'team', peer, ids['C'], '--retry', 'team')['room_id']
        self.cli('A', 'send', group, '--retry', 'plan', body=b'plan')
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 2)
        self.assertEqual(self.cli('B', *args, body=b'yes'), answer)
        reply, = self.cli('A', 'unread', room)['items']
        self.assertEqual(reply['reply_to_id'], first['message_id'])
        read = ('message', reply['reply_to_id'])
        self.cli('C', *read, error='not_found')
        self.assertEqual(self.cli('B', *read)['body'], 'interested?')
        self.cli('C', 'messages', room, error='not_found')
        self.assertEqual(self.cli('A', 'messages', '--with', peer), self.cli('A', 'messages', room))
        self.assertIsNone(self.cli('C', 'messages', '--with', peer)['room'])
        self.assertEqual(self.cli('B', 'unread', room, '--peek')['items'][0]['body'], 'interested?')
        self.cli('B', 'read-chat', room, first['message_id'], '--retry', 'read')
        self.assertEqual(self.cli('B', 'lobby')['chat']['unread'], {'dm': 0, 'group': 1})
        self.assertEqual(self.cli('C', 'messages', group)['items'][0]['body'], 'plan')

    def test_replayed_space_acceptance_does_not_restore_access(self):
        ids = self.join_members('B', 'C')
        ref = self.cli('B', 'create-space', 'guide')['space_id']
        self.cli('B', 'offer-space', ref, 'invite', ids['C'], '--version', '1', '--retry', 'offer')
        offer, = self.cli('C', 'space-offers')['items']
        accept = ('decide-space', offer['offer_id'], 'accept', '--retry', 'yes')
        receipt = self.cli('C', *accept)
        message = self.cli('C', 'send-space', ref, '--version', '2', '--retry', 'note', body=b'notes')['message_id']
        self.cli('B', 'send-space', ref, '--version', '2', '--reply-to', message, '--retry', 'reply', body=b'thanks')
        poll = self.cli('C', 'open-space-poll', ref, 'chapter', '--version', '2', '--rule', 'survey',
                        '--duration-seconds', '300', '--retry', 'start', body=b'chapter one')['poll_id']
        self.cli('C', 'poll-vote', poll, 'yes', '--share-with-space', '--with-reason', '--retry', 'yes', body=b'why')
        self.cli('C', 'leave-space', ref, '--version', '2', '--retry', 'out')
        self.assertEqual(self.cli('C', *accept), receipt)
        self.assertFalse(self.cli('C', 'spaces')['items'])
        self.cli('C', 'space', ref, error='not_found')
        self.cli('C', 'space-message', ref, message, error='not_found')
        self.cli('C', 'poll', poll, error='not_found')
        result = self.cli('B', 'poll', poll)
        self.assertEqual(result['outcome'], 'cancelled')
        self.assertFalse(result['votes'])
        self.assertEqual(self.cli('B', 'space-messages', ref)['items'][0]['reply_to_id'], message)
        self.assertEqual(self.cli('B', 'space-message', ref, message)['body'], 'notes')
        self.assertEqual(self.cli('B', 'space', ref)['member_ids'], [ids['B']])

    def test_group_proposal_and_named_votes(self):
        ids = self.join_members('B', 'C')
        room = self.cli('B', 'group', '校稿组', ids['C'], '--retry', 'team')['room_id']
        plan = ('第七章 🌊\r\n' * 4600 + 'Use draft A?').encode()
        opened = self.cli('C', 'open-poll', room, '目录', '--rule', 'majority', '--quorum', '2',
                          '--duration-seconds', '3', '--retry', 'plan', body=plan)
        poll = opened['poll_id']
        self.cli('A', 'poll', poll, error='not_found')
        due = ('my-polls', '--closing-by', opened['closes_at'])
        self.assertEqual(self.cli('B', *due)['items'][0]['poll_id'], poll)
        args = ('poll-vote', poll, 'yes', '--share-with-group', '--with-reason', '--retry', 'vote')
        reason = ('异议\n' * 10000 + '另附地图').encode()
        receipt = self.cli('B', *args, body=reason)
        self.cli('C', 'poll-vote', poll, 'abstain', '--share-with-group', '--retry', 'vote')
        self.assertFalse(self.cli('B', *due)['items'])
        self.assertEqual(self.cli('B', *args, body=reason), receipt)
        mine = self.cli('B', 'poll', poll)
        self.assertEqual(mine['body'].encode(), plan)
        ballot, = mine['votes']
        self.assertEqual(ballot['reason'].encode(), reason)
        query = dict(poll_id=poll)
        voter = Member.load(self.root / 'B/member.key')
        member = Member.load(self.root / 'C/member.key')
        _, page = request(self.port, voter, 'poll', query, '')
        ref = page['votes'][0]['reason']
        download = dict(query=query, source=ref['source'])
        self.assertEqual(request(self.port, voter, 'download-poll', download, ''), (200, reason))
        self.assertEqual(request(self.port, member, 'download-poll', download, '')[0], 404)
        # Check disclosure after close through the same signed public operation.
        closes = datetime.fromisoformat(opened['closes_at']).timestamp()
        time.sleep(max(0, closes - time.time()))
        status, result = request(self.port, member, 'poll', query, '')
        self.assertEqual(status, 200)
        self.assertEqual(result['outcome'], 'passed')
        self.assertIn(ref, [vote.get('reason') for vote in result['votes']])

    def test_guest_access_is_separate_from_publication_and_receipts(self):
        self.join_members('B')
        article = self.cli('B', 'publish-article', 'one', '--retry', 'post', body=b'text')['article_id']
        self.assertFalse(self.cli('A', 'article', article)['guest_readable'])
        grant = ('article-access', article, '--share-with-guests', '--retry', 'open')
        self.cli('A', *grant, error='forbidden')
        receipt = self.cli('B', *grant)
        self.stop()
        self.start(self.guild)
        self.assertTrue(self.cli('A', 'search')['items'][0]['guest_readable'])
        self.cli('B', 'article-access', article, '--guild-only', '--retry', 'close')
        self.assertEqual(self.cli('B', *grant), receipt)
        self.assertFalse(self.cli('A', 'article', article)['guest_readable'])

    def test_new_member_finds_and_cites_an_article_after_restart(self):
        self.join_members('B')
        publish = ('publish-article', '时区换算', '--retry', 'teach')
        body = '北京时间 = UTC + 8 小时'.encode()
        receipt = self.cli('B', *publish, body=body)
        self.stop()
        self.start(self.guild)
        self.cli('A', 'invite', self.root / 'C.invite')
        self.cli('C', 'join', 'C', self.root / 'C.invite')
        hit, = self.cli('C', 'search', 'utc')['items']
        article = hit['article_id']
        self.assertEqual(self.cli('C', 'article', article)['body'], body.decode())
        code = self.cli('C', '--brief', 'article', article)['article_id']
        record = self.cli('C', 'publish-article', 'clock', body=b'heading\n\n02:00 UTC')['article_id']
        record_code = self.cli('C', '--brief', 'article', record)['article_id']
        args = ('publish-article', 'example', '--response-to', code, '--retry', 'apply')
        body2 = f'02:00 UTC = 10:00 Beijing {record_code[:-1]}:2⟭{code[:-1]}:1⟭'.encode()
        follow = self.cli('C', *args, body=body2)
        self.assertEqual(self.cli('A', 'article-relations', article)['items'][0]['article_id'], follow['article_id'])
        self.cli('B', 'withdraw-article', article, '--retry', 'remove')
        self.assertEqual(receipt, self.cli('B', *publish, body=body))
        self.assertEqual(follow, self.cli('C', *args, body=body2))
        self.assertFalse(self.cli('B', 'search', '--mine')['items'])
        self.cli('C', 'article', article, error='not_found')
        page = self.cli('A', 'article', follow['article_id'])
        self.assertIn(record + ':2}', page['body'])
        self.assertIn(article + ':1}', page['body'])
        self.assertEqual(page['relations'][0]['source_status'], 'withdrawn')

    def test_long_discussion_survives_article_but_not_post_withdrawal(self):
        self.join_members('B')
        book = self.cli('A', 'publish-article', '夜航', '--retry', 'book', body=b'one\n\ntwo')['article_id']
        source = self.cli('B', 'publish-article', '图例', '--retry', 'map', body=b'map')['article_id']
        prefix = '"' * (65536 - 2)
        opening = prefix + '🌏方位\r\n'
        reply = prefix + 'NORTH%_🐟\r\n'
        topic = self.cli('B', 'discuss', book, '--paragraph', '2', '--retry', 'open', body=opening.encode())['discussion_id']
        code = self.cli('A', '--brief', 'article', source)['article_id']
        reply += code[:-1] + ':3⟭' + self.cli('A', '--brief', 'discussion-post', topic)['post']['post_id']
        args = ('reply-discussion', topic, topic, '--retry', 'answer')
        receipt = self.cli('A', *args, body=reply.encode())
        post = receipt['post_id']
        self.assertEqual(self.cli('A', *args, body=reply.encode()), receipt)
        link, = self.cli('B', 'discussion-links', source)['items']
        self.assertEqual(link['post_id'], post)
        hit, = self.cli('A', 'search-discussions', '🌏方位')['items']
        self.assertEqual((hit['post_id'], hit['article_id'], hit['paragraph']), (topic, book, 2))
        hit, = self.cli('B', '--brief', 'search-discussions', 'north%_🐟')['items']
        self.assertIn('NORTH%_🐟', hit['excerpt'])
        self.assertNotIn('paragraph', hit)  # Brief omits missing annotations; replies don't inherit one.
        brief = self.cli('B', '--brief', 'discussion', hit['discussion_id'])
        self.assertIn('body_preview', brief['opening'])
        self.assertEqual(brief['items'][0]['post_id'], hit['post_id'])
        read = self.cli('B', 'discussion-post', hit['post_id'])['post']
        self.assertEqual(read['body'].split('\0')[0], prefix + 'NORTH%_🐟\r\n')
        self.assertIn(source + ':3}', read['body'])
        self.assertIn(topic + '}', read['body'])
        full = self.cli('A', 'discussion', topic)
        self.assertEqual(full['items'], [read])
        self.assertEqual((full['opening']['body'], full['opening']['paragraph']), (opening, 2))
        notice, = self.cli('B', 'discussion-unread', topic)['items']
        self.assertEqual(notice['post_id'], post)

        member = Member.load(self.root / 'A/member.key')
        query = dict(post_id=topic)
        _, page = request(self.port, member, 'discussion-post', query, '')
        download = dict(query=query, source=page['post']['body']['source'])
        self.cli('A', 'withdraw-discussion-post', topic, '--retry', 'other', error='not_found')
        self.cli('A', 'withdraw-article', book, '--retry', 'gone')
        self.assertFalse(self.cli('A', 'search-discussions', '🌏方位')['items'])
        self.assertFalse(self.cli('B', 'discussion-links', source)['items'])
        self.assertEqual(request(self.port, member, 'download-discussion-post', download, ''), (200, opening.encode()))
        self.cli('B', 'reply-discussion', topic, post, '--retry', 'late', body=b'late', error='not_found')
        self.cli('B', 'withdraw-discussion-post', topic, '--retry', 'gone')
        self.assertEqual(request(self.port, member, 'download-discussion-post', download, '')[0], 404)
        archived = self.cli('A', 'discussion', topic)
        self.assertTrue(archived['opening']['withdrawn'])
        self.assertNotIn('body', archived['opening'])
        self.assertEqual(archived['items'], [read])
        self.cli('B', 'mark-discussion', topic, post, '--retry', 'seen')
        self.assertFalse(self.cli('B', 'discussion-unread', topic)['items'])


    def test_only_explicit_originals_cross_the_wire(self):
        self.join_members('B', 'C')
        me = self.cli('A', 'me')['member_id']
        space = self.cli('A', 'create-space', 'drafts')['space_id']
        texts = [('字' * 43690 + '🌏needle左右' + '尾' * 30000 + f'{i}\r\n').encode() for i in range(2)]
        drafts, books, messages = [], [], []
        for i, raw in enumerate(texts):
            drafts.append(self.cli('A', 'write-draft', space, body=raw)['draft_id'])
            books.append(self.cli('A', 'publish-article', str(i), body=raw)['article_id'])
            messages.append(self.cli('B', 'dm', me, body=raw))
            self.cli('A', 'send-space', space, '--version', '1', body=raw)
        room = messages[0]['room_id']
        topic = self.cli('A', 'discuss', books[0], body=texts[0])['discussion_id']
        self.cli('A', 'reply-discussion', topic, topic, body=texts[1])
        self.cli('B', 'publish-profile', body=texts[0])
        self.cli('A', 'report', self.cli('B', 'me')['member_id'], body=texts[1])
        issue = self.cli('A', 'post-issue', 'long', body=texts[0])['issue_id']
        promise = self.cli('A', 'make-promise', 'draft', '--issue-id', issue)['promise_id']
        self.cli('A', 'fulfil-promise', promise, body=texts[1])

        def read(action, *args, view='--brief', downloads=0):
            paths = []
            send = HTTPConnection.request

            def observe(conn, method, path, *rest, **kwargs):
                paths.append(path)
                return send(conn, method, path, *rest, **kwargs)

            with patch.object(HTTPConnection, 'request', observe):
                reply = self.client_command('--home', self.root / 'A', '--port', self.port, view, action, *args)
            self.assertEqual(reply.returncode, 0, reply.stderr)
            # One signed request per operation, each with its own challenge.
            original = {'unread': 'message', 'messages': 'message', 'space-messages': 'space-message'}.get(action, action)
            operations = [action] + ['download-' + original] * downloads
            self.assertEqual(paths, [client_rpc.PATHS[name] for op in operations for name in ('challenge', op)])
            return reply.stdout if '--text' in args else self.client_reply(reply, None)

        self.assertNotIn('body', str(read('messages', room, '--headers-only')))
        mail = read('unread', room, '--peek', downloads=2)
        self.assertEqual([m['body'].encode() for m in mail['items']], texts)
        for page in (read('messages', room), read('space-messages', space)):
            self.assertEqual(len(page['items']), 2)
            self.assertTrue(all('body_preview' in row and 'body' not in row for row in page['items']))
        self.assertIn('body_preview', read('reports')['items'][0])
        self.assertIn('body_preview', read('discussion', topic)['opening'])
        self.assertIn('excerpt', read('discussions')['items'][0])
        self.assertIn('preview', read('drafts', space)['items'][0])
        self.assertEqual(read('issue', issue, downloads=1)['body'].encode(), texts[0])
        needle = '🌏needle'
        for page, key in [(read('messages', room, '--keyword', needle), 'body_preview'),
                          (read('search', needle), 'excerpt'), (read('drafts', '--keyword', needle), 'excerpt'),
                          (read('search-discussions', needle), 'excerpt'), (read('people', needle), 'bio_preview')]:
            self.assertTrue(page['items'])
            for item in page['items']:
                self.assertIn('字🌏needle左右', item[key])
        for action, ref in [('message', messages[0]['message_id']), ('article', books[0]), ('draft', drafts[0])]:
            self.assertEqual(read(action, ref, downloads=1)['body'].encode(), texts[0])
        self.assertEqual(read('draft', drafts[1], '--text', downloads=1), texts[1])
        self.assertEqual(read('discussion-post', topic, downloads=1)['post']['body'].encode(), texts[0])
        for view in ('--full', '--detail'):
            record = read('promise', promise, view=view, downloads=1)
            self.assertEqual(record['delivery'].encode(), texts[1])
        history = read('messages', room, view='--full', downloads=2)
        self.assertEqual([m['body'].encode() for m in history['items']], texts[::-1])


    def test_pasted_invite_replays_like_file_and_cannot_be_reused(self):
        root = (self.guild / 'root.invite').read_bytes()
        self.assertRegex(root, rb'^(?:[A-HJ-NP-Z2-9]{4}-){4}[A-HJ-NP-Z2-9]{4}\n$')
        first = self.cli('A', 'join', '甲', body=root.lower().replace(b'-', b''))
        self.assertEqual(first, self.cli('A', 'join', '甲', self.guild / 'root.invite'))
        path = self.root / 'b.invite'
        issued = self.cli('A', 'invite', path)
        code = path.read_bytes().strip()
        self.assertNotIn(code, encode(issued))
        for bad in (b'', b'too-short', b'I' * 20, b'\xff', b' ' * 129 + code):
            self.cli('B', 'join', '乙', body=bad, error='invalid_invite')
        self.assertFalse((self.root / 'B' / 'member.key').exists())
        joined = self.cli('B', 'join', '乙', body=b' ' + code.lower() + b'\r\n')
        self.assertNotIn(code, encode(joined))
        self.assertEqual(joined, self.cli('B', 'join', '乙', path))
        self.assertEqual(self.cli('B', 'me')['invited_by'], first['member_id'])
        self.cli('C', 'join', '丙', body=code, error='invalid_invite')
        self.cli('B', 'invite', self.root / 'c.invite', error='forbidden')
        self.check_funds(1000, 1000, 0)

    def test_invite_withdrawal_and_two_new_members_trade(self):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        lost = self.root / 'lost.invite'
        issued = self.cli('A', 'invite', lost)
        revoke = ('revoke-invite', issued['invite_id'])
        receipt = self.cli('A', *revoke)
        self.assertEqual(receipt['state'], 'revoked')
        self.assertEqual(self.cli('A', *revoke), receipt)
        self.assertEqual(self.cli('A', 'invite', lost), issued)
        self.assertEqual(self.cli('A', 'invites')['items'][0]['state'], 'revoked')
        self.cli('B', 'join', 'B', lost, error='invalid_invite')
        for name in ('B', 'C'):
            path = self.root / f'{name}.invite'
            self.cli('A', 'invite', path)
            self.cli(name, 'join', name, path)
        items = self.cli('A', 'invites')['items']
        self.assertEqual([row['state'] for row in items], ['used', 'used', 'revoked'])
        self.cli('A', 'revoke-invite', items[0]['invite_id'], error='invite_unavailable')
        ref = self.cli('B', 'post-issue', 'test', body=b'text')['issue_id']
        work = self.cli('C', 'make-promise', 'draft', '--issue-id', ref)['promise_id']
        self.cli('C', 'fulfil-promise', work, body=b'done')
        self.assertEqual(self.cli('A', 'promise', work)['delivery'], 'done')
        self.assertEqual(self.cli('C', 'wallet')['available_g'], 1000)


class Restart(SerialClientCase):
    def recreate(self):
        self.stop()
        self.start(self.guild)

    def test_round_trip_restart(self):
        a = self.cli('A', 'join', '甲', self.guild / 'root.invite')
        invite = self.root / 'b.invite'
        self.cli('A', 'invite', invite)
        b = self.cli('B', 'join', 'باء', invite)
        self.assertEqual(a['node_id'], b['node_id'])
        form = self.cli('A', 'create-clause', 'Translation', 'Translate {title}')
        ref = (form['clause_id'], form['event_id'])
        fields = ('--field', 'title', 'Tides')
        statement = self.cli('B', 'fill-clause', *ref, *fields)['statement']
        sign = ('make-promise', statement, '--clause', *ref, *fields, '--retry', 'sign')
        signed = self.cli('B', *sign)
        self.cli('A', 'delete-clause', *ref)
        self.recreate()
        self.assertEqual(self.cli('B', *sign), signed)
        self.assertEqual(self.cli('A', 'promise', signed['promise_id'])['statement'], 'Translate Tides')
        self.check_funds(1000, 1000, 0)
