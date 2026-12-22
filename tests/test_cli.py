"""Real loopback HTTP, separate clients and a restartable service process."""

import asyncio
from contextlib import contextmanager
from datetime import datetime, timedelta
from html import unescape
from http.client import HTTPConnection
import json
import re
import sys
import time

from tests.client import ClientCase, SerialClientCase
from yonder import originals
from yonder.codes import ACTION
from yonder.common import encode, hex_id
from yonder.identity import Member
from yonder.transport import request
from yonder.store import Problem, connect, uid, utc_now
from yonder.service import execute


class Web(ClientCase):
    def test_guest_documents_are_fresh_minimal_and_unavailable_alike(self):
        author = self.cli('A', 'join', 'internal-author', self.guild / 'root.invite')['member_id']
        source = self.cli('A', 'publish-article', 'internal-source', body=b'hidden')['article_id']
        # CRLF and a literal search term straddle storage blocks. Paragraph 2 itself needs several replies.
        first = 'x' * 65535 + '\r\n  甲'
        prefix = first + '\r\n　\r\n'
        second = '"' * (9 * 65536 - len(prefix.encode()) - 2) + 'needle🌏 </div><img src="/private">'
        original = prefix + second + '\n\n尾声\r\n'
        book = self.cli('A', 'publish-article', '</title><script>alert(1)</script>', '--cite', source,
                        body=original.encode())['article_id']
        self.cli('A', 'discuss', book, '--paragraph', '2', body=b'internal-discussion')
        self.cli('A', 'discuss', book, '--paragraph', '4', body=b'talk', error='invalid_paragraph')
        hit, = self.cli('A', 'search', 'NEEDLE🌏')['items']
        self.assertIn('needle🌏', hit['excerpt'])
        self.assertEqual(hit['matched_paragraph'], 2)
        url = '/library/' + book
        status, _, missing = self.http('/library/7fffffffffffffff')
        self.assertEqual(status, 404)
        self.assertIn(b'?login', missing)
        for path in (url, '/library/' + source, '/library/invalid'):
            self.assertEqual(self.http(path)[::2], (404, missing))
        self.cli('A', 'article-access', book, '--share-with-guests', '--retry', 'share')
        self.stop()
        self.start(self.guild)
        member = Member.load(self.root / 'A/member.key')
        part = dict(article_id=book, paragraph=2, body_offset=1)
        article = self.cli('A', 'article', book)
        self.assertEqual((article['body'], article['paragraph_count']), (original, 3))
        self.assertEqual(self.cli('A', 'article', book, '--paragraph', '2')['body'], second)
        self.assertEqual(self.cli('A', 'article', book, '--paragraph', '1')['body'], first)
        for path in (url, '/library?q=NEEDLE'):
            status, headers, body = self.http(path)
            self.assertEqual(status, 200)
            self.assertEqual(headers['Cache-Control'], 'no-store')
            self.assertIn("form-action 'none'", headers['Content-Security-Policy'])
            self.assertIn(b'&lt;/title&gt;&lt;script&gt;', body)
            self.assertIn(book.encode(), body)
            for secret in ('internal-', source, author, 'app.js', '<img', '<script>'):
                self.assertNotIn(secret.encode(), body)
        path = url
        pages = []
        while True:
            status, _, page = self.http(path)
            self.assertEqual(status, 200)
            self.assertNotIn(b'<img', page)
            pages.append(unescape(page.decode().split('class="articleBody">')[1].split('</div>')[0]))
            link = re.search(rb'rel="next" href="(\?offset=\d+)"', page)
            if not link:
                break
            path = url + link[1].decode()
        self.assertNotEqual(path, url)
        self.assertEqual(''.join(pages), original)
        self.assertNotIn(book.encode(), self.http('/library?q=internal')[2])
        self.cli('A', 'article-access', book, '--guild-only', '--retry', 'close')
        self.assertEqual(self.http(path)[::2], (404, missing))
        self.assertEqual(request(self.port, member, 'article', part, '')[0], 200)
        self.assertEqual(self.http(url)[::2], (404, missing))
        self.assertNotIn(book.encode(), self.http('/library')[2])
        self.cli('A', 'article-access', book, '--share-with-guests', '--retry', 'again')
        self.assertEqual(self.http(url)[0], 200)
        self.cli('A', 'withdraw-article', book, '--retry', 'gone')
        self.assertEqual(self.http(path)[::2], (404, missing))
        self.assertEqual(request(self.port, member, 'article', part, '')[0], 404)
        self.assertEqual(self.http(url)[::2], (404, missing))

    def test_guest_request_boundary(self):
        for q in ('q=%FF', 'q=%00', 'q=%', 'before=1', 'limit=200', 'q=x&q=y', 'q=x&login'):
            self.assertEqual(self.http('/library?' + q)[0], 400, q)
        self.assertIn(b'&quot;&gt;&lt;img', self.http('/library?q=%22%3E%3Cimg')[2])
        self.assertEqual(self.http('/library', headers={'Host': 'other.example'})[0], 403)
        self.assertEqual(self.http('/library', headers={'Origin': 'null'})[0], 403)
        json_headers = {'Content-Type': 'application/json'}
        self.assertEqual(self.http('/library', data=b'{}', headers=json_headers)[0], 404)
        for action in ('article', 'article-access', 'search', 'lobby', 'mark-discussion'):
            self.assertEqual(self.http('/v1/' + action, data=b'{}', headers=json_headers)[0], 401)

    def test_web_requires_local_host_same_origin_and_member(self):
        self.assertEqual(self.http('/', headers={'Host': 'other.example'})[0], 403)
        host = '127.0.0.1:18787'  # forwarded local port need not match the service port
        headers = {'Host': host, 'Origin': 'http://' + host, 'Content-Type': 'application/json'}
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 401)
        me = self.cli('A', 'join', 'A', self.guild / 'root.invite')
        headers['Authorization'] = self.proof('A', 'me', {})
        status, _, body = self.http('/v1/me', headers=headers, data=b'{}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['member_id'], me['member_id'])
        for origin in ['null', 'http://other.example', 'http://127.0.0.1:18788']:
            status, _, _ = self.http('/v1/me', headers=headers | {'Origin': origin}, data=b'{}')
            self.assertEqual(status, 403)

    def test_https_proxy_keeps_host_origin_and_member_checks(self):
        host = 'guild.example'
        origin = 'https://' + host
        headers = {'Host': host, 'X-Forwarded-Proto': 'https'}
        self.assertEqual(self.http('/', headers=headers)[0], 403)
        self.stop()
        self.start(self.guild, '--https-proxy', '127.0.0.2')
        self.assertEqual(self.http('/', headers=headers | {'X-Forwarded-For': '127.0.0.2'})[0], 403)
        self.stop()
        self.start(self.guild, '--https-proxy', '127.0.0.1')
        self.assertEqual(self.http('/')[0], 200)
        self.assertEqual(self.http('/', headers=headers)[0], 200)
        self.assertEqual(self.http('/app.js', headers=headers | {'Origin': origin})[0], 200)
        self.assertEqual(self.http('/', headers=headers | {'Host': 'other.example:8443'})[0], 200)
        self.assertEqual(self.http('/library', headers=headers)[0], 200)
        self.assertEqual(self.http('/library', headers=headers | {'Origin': 'https://other.example'})[0], 403)
        self.assertEqual(self.http('/', headers={'Host': host})[0], 403)
        for proto in ('http', 'https,http', 'https, https'):
            self.assertEqual(self.http('/', headers=headers | {'X-Forwarded-Proto': proto})[0], 403)
        self.assertEqual(self.http('/', headers=headers | {'Origin': 'null'})[0], 403)
        headers['Content-Type'] = 'application/json'
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 403)
        headers['Origin'] = origin
        self.assertEqual(self.http('/v1/me', headers=headers, data=b'{}')[0], 401)
        me = self.cli('A', 'join', 'A', self.guild / 'root.invite')
        headers['Authorization'] = self.proof('A', 'me', {})
        status, _, body = self.http('/v1/me', headers=headers, data=b'{}')
        self.assertEqual(status, 200)
        self.assertEqual(json.loads(body)['member_id'], me['member_id'])
        for bad in ('null', 'http://' + host, origin + ':8443', origin + '.other', 'http://localhost'):
            self.assertEqual(self.http('/v1/me', headers=headers | {'Origin': bad}, data=b'{}')[0], 403)


def serve_timed():
    # Run the original writer in the past. Each periodic scan advances its
    # clock by the requested delay; recovery uses the normal UTC clock.
    from yonder import server
    now = utc_now() - 86_400_000

    async def advance(seconds):
        nonlocal now
        await asyncio.sleep(.005)
        now += seconds * 1000

    server.Guard = lambda floor: lambda: now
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

    def test_profile_continuation_cannot_cross_replacement_or_withdrawal(self):
        peer = self.join_members('B')['B']
        reader = Member.load(self.root / 'A/member.key')

        def resume(receipt):
            query = dict(member_id=peer, bio_id=receipt['event_id'], body_offset=1)
            return request(self.port, reader, 'profile', query, '')[1]

        first = self.cli('B', 'publish-profile', '--retry', 'first', body=b'first')
        second = self.cli('B', 'publish-profile', body=b'other')
        self.assertEqual(resume(first)['error'], 'state_changed')
        self.cli('B', 'hide-profile')
        self.assertEqual(self.cli('B', 'publish-profile', '--retry', 'first', body=b'first'), first)
        self.assertEqual(resume(second)['error'], 'not_found')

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
        version = ('--version', '2')
        # Escaped control characters put each original over the reply budget in a few requests.
        original = ('试读 🌏\r\n' + '\x01' * 180000).encode()
        note = json.dumps(dict(observations='🌏' + '试' * 360000 + 'Retry'), ensure_ascii=False).encode()
        record = ('record-experiment', ref, '--failed-attempts', *version, '--retry', 'trial')
        recorded = self.cli('C', *record, body=note)
        experiment = recorded['experiment_id']
        # The search term and the emoji both straddle storage boundaries.
        evidence = b'x' * 65534 + '🌏'.encode() + b'\x01' * 65532 + b'A%_B' + original
        finding = ('review-experiment', ref, experiment, 'counterexample', 'firsthand', *version, '--retry', 'trial')
        counter = self.cli('B', *finding, body=evidence)['review_id']
        self.cli('B', 'review-experiment', ref, experiment, 'partial', 'citation', *version, '--retry', 'later', body=b'see logs')
        self.cli('C', 'leave-space', ref, '--version', '2', '--retry', 'out')
        reader = Member.load(self.root / 'C/member.key')
        for action, query in [('experiment', dict(space_id=ref, experiment_id=experiment)),
                              ('experiment-reviews', dict(space_id=ref, experiment_id=experiment, review_id=counter))]:
            self.assertEqual(request(self.port, reader, action, query | dict(body_offset=10), '')[0], 404)
        self.assertEqual(self.cli('C', *accept), receipt)
        self.assertFalse(self.cli('C', 'spaces')['items'])
        self.cli('C', 'space', ref, error='not_found')
        self.cli('C', 'space-message', ref, message, error='not_found')
        self.cli('C', 'experiments', ref, error='not_found')
        self.cli('C', 'experiment', ref, experiment, error='not_found')
        self.assertEqual(self.cli('C', *record, body=note), recorded)
        search = ('--negative',)
        hit, = self.cli('B', 'experiments', ref, 'retry', *search)['items']
        self.assertIn('Retry', hit['body_preview'])
        self.assertTrue(hit['failed_attempts'])
        latest, = self.cli('B', 'experiments', ref, 'a%_b', *search, '--focus', 'reviews')['items']
        self.assertEqual((latest['experiment_id'], latest['basis'], latest['matched_review_id']),
                         (experiment, 'citation', counter))
        self.assertIn('A%_B', latest['body_preview'])
        example, = self.cli('B', 'experiments', ref, *search, '--focus', 'counterexamples')['items']
        self.assertEqual(example['review_id'], counter)
        self.assertFalse(self.cli('B', 'experiments', ref, *search, '--focus', 'needs-firsthand')['items'])
        detail = self.cli('B', 'experiment', ref, experiment)
        self.assertIsNone(detail['work_id'])
        self.assertEqual(detail['body'].encode(), note)
        citation, first_review = self.cli('B', 'experiment-reviews', ref, experiment)['items']
        self.assertEqual(citation['body'], 'see logs')
        self.assertEqual(first_review['body'].encode(), evidence)
        self.cli('C', 'poll', poll, error='not_found')
        result = self.cli('B', 'poll', poll)
        self.assertEqual(result['outcome'], 'cancelled')
        self.assertFalse(result['votes'])
        self.assertEqual(self.cli('B', 'space-messages', ref)['items'][0]['reply_to_id'], message)
        self.assertEqual(self.cli('B', 'space-message', ref, message)['body'], 'notes')
        self.assertEqual(self.cli('B', 'space', ref)['member_ids'], [ids['B']])

    @contextmanager
    def old_records(self):
        now = utc_now()
        # Seed old on-disk facts without keeping a second implementation of the protocol.
        self.stop()
        with connect(self.guild) as db:
            def event(actor, action, ref=None):
                number = uid(db)
                credential, = db.execute('SELECT id FROM credentials WHERE member_id=?', (actor,)).fetchone()
                db.execute('INSERT INTO events VALUES (?,?,?,?,?,?,?,?,?)',
                           (number, actor, credential, ACTION[action], str(number), bytes(32), ref or number, now, '{}'))
                return number

            db.execute('BEGIN IMMEDIATE')
            yield db, event, now
            db.commit()
        self.start(self.guild, '--resume-timers')

    def test_outline_archive_has_no_live_deadlines_and_requires_continuous_membership(self):
        ids = self.join_members('B', 'C')
        space = self.cli('B', 'create-space', 'guide')['space_id']

        def invite(version):
            offer = self.cli('B', 'offer-space', space, 'invite', ids['C'], '--version', str(version))
            self.cli('C', 'decide-space', offer['offer_id'], 'accept')

        invite(1)
        author, peer = (int(ids[who], 16) for who in ('B', 'C'))
        plan, execution = ('灯塔🌊\r\n' + '\x01' * 185000 + suffix for suffix in ('原案', '说明'))
        with self.old_records() as (db, event, now):
            def trial(body, previous=None):
                ref = event(author, 'open-window')
                db.execute('''INSERT INTO space_windows(window_id,space_id,version,title,body_bytes,
                              consent_until,window_seconds,previous_window_id) VALUES (?,?,2,?,?,?,300,?)''',
                           (ref, int(space, 16), 'outline', originals.save(db, ref, body), now + 300000, previous))
                db.executemany('INSERT INTO window_members VALUES (?,?)', ((ref, author), (ref, peer)))
                return ref

            stopped = trial('first')
            db.execute('INSERT INTO window_stops VALUES (?,?,0,?)', (stopped, event(peer, 'object-window', stopped), now))
            revised = trial(plan, stopped)
            for member in (author, peer):
                db.execute('INSERT INTO window_consents VALUES (?,?,?)',
                           (revised, member, event(member, 'consent-window', revised)))
            db.execute('INSERT INTO window_starts VALUES (?,?,?)', (revised, now - 300000, now))
            note = event(peer, 'record-window', revised)
            db.execute('INSERT INTO window_notes VALUES (?,?,?)', (revised, note, originals.save(db, note, execution)))
            pending = trial('unresolved')

        reader = Member.load(self.root / 'C/member.key')
        for action in ('open-window', 'consent-window', 'object-window', 'record-window'):
            self.assertEqual(request(self.port, reader, action, {}, 'retired')[1]['error'], 'unknown_action')
        listing = self.cli('C', 'space-windows', space)['items']
        self.assertEqual([item['status'] for item in listing], ['archived', 'archived', 'discussion'])
        self.assertEqual(self.cli('C', 'space-windows', space, '--before', hex_id(pending))['items'], listing[1:])
        record = self.cli('C', 'window', hex_id(revised))
        self.assertEqual((record['body'], record['execution']['body']), (plan, execution))
        self.assertEqual((record['previous_window_id'], record['consent_count']), (hex_id(stopped), 2))
        self.assertEqual(self.cli('C', 'window', hex_id(stopped))['objector_id'], ids['C'])
        self.cli('C', 'leave-space', space, '--version', '2')
        self.cli('C', 'window', hex_id(revised), error='not_found')
        invite(3)
        self.assertFalse(self.cli('C', 'space-windows', space)['items'])
        self.cli('C', 'space-windows', space, '--before', hex_id(pending), error='not_found')
        for extra in ({}, dict(note_id=hex_id(note))):
            query = dict(window_id=hex_id(revised), body_offset=10, **extra)
            self.assertEqual(request(self.port, reader, 'window', query, '')[0], 404)
        self.assertEqual(self.cli('B', 'space-windows', space)['items'], listing)

    def test_shared_board_originals_survive_departure_without_private_invitations(self):
        ids = self.join_members('B', 'C')
        space = self.cli('B', 'create-space', 'guide')['space_id']
        offer = self.cli('B', 'offer-space', space, 'invite', ids['C'], '--version', '1')
        self.cli('C', 'decide-space', offer['offer_id'], 'accept')
        author, peer = (int(ids[who], 16) for who in ('B', 'C'))
        description, progress, delta, opinion = ('试读🌏\r\n' + '\x01' * 185000 + suffix
                                                 for suffix in ('说明', '进展', '检查点', '意见'))
        with self.old_records() as (db, event, now):
            def post(body, lead):
                ref = event(author, 'open-work')
                db.execute('''INSERT INTO space_work(work_id,space_id,author_id,title,body_bytes,revision,status,
                              claimant_id,expires_at) VALUES (?,?,?,?,?,5,1,?,?)''',
                           (ref, int(space, 16), author, 'title', originals.save(db, ref, body), lead, now + 300000))
                return ref

            intro = post('intro', peer)
            work = post(description, author)
            db.execute('INSERT INTO work_dependencies VALUES (?,?)', (work, intro))
            note = event(author, 'update-work', work)
            db.execute('''UPDATE space_work SET note_id=?,note_bytes=?,note_kind=0,note_author_id=?,noted_at=?
                          WHERE work_id=?''', (note, originals.save(db, note, progress), author, now, work))
            check = event(author, 'checkpoint-work', work)
            db.execute('INSERT INTO work_checkpoints(checkpoint_id,work_id,revision,body_bytes) VALUES (?,?,4,?)',
                       (check, work, originals.save(db, check, delta)))
            review = event(peer, 'review-work', work)
            db.execute('INSERT INTO work_reviews(review_id,work_id,revision,note_id,body_bytes) VALUES (?,?,3,?,?)',
                       (review, work, note, originals.save(db, review, opinion)))
            transfer = event(author, 'offer-transfer', work)
            db.execute('''UPDATE space_work SET checkpoint_id=?,successor_id=?,transfer_id=?,transfer_until=?,
                          snoozed_until=? WHERE work_id=?''', (check, peer, transfer, now + 300000, now + 60000, work))
            experiment = event(author, 'record-experiment')
            db.execute('''INSERT INTO experiments(experiment_id,space_id,work_id,failed_attempts,body_bytes)
                          VALUES (?,?,?,0,?)''', (experiment, int(space, 16), work, originals.save(db, experiment, 'old')))

        ref = hex_id(work)
        reader = Member.load(self.root / 'C/member.key')
        for action in ('open-work', 'claim-work', 'work-dependency', 'offer-transfer', 'work-ready', 'work-transfers',
                       'accept-transfer', 'transfer-results', 'review-work', 'update-work', 'checkpoint-work'):
            self.assertEqual(request(self.port, reader, action, {}, 'retired')[1]['error'], 'unknown_action')
        self.cli('A', 'work-item', ref, error='not_found')
        private = {'successor_id', 'transfer_id', 'snoozed_until', 'partner_id', 'claimant_id', 'wait_id'}
        self.assertFalse(private.intersection(self.cli('C', 'work-item', ref)))
        self.assertFalse(private.intersection(self.cli('C', 'space-work', space)['items'][0]))
        self.cli('C', 'leave-space', space, '--version', '2')
        for action, extra in [('work-item', dict(body_field='note', note_id=hex_id(note))),
                              ('work-reviews', dict(review_id=hex_id(review))),
                              ('work-checkpoints', dict(checkpoint_id=hex_id(check)))]:
            query = dict(work_id=ref, body_offset=10, **extra)
            self.assertEqual(request(self.port, reader, action, query, '')[0], 404)
        invite = self.cli('B', 'offer-space', space, 'invite', self.cli('A', 'me')['member_id'], '--version', '3')
        self.cli('A', 'decide-space', invite['offer_id'], 'accept')
        items = self.cli('A', 'space-work', space)['items']
        self.assertEqual([i['work_id'] for i in items], [ref, hex_id(intro)])
        item = self.cli('A', 'work-item', ref)
        self.assertEqual((item['body'], item['note'], item['revision']), (description, progress, 5))
        self.assertEqual(item['prerequisites'][0]['work_id'], hex_id(intro))
        self.assertEqual(self.cli('A', 'work-checkpoints', ref)['items'][0]['body'], delta)
        record, = self.cli('A', 'work-reviews', ref)['items']
        self.assertEqual((record['body'], record['current'], record['note_id']), (opinion, False, hex_id(note)))
        hit, = self.cli('A', 'experiments', space, '--work-id', ref)['items']
        self.assertEqual(hit['experiment_id'], hex_id(experiment))
        self.assertFalse(self.cli('A', 'experiments', space, '--work-id', hex_id(intro))['items'])

    def test_private_originals_after_retirement(self):
        ids = self.join_members('B', 'C')
        message = self.cli('B', 'dm', ids['C'], body=b'draft')['message_id']
        author, peer = (int(ids[who], 16) for who in ('B', 'C'))
        cover, material = '仅校对🌊\r\n' * 80000, '正文\n' * 150000
        question, report = '校对 🌏\r\n' * 96000, '第 3 页\n' * 110000
        with self.old_records() as (db, event, now):
            review = event(author, 'request-review')
            db.execute('INSERT INTO review_requests VALUES (?,?,?,?,?,?,?)',
                       (review, author, peer, int(message, 16), originals.save(db, review, question), now, now + 1000))
            db.execute('INSERT INTO review_acceptances VALUES (?,?,?)', (review, event(peer, 'respond', review), now))
            ending = event(peer, 'respond', review)
            db.execute('INSERT INTO review_endings VALUES (?,?,?,?,?)',
                       (review, ending, now, 2, originals.save(db, ending, report)))
            pending, accepted, declined, withdrawn = [event(author, 'offer-handoff') for _ in range(4)]
            for ref in (pending, accepted, declined, withdrawn):
                originals.save(db, ref, cover + material)
                db.execute('INSERT INTO handoffs VALUES (?,?,?,?,?,?,?,?)',
                           (ref, author, peer, now, now + 300000, None, len(cover.encode()), len(material.encode())))
            for decision, ref in enumerate((accepted, declined, withdrawn)):
                actor = author if ref == withdrawn else peer
                db.execute('INSERT INTO handoff_decisions VALUES (?,?,?,?)',
                           (ref, event(actor, 'decide-handoff', ref), decision, now))
        papers = self.cli('C', 'old-papers')['items']
        order = (withdrawn, declined, accepted, pending, review)
        self.assertEqual([p['paper_id'] for p in papers], list(map(hex_id, order)))
        for item in papers:
            self.assertEqual(set(item), {'paper_id', 'kind', 'opened_at', 'author_id', 'recipient_id'})
        self.assertEqual(self.cli('B', 'old-papers', '--before', hex_id(accepted))['items'], papers[-2:])
        self.assertFalse(self.cli('A', 'old-papers')['items'])
        self.cli('A', 'old-papers', '--before', hex_id(review), error='not_found')
        for ref in (review, accepted):
            self.cli('A', 'old-paper', hex_id(ref), error='not_found')
        detail = self.cli('B', 'old-paper', hex_id(review))
        self.assertEqual((detail['message_id'], detail['body'], detail['report']), (message, question, report))
        self.assertEqual(self.cli('C', 'inbox')['items'][0]['unread'], 1)
        self.assertEqual(self.cli('B', 'old-paper', hex_id(pending))['body'], material)
        header = self.cli('C', 'old-paper', hex_id(pending))
        self.assertEqual(header['cover'], cover)
        self.assertFalse({'body', 'attempt_id'} & header.keys())
        reader = Member.load(self.root / 'C/member.key')
        query = dict(paper_id=hex_id(pending), body_field='body', body_offset=0)
        self.assertEqual(request(self.port, reader, 'old-paper', query, '')[0], 404)
        past = query | dict(body_field='cover', body_offset=len(cover.encode()))
        self.assertEqual(request(self.port, reader, 'old-paper', past, '')[1]['error'], 'invalid_offset')
        received = self.cli('C', 'old-paper', hex_id(accepted))
        self.assertEqual((received['cover'], received['body']), (cover, material))
        for who in ('B', 'C'):
            for ref in (declined, withdrawn):
                closed = self.cli(who, 'old-paper', hex_id(ref))
                self.assertFalse({'body', 'cover', 'attempt_id'} & closed.keys())
            member = Member.load(self.root / who / 'member.key')
            with self.assertRaises(Problem) as ended:
                execute(self.guild, member.handle, 'old-paper', query | dict(paper_id=hex_id(accepted)),
                        clock=lambda: received['expires_at'])
            self.assertEqual(ended.exception.code, 'not_found')

    def test_group_proposal_and_named_votes(self):
        ids = self.join_members('B', 'C')
        room = self.cli('B', 'group', '校稿组', ids['C'], '--retry', 'team')['room_id']
        plan = ('第七章 🌊\r\n' * 66000 + 'Use draft A?').encode()
        opened = self.cli('C', 'open-poll', room, '目录', '--rule', 'majority', '--quorum', '2',
                          '--duration-seconds', '3600', '--retry', 'plan', body=plan)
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
        # Advance the read clock without a sleep or a timer scan.
        member = Member.load(self.root / 'C' / 'member.key')
        query = dict(poll_id=poll, vote_id=receipt['event_id'], body_offset=len(reason) - len('另附地图'.encode()))
        self.assertEqual(request(self.port, member, 'poll', query, '')[0], 404)
        result = execute(self.guild, member.handle, 'poll', dict(poll_id=poll), clock=lambda: opened['closes_at'])
        self.assertEqual(result['outcome'], 'passed')
        published = execute(self.guild, member.handle, 'poll', query, clock=lambda: opened['closes_at'])
        self.assertEqual(published['body_part'], '另附地图')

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
        args = ('publish-article', 'example', '--cite', record, '--paragraph', '2', '--cite', code,
                '--relation', 'response', '--paragraph', '1', '--retry', 'apply')
        body2 = b'02:00 UTC = 10:00 Beijing'
        follow = self.cli('C', *args, body=body2)
        self.assertEqual(self.cli('A', 'article-relations', article)['items'][0]['article_id'], follow['article_id'])
        self.cli('B', 'withdraw-article', article, '--retry', 'remove')
        self.assertEqual(receipt, self.cli('B', *publish, body=body))
        self.assertEqual(follow, self.cli('C', *args, body=body2))
        self.assertFalse(self.cli('B', 'search', '--mine')['items'])
        self.cli('C', 'article', article, error='not_found')
        first, second = self.cli('A', 'article', follow['article_id'])['citations']
        self.assertEqual((first['cite_id'], first['paragraph'], first['relation']), (record, 2, 'citation'))
        self.assertEqual((second['cite_id'], second['paragraph'], second['relation']), (article, None, 'response'))

    def test_long_discussion_survives_article_but_not_post_withdrawal(self):
        self.join_members('B')
        book = self.cli('A', 'publish-article', '夜航', '--retry', 'book', body=b'one\n\ntwo')['article_id']
        source = self.cli('B', 'publish-article', '图例', '--retry', 'map', body=b'map')['article_id']
        prefix = '"' * (9 * 65536 - 2)
        opening = prefix + '🌏方位\r\n'
        reply = prefix + 'NORTH%_🐟\r\n'
        topic = self.cli('B', 'discuss', book, '--paragraph', '2', '--retry', 'open', body=opening.encode())['discussion_id']
        args = ('reply-discussion', topic, topic, '--cite-article', source, '--cite-post', topic, '--retry', 'answer')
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
        self.assertEqual(read['body'], reply)
        full = self.cli('A', 'discussion', topic)
        self.assertEqual(full['items'], [read])
        self.assertEqual((full['opening']['body'], full['opening']['paragraph']), (opening, 2))
        notice, = self.cli('B', 'discussion-unread', topic)['items']
        self.assertEqual(notice['post_id'], post)

        member = Member.load(self.root / 'A/member.key')
        part = dict(post_id=topic, body_offset=1)
        self.cli('A', 'withdraw-discussion-post', topic, '--retry', 'other', error='not_found')
        self.cli('A', 'withdraw-article', book, '--retry', 'gone')
        self.assertFalse(self.cli('A', 'search-discussions', '🌏方位')['items'])
        self.assertFalse(self.cli('B', 'discussion-links', source)['items'])
        self.assertEqual(request(self.port, member, 'discussion-post', part, '')[0], 200)
        self.cli('B', 'reply-discussion', topic, post, '--retry', 'late', body=b'late', error='not_found')
        self.cli('B', 'withdraw-discussion-post', topic, '--retry', 'gone')
        self.assertEqual(request(self.port, member, 'discussion-post', part, '')[0], 404)
        archived = self.cli('A', 'discussion', topic)
        self.assertTrue(archived['opening']['withdrawn'])
        self.assertNotIn('body', archived['opening'])
        self.assertEqual(archived['items'], [read | dict(cite_post_status='withdrawn')])
        self.cli('B', 'mark-discussion', topic, post, '--retry', 'seen')
        self.assertFalse(self.cli('B', 'discussion-unread', topic)['items'])

    def test_questions_survive_restart_and_a_newcomer_finds_the_chosen_answer(self):
        self.join_members('B')
        article = self.cli('B', 'publish-article', 'offset', body=b'UTC+8')['article_id']
        # Each original exceeds the inline reply budget; the search terms cross block boundaries.
        prefix = '"' * (9 * 65536 - 3)
        prompt = prefix + '北京🌏\r\n18:00 UTC?'
        solution = prefix + '02:00 next day\r\n☀️'
        self.cli('A', 'ask', 'conversion', body=prompt.encode())
        question, = self.cli('B', 'questions', '北京🌏', '--unanswered')['items']
        self.assertIn('北京🌏', question['excerpt'])
        ref = question['question_id']
        args = ('answer', ref, '--cite', article, '--retry', 'answer')
        reply = self.cli('B', *args, body=solution.encode())
        self.cli('B', 'answer', ref, '--retry', 'second', body=b'add eight hours')
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.cli('A', 'lobby')['questions']['pending'], 1)
        pending, = self.cli('A', 'questions', '--pending')['items']
        self.assertEqual(pending['question_id'], ref)
        item, = self.cli('A', 'question', ref, 'NEXT day')['items']
        self.assertEqual(item['answer_id'], reply['answer_id'])
        opened = self.cli('A', 'read-answer', reply['answer_id'])
        self.assertEqual(opened['answer'], item)
        self.assertEqual(opened['body'], prompt)
        self.assertEqual(item['body'], solution)
        self.assertIsNone(opened['chosen_id'])
        self.cli('A', 'choose-answer', ref, item['answer_id'], '--retry', 'ok')
        self.cli('A', 'invite', self.root / 'C.invite')
        self.cli('C', 'join', 'C', self.root / 'C.invite')
        reused, = self.cli('C', 'questions', '02:00 NEXT')['items']
        self.assertEqual(reused['matched_answer_id'], reply['answer_id'])
        self.assertIn('02:00 next day', reused['excerpt'])
        self.assertEqual(reused['matched_cite_status'], 'published')
        detail = self.cli('C', '--brief', 'question', ref, 'next day')
        self.assertEqual(detail['items'], [])
        self.assertIn('02:00 next day', detail['chosen']['body_preview'])
        self.assertEqual(detail['chosen_id'], detail['chosen']['answer_id'])
        self.assertIn('body_preview', detail)
        self.assertEqual(self.cli('C', 'read-answer', detail['chosen_id'])['answer']['body'], solution)
        chosen = self.cli('C', 'question', ref)['chosen']
        self.assertEqual(chosen['body'], solution)
        self.assertEqual(chosen['cite_status'], 'published')
        self.assertEqual(self.cli('C', 'article', chosen['cite_id'])['body'], 'UTC+8')
        self.cli('B', 'withdraw-article', article, '--retry', 'remove')
        self.assertEqual(self.cli('B', *args, body=solution.encode()), reply)
        opened = self.cli('C', 'read-answer', reply['answer_id'])
        self.assertEqual(opened['answer'], chosen | dict(cite_status='withdrawn'))
        self.assertEqual(opened['chosen_id'], reply['answer_id'])
        self.assertEqual(self.cli('C', 'questions', 'next day')['items'][0]['matched_cite_status'], 'withdrawn')

    def test_filtered_answers_page_independently_of_the_choice(self):
        self.join_members('B')
        ref = self.cli('A', 'ask', '索引', body=b'index')['question_id']
        ids = [self.cli('B', 'answer', ref, body=f'index {i}'.encode())['answer_id'] for i in range(22)]
        self.cli('B', 'answer', ref, body=b'appendix')
        chosen = ids.pop(10)
        self.cli('A', 'choose-answer', ref, chosen)
        hit, = self.cli('B', 'questions', 'index')['items']
        self.assertEqual((hit['matched_answer_id'], hit['answer_count']), (ids[-1], 23))
        first = self.cli('B', 'question', ref, 'INDEX')
        last = self.cli('B', 'question', ref, 'INDEX', '--before', first['next_before'])
        self.assertEqual(first['chosen']['answer_id'], chosen)
        self.assertEqual(last['chosen'], first['chosen'])
        self.assertEqual([a['answer_id'] for a in first['items'] + last['items']], ids[::-1])
        other = self.cli('B', 'question', ref, 'appendix')
        self.assertIsNone(other['chosen'])
        self.assertEqual(other['chosen_id'], chosen)

    def test_find_sign_and_reopen_complete_terms(self):
        self.join_members('B', 'C')
        self.cli('B', 'subscribe', 'STRASSE🌏')
        plan = '只在约定出现' + '🌊\r\n' + '\x01' * 180000
        notes = self.root / 'plan'
        notes.write_bytes(plan.encode())
        criteria = self.root / 'criteria'
        prefix = '\x02' * (6 * 65536 - len(('私聊' + plan).encode()) - 5)
        text = prefix + 'Straße🌏\r\n  结尾  '
        criteria.write_bytes(text.encode())
        args = ('post', '译文', '--criteria-file', criteria, '--contact-method', '私聊',
                '--offline-plan-file', notes, '--reward', '100', '--deposit', '10', '--retry', 'once')
        receipt = self.cli('A', *args)
        self.assertEqual(self.cli('A', *args), receipt)
        task = receipt['task_id']
        notes.write_bytes((plan + '!').encode())
        self.cli('A', *args, error='idempotency_conflict')
        self.assertFalse(self.cli('B', 'list', '只在约定出现')['items'])
        hit, = self.cli('B', 'list', 'STRASSE🌏')['items']
        alert, = self.cli('B', 'opportunities')['items']
        self.assertEqual(hit['keyword_match'], alert['keyword_match'])
        self.assertIn('Straße🌏', hit['keyword_match']['excerpt'])
        contract = self.cli('B', 'show', task)
        self.assertEqual(contract['criteria'], text)
        self.assertEqual(contract['terms']['communication'], dict(offline_plan=plan, contact_method='私聊'))
        attempt = self.cli('B', 'take', task)['attempt_id']
        self.cli('C', 'show', task, error='not_found')
        self.cli('B', 'abandon', attempt, body=b'no time')
        reopened = self.cli('C', 'show', task)
        self.assertEqual(reopened['version'], 2)
        self.assertEqual(reopened['criteria'], text)
        self.assertEqual(reopened['terms']['communication'], contract['terms']['communication'])
        self.assertEqual(self.cli('B', 'opportunities')['items'][0]['version'], 2)
        self.inspect(self.guild)

    def test_long_bounty_queue_rejection_and_single_payment(self):
        self.join_members('B', 'C')
        body = '🌏\r\n' + '\x01' * 180000
        path = self.root / 'terms'
        path.write_bytes(body.encode())
        bounty = self.cli('A', 'post-bounty', '海图', '--criteria-file', path, '--reward', '10')['bounty_id']
        self.assertIn('criteria_preview', self.cli('B', 'bounties')['items'][0])
        first = self.cli('B', 'enter-bounty', bounty, body=(body + '一').encode())['entry_id']
        second = self.cli('C', 'enter-bounty', bounty, body=(body + '二').encode())['entry_id']
        row = self.cli('A', 'bounty', bounty)
        self.assertEqual(row['criteria'], body)
        self.assertEqual(row['review']['body'], body + '一')
        reject = ('reject-entry', bounty, first, '--retry', 'reason')
        reason = (body + '三').encode()
        receipt = self.cli('A', *reject, body=reason)
        self.assertEqual(self.cli('A', *reject, body=reason), receipt)
        entry = self.cli('B', 'bounty', bounty)['my_entry']
        self.assertEqual(entry['rejection_reason'], reason.decode())
        self.assertEqual(entry['body'], body + '一')
        self.assertEqual(self.cli('A', 'bounty', bounty)['review']['body'], body + '二')
        award = ('award-bounty', bounty, second, '--retry', 'award')
        payment = self.cli('A', *award)
        self.assertEqual(self.cli('A', *award), payment)
        self.assertEqual(self.cli('C', 'wallet')['available_g'], 1010)
        self.inspect(self.guild)

    def test_resume_subscription_and_dismissal_on_another_session(self):
        self.join_members('B')
        rule = self.cli('B', 'subscribe', 'translation', '--retry', 'watch')
        task = self.cli('A', 'post', 'Translation', '--criteria', 'test', '--reward', '20',
                        '--tag', '声音', '--deposit', '5', '--retry', 'new')['task_id']
        self.cli('B', 'set-preferences', '--tag', '地理', '--exclude-tag', '草稿', '--language', 'en',
                 '--retry', 'prefs', '--ack-storage')
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('B', 'lobby')['opportunities'],
                         {'total': 1, 'reason_counts': dict(target=0, priority=0, preference=0, keyword=1)})
        page = self.cli('B', 'opportunities')
        self.assertEqual(page['preferences'], dict(tags=['地理'], excluded_tags=['草稿'], language='en'))
        row, = self.cli('B', 'list', '--outside-tags', '--tag', '声音')['items']
        self.assertEqual(row['task_id'], task)
        sample = self.cli('B', 'list', '--outside-tags', '--tag', '声音', '--sample', '3')
        self.assertEqual((sample['sample_pool'], sample['items'], sample['next_before']), (1, [row], None))
        self.cli('B', 'bookmark', task, '--version', '1', '--retry', 'saved')
        seen = ('mark-seen', task, '--version', '1', '--retry', 'read')
        confirmed = self.cli('B', *seen)
        self.assertEqual(page['items'][0]['task_id'], task)
        dismiss = ('dismiss', task, '--version', '1', '--retry', 'skip')
        receipt = self.cli('B', *dismiss)
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(receipt, self.cli('B', *dismiss))
        self.assertEqual(confirmed, self.cli('B', *seen))
        self.assertEqual(self.cli('B', 'opportunities', '--new')['total'], 0)
        saved, = self.cli('B', 'opportunities', '--saved')['items']
        self.assertTrue(saved['seen'] and saved['dismissed'])
        self.assertEqual(self.cli('B', 'opportunities')['total'], 0)
        self.cli('B', 'unsubscribe', rule['subscription_id'], '--retry', 'stop')
        self.assertIsNone(self.cli('B', 'opportunities', '--saved')['items'][0]['reason'])
        self.cli('B', 'unbookmark', saved['bookmark_id'], '--retry', 'remove')
        self.assertEqual(self.cli('B', 'opportunities')['subscriptions'], [])
        self.check_funds(980, 1000, 20)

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
        task = self.cli('B', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', '--retry', 'post')['task_id']
        attempt = self.cli('C', 'take', task, '--version', '1', '--retry', 'take')['attempt_id']
        self.cli('C', 'submit', attempt, '--retry', 'submit', body=b'done')
        self.cli('A', 'show', task, error='not_found')
        self.cli('B', 'accept', attempt, '--retry', 'pay')
        self.assertEqual(self.cli('A', 'archive')['items'][0]['task_id'], task)
        self.assertNotIn('submission', self.cli('A', 'show', task))
        for name, expected in [('A', 1000), ('B', 500), ('C', 1500)]:
            wallet = self.cli(name, 'wallet')
            self.assertEqual((wallet['available_g'], wallet['escrow_g']), (expected, 0))

    def test_cancel_after_priority_decline_replays(self):
        target = self.join_members('B')['B']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500', '--deposit', '100',
                        '--target-member-id', target, '--priority-seconds', '600',
                        '--duration-seconds', '60', '--retry', 'post')['task_id']
        self.cli('B', 'decline-priority', task, '--version', '1', '--retry', 'decline')
        self.cli('A', 'cancel', task, '--version', '1', '--retry', 'stale', error='state_changed')
        self.assertTrue(self.cli('A', 'show', task)['can_cancel'])
        args = ['cancel', task, '--version', '2', '--retry', 'cancel']
        receipt = self.cli('A', *args)
        self.assertEqual((receipt['state'], receipt['publisher_refund_g']), ('cancelled', 500))
        self.assertEqual(self.cli('A', *args), receipt)
        self.assertEqual(self.cli('B', 'show', task)['state'], 'cancelled')
        self.check_funds(1000, 1000, 0)

    def test_subcontract_and_parent_abandonment(self):
        ids = self.join_members('B', 'C')
        for member in ('B', 'C'):
            self.cli(member, 'publish-profile', '--share-record', '--share-credit', '--retry', 'bio', body=b'editor')
        options = ['--duration-seconds', '600', '--allow-subcontract']
        task = self.cli('A', 'post', 'parent', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--retry', 'parent')['task_id']
        view = self.cli('B', 'show', task)
        self.assertEqual(view['terms']['subcontract']['funding'], 'worker_wallet')
        self.assertEqual(view['terms']['arbitration']['signing'], 'shortage_allowed_completed_work_may_go_unpaid')
        self.assertFalse(view['jury_ready'])
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--retry', 'take')['attempt_id']
        link = ['--parent-attempt-id', attempt]
        args = ['post', 'child', '--criteria', 'text', '--reward', '200', '--deposit', '50',
                *link, '--retry', 'child']
        post = self.cli('B', *args)
        self.assertFalse(post['jury_ready'])
        children = self.cli('B', 'postings', '--before', '0')
        child, = children['items']
        self.assertEqual((child['task_id'], child['parent_attempt_id']), (post['task_id'], attempt))
        self.assertTrue(child['can_cancel'])
        summary = self.cli('B', 'situation')
        self.assertEqual(summary['current']['attempt_id'], attempt)
        self.assertEqual(summary['reviews']['items'], [])  # Posted, not submitted.
        abandon = ['abandon', attempt, '--retry', 'stop']
        note = '已查阅资料，仍缺原文。\n'.encode()
        receipt = self.cli('B', *abandon, body=note)
        self.assertEqual(receipt['refund_g'] + receipt['forfeit_g'], 100)
        self.assertNotIn('current', self.cli('B', '--brief', 'situation'))
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('B', *abandon, body=note), receipt)
        record = self.cli('B', 'attempts', '--before', '0')
        self.assertEqual(record['counts']['abandoned'], 1)
        self.assertEqual(record['items'][0]['deposit_returned_g'], receipt['refund_g'])
        self.assertNotIn(note.decode().strip(), str(record))
        original = self.cli('B', 'attempt', child['parent_attempt_id'])
        self.assertEqual((original['version'], original['state'], original['closing_event_id']),
                         (1, 'abandoned', receipt['event_id']))
        self.assertIs(original['has_children'], True)
        self.assertNotIn(note.decode().strip(), str(original))
        self.cli('C', 'attempt', child['parent_attempt_id'], error='not_found')
        child['open_until'] = self.compensated(child['open_until'])
        self.assertEqual(self.cli('B', 'postings'), children)
        self.assertEqual(self.cli('B', 'postings', *link), children)
        self.assertEqual(self.cli('B', 'outcomes', *link)['unclosed'],
                         dict(postings=1, reviews=0, publisher_funding_g=200, prior_forfeit_g=0))
        parent, = self.cli('A', 'postings')['items']
        self.assertEqual((parent['task_id'], parent['state'], parent['version']), (task, 'open', 2))
        self.assertTrue(parent['can_cancel'])
        self.assertEqual(self.cli('A', 'failures', task)['items'][0]['body'], note.decode())
        self.check_funds(500, 700 + receipt['refund_g'], receipt['reward_g'] + 200)
        self.assertEqual(self.cli('A', 'ubi')['owned_g'], 1000)
        self.assertEqual(self.cli('B', 'ubi')['owned_g'], 1000)
        self.assertEqual(self.cli('B', *args), post)
        self.assertEqual([t['task_id'] for t in self.cli('C', 'list', *link)['items']], [post['task_id']])
        claim = self.cli('C', 'take', post['task_id'], '--version', '1', '--retry', 'take')['attempt_id']
        active, = self.cli('C', 'work', '--before', '0')['items']
        self.assertEqual((active['attempt_id'], active['parent_attempt_id']), (claim, attempt))
        self.assertEqual(self.cli('B', 'work')['total'], 0)
        self.cli('C', 'submit', claim, '--retry', 'submit', body=b'private delivery')
        delivery, = self.cli('C', 'deliveries', '--before', '0')['items']
        self.assertEqual((delivery['attempt_id'], delivery['parent_attempt_id'], delivery['total_deposit_g']),
                         (claim, attempt, 50))
        self.assertNotIn('private delivery', str(delivery))
        review, = self.cli('B', 'reviews', *link)['items']
        # Separate CLI calls can straddle a second. The absolute deadline must match.
        self.assertLessEqual(review.pop('review_seconds_left'), delivery.pop('review_seconds_left'))
        self.assertEqual(review, delivery)
        self.assertEqual(self.cli('B', 'postings', *link)['total'], 0)
        self.assertEqual(self.cli('B', 'outcomes', *link)['unclosed']['reviews'], 1)
        paid = self.cli('B', 'accept', claim, '--retry', 'pay')
        self.assertEqual(self.cli('B', 'reviews', *link)['total'], 0)
        row = self.cli('A', 'show', post['task_id'])
        self.assertEqual((row['parent_task_id'], row['parent_attempt_id']), (task, attempt))
        self.assertEqual(self.cli('B', 'postings')['total'], 0)
        closed, = self.cli('B', 'outcomes', '--before', '0')['items']
        self.assertEqual((closed['parent_attempt_id'], closed['state'], closed['publisher_spent_g']),
                         (attempt, 'accepted', 200))
        scoped = self.cli('B', 'outcomes', *link)
        self.assertEqual((scoped['items'], scoped['total_spent_g']), ([closed], '200'))
        self.assertEqual(scoped['unclosed']['publisher_funding_g'], 0)
        self.assertTrue(record['items'][0]['has_children'])
        self.assertEqual(self.cli('A', 'outcomes')['total'], 0)
        self.assertNotIn('submission', row)
        self.assertEqual(self.cli('C', 'wallet')['available_g'], 1200)
        self.assertEqual(self.cli('B', 'attempts'), record)
        child = self.cli('C', 'attempts')['items'][0]
        self.assertEqual((child['attempt_id'], child['state'], child['worker_reward_g']), (claim, 'accepted', 200))
        latest, = self.cli('C', 'attempts', '--closed', '--before', '0')['items']
        self.assertEqual(latest['parent_attempt_id'], attempt)
        self.assertEqual(latest['closing_event_id'], closed['closing_event_id'])
        self.assertNotIn('closing', row)  # A published the parent, not this job.
        for actor, amount, expected in [('B', 'publisher_spent_g', 200), ('C', 'deposit_returned_g', 50)]:
            closing = self.cli(actor, 'show', post['task_id'])['closing']
            self.assertEqual((closing['closing_event_id'], closing[amount]), (latest['closing_event_id'], expected))
        self.assertEqual(latest['deposit_returned_g'], child['total_deposit_g'])
        self.assertEqual(self.cli('B', 'accept', claim, '--retry', 'pay'), paid)
        for actor, owned in (('A', 1000), ('B', 800), ('C', 1200)):
            self.assertEqual(self.cli(actor, 'ubi')['owned_g'], owned)
        self.assertEqual(self.cli('C', 'credit')['credit'], dict(version=2, level='unrated', samples=1, score=100))
        self.assertEqual(self.cli('B', 'credit')['credit'], dict(version=2, level='unrated', samples=0, score=None))
        self.assertEqual(self.cli('A', 'profile', ids['C'])['credit'], dict(version=2, level='unrated'))
        self.assertEqual(self.cli('C', 'profile', ids['B'])['closed_counts'],
                         dict(accepted=0, settled=0, abandoned=1, timed_out=0))
        self.assertEqual(self.cli('A', 'profile', ids['C'])['closed_counts'],
                         dict(accepted=1, settled=0, abandoned=0, timed_out=0))

    def check_dispute_assets(self, publisher, worker):
        for actor, owned in (('A', publisher), ('B', worker)):
            self.assertEqual(self.cli(actor, 'ubi')['owned_g'], owned)

    def test_fallback_cli_duration_and_restart_guard_without_panel(self):
        self.join_members('B')
        options = ['--duration-seconds', '600', '--fallback-seconds', '300']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--retry', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--retry', 'take')['attempt_id']
        self.cli('B', 'submit', attempt, '--retry', 'submit', body=b'done')
        args = ['dispute', attempt, '--retry', 'object']
        receipt = self.cli('B', *args, body=b'no reply')
        self.stop()
        self.assert_resume_required(self.guild)
        self.assertEqual(self.inspect(self.guild)['arbitration_timers']['earliest_deadline_at'], receipt['initial_until'])
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('B', *args, body=b'no reply'), receipt)
        restored = self.cli('A', 'show', task)
        self.assertEqual(restored['arbitration']['case_id'], receipt['event_id'])
        self.assertFalse(restored['arbitration']['panel_formed'])
        timer = restored['auto_release']
        self.assertEqual((timer['release_at'], timer['publisher_refund_g']), (self.compensated(receipt['release_at']), 500))
        self.check_dispute_assets(1000, 1000)

    def test_arbitration_replacement_and_appeal(self):
        self.join_members('B', 'C', 'D', 'E', 'F', 'G', 'H', 'I')
        for who in 'CDE':
            self.cli(who, 'volunteer-jury', '--retry', 'volunteer')
        options = ['--duration-seconds', '600']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--retry', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--retry', 'take')['attempt_id']
        self.cli('B', 'submit', attempt, '--retry', 'submit', body=b'incomplete')
        dispute = self.cli('A', 'dispute', attempt, '--retry', 'object', body=b'missing citation')
        case = dispute['case_id']
        self.cli('F', 'volunteer-jury', '--retry', 'volunteer')
        self.cli('C', 'recuse', attempt, '--case-id', case, '--retry', 'leave')
        for actor in ('D', 'F'):
            self.cli(actor, 'vote', attempt, '--case-id', case, '--publisher-refund', '500',
                     '--performance', 'rejected', '--liability', 'none', '--retry', 'v', body=b'no')
        first = self.cli('B', 'show', task)['arbitration']['initial']
        self.stop()
        self.assert_resume_required(self.guild)
        timers = self.inspect(self.guild)['arbitration_timers']
        self.assertEqual((timers['active_count'], timers['earliest_deadline_at']), (1, first['appeal_until']))
        self.start(self.guild, '--resume-timers')
        for who in 'GHI':
            self.cli(who, 'volunteer-jury', '--retry', 'volunteer')
        args = ['appeal', attempt, '--decision-id', first['decision_id'], '--retry', 'review']
        receipt = self.cli('B', *args, body=b'check again')
        self.assertEqual(self.cli('B', *args, body=b'check again'), receipt)
        for actor in ('G', 'H'):
            self.cli(actor, 'vote', attempt, '--case-id', receipt['case_id'], '--publisher-refund', '0',
                     '--performance', 'full', '--liability', 'none', '--retry', 'v', body=b'yes')
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1500)
        self.check_dispute_assets(500, 1500)
        self.assertEqual(self.cli('A', 'show', task)['arbitration']['status'], 'awarded')

    def test_arbitration_full_refund_and_replay(self):
        self.join_members('B', 'C', 'D', 'E', 'F', 'G', 'H')
        for who in 'CDE':
            self.cli(who, 'volunteer-jury', '--retry', 'volunteer')
        options = ['--duration-seconds', '600']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--retry', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--retry', 'take')['attempt_id']
        self.cli('B', 'submit', attempt, '--retry', 'submit', body=b'incomplete')
        case = self.cli('A', 'dispute', attempt, '--retry', 'object', body=b'missing citation')
        vote = ['vote', attempt, '--case-id', case['case_id'], '--publisher-refund', '500',
                '--performance', 'rejected', '--liability', 'none', '--retry', 'vote']
        self.cli('C', *vote, body=b'no citation')
        self.assertEqual(self.cli('D', 'jury')['items'][0]['case_id'], case['case_id'])
        first = self.cli('D', *vote, body=b'incomplete')
        for who in 'FGH':
            self.cli(who, 'volunteer-jury', '--retry', 'volunteer')
        appeal = self.cli('B', 'appeal', attempt, '--decision-id', first['event_id'], '--retry', 'review', body=b'why')
        vote[3] = appeal['case_id']
        self.cli('F', *vote, body=b'no citation')
        receipt = self.cli('G', *vote, body=b'incomplete')
        self.assertEqual(self.cli('G', *vote, body=b'incomplete'), receipt)
        self.assertFalse(self.cli('E', 'jury')['items'])
        report = self.inspect(self.guild, '--attempt-id', attempt)
        self.assertEqual(report['attempt_states'][attempt]['state'], 'arbitrated')
        for actor in ('A', 'B'):
            closing = self.cli(actor, 'show', task)['closing']
            self.assertEqual(closing['closing_event_id'], receipt['closing_event_id'])
            self.assertEqual(self.cli(actor, 'wallet')['available_g'], 1000)
        self.check_dispute_assets(1000, 1000)

    def test_review_expiry_after_restart_and_replay(self):
        self.join_members('B')
        options = ['--duration-seconds', '600', '--review-seconds', '1']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--retry', 'post')['task_id']
        attempt = self.cli('B', 'take', task, '--version', '1', *options, '--retry', 'take')['attempt_id']
        submission = self.cli('B', 'submit', attempt, '--retry', 'submit', body=b'delivery')
        self.stop()
        self.assert_resume_required(self.guild)
        report = self.inspect(self.guild, '--attempt-id', attempt)
        self.assertEqual(report['reviews']['active_count'], 1)
        self.assertEqual(report['reviews']['earliest_review_until'], submission['review_until'])
        self.assertEqual(report['attempt_states'][attempt]['state'], 'submitted')
        self.start(self.guild, '--resume-timers')
        for _ in range(40):
            time.sleep(.25)
            row = self.cli('B', 'show', task)
            if row['state'] == 'disputed':
                break
        self.assertEqual(row['state'], 'disputed')
        self.assertIsNone(row['dispute']['actor'])
        self.assertFalse(row['arbitration']['panel_formed'])
        self.assertEqual(self.cli('B', 'submit', attempt, '--retry', 'submit', body=b'delivery'), submission)
        for actor in 'AB':
            self.assertEqual(self.cli(actor, 'show', task)['arbitration'], row['arbitration'])
            self.assertEqual(self.cli(actor, 'lobby')['review_windows'], {'publisher': {}, 'worker': {}})
            self.assertEqual(self.cli(actor, 'ubi')['owned_g'], 1000)
        self.check_funds(500, 900, 600)

    def test_extend_then_dispute_and_settle(self):
        self.join_members('B')
        options = ['--duration-seconds', '600', '--extension-seconds', '300']
        task = self.cli('A', 'post', 'test', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', *options, '--retry', 'post')['task_id']
        claim = self.cli('B', 'take', task, '--version', '1', *options, '--retry', 'take')
        attempt = claim['attempt_id']
        extend = ['extend', attempt, '--add-deposit', '100', '--retry', 'more']
        receipt = self.cli('B', *extend)
        self.assertEqual((receipt['add_deposit_g'], receipt['total_deposit_g']), (100, 200))
        self.stop()
        self.start(self.guild, '--resume-timers')
        self.assertEqual(self.cli('B', *extend), receipt)
        active, = self.cli('B', 'work')['items']
        self.assertEqual((active['attempt_id'], active['deadline_at'], active['total_deposit_g']),
                         (attempt, self.compensated(receipt['deadline_at']), 200))
        row = self.cli('A', 'show', task)
        self.assertEqual(row['initial_deadline_at'], self.compensated(claim['deadline_at']))
        self.assertEqual(row['deadline_at'], active['deadline_at'])
        self.check_funds(500, 800, 700)

        self.cli('B', 'submit', attempt, '--retry', 'delivery', body=b'done')
        body = '缺少出处。'
        case = self.cli('A', 'dispute', attempt, '--retry', 'dispute', body=body.encode())
        args = ['propose', attempt, '--after-id', case['event_id'], '--publisher-refund', '125',
                '--license-item', '释义', '--retry', 'offer']
        offer = self.cli('A', *args)
        self.check_funds(500, 800, 700)
        pending = self.cli('A', 'reviews', '--before', '0')
        self.assertEqual(pending['counts'], {'submitted': 0, 'disputed': 1})
        self.assertEqual(pending['items'][0]['attempt_id'], attempt)
        self.assertNotIn(body, str(pending))
        incoming = self.cli('B', 'disputes', '--incoming', '--before', '0')
        self.assertEqual(incoming['counts'], self.cli('B', 'lobby')['dispute_counts'])
        self.assertEqual(incoming['items'][0]['attempt_id'], attempt)
        for hidden in (body, 'done', offer['event_id'], 'publisher_refund_g'):
            self.assertNotIn(hidden, str(incoming))
        self.check_dispute_assets(1000, 1000)
        self.assertEqual(self.cli('A', 'reviews'), pending)
        self.assertEqual(self.cli('B', 'deliveries'), pending)
        self.assertEqual(self.cli('B', 'disputes'), incoming)
        row = self.cli('B', 'show', task)
        self.assertEqual(row['dispute']['body'], body)
        self.assertEqual(row['offer']['worker_reward_g'], 375)
        self.assertEqual(self.cli('A', *args), offer)
        self.cli('A', 'accept', attempt, '--retry', 'accept', error='state_changed')
        confirm = ['settle', attempt, '--offer-id', row['offer']['event_id'],
                   '--publisher-refund', '125', '--license-item', '释义', '--retry', 'settle']
        receipt = self.cli('B', *confirm)
        self.assertEqual(receipt['state'], 'completed')
        self.assertEqual(self.cli('B', *confirm), receipt)
        self.assertEqual(self.cli('A', 'reviews')['items'], [])
        self.assertEqual(self.cli('B', 'disputes')['items'], [])
        self.assertEqual(self.cli('B', 'deliveries')['total'], 0)
        closed = self.cli('A', 'outcomes')
        outcome, = closed['items']
        self.assertEqual((outcome['closing_event_id'], outcome['publisher_refund_g'], outcome['worker_reward_g']),
                         (receipt['event_id'], 125, 375))
        self.assertEqual(self.cli('B', *confirm), receipt)
        self.check_dispute_assets(625, 1375)
        self.assertEqual(self.cli('A', 'outcomes'), closed)
        for who, expected in [('A', [('pay', 375, 0, -375), ('return', 125, 125, -125)]),
                              ('B', [('return', 200, 200, -200), ('pay', 375, 375, 0)])]:
            page = self.cli(who, 'history', '--event-id', receipt['event_id'])
            totals = (dict(available_delta_g=125, escrow_delta_g=-500, net_delta_g=-375) if who == 'A' else
                      dict(available_delta_g=575, escrow_delta_g=-200, net_delta_g=375))
            self.assertEqual(page['event_totals'], totals)
            self.assertEqual(page['event_task'], dict(action='settle', task_id=task, title='test', version=1,
                                                      current_version=1, attempt_id=attempt, parent_attempt_id=None))
            rows = page['items']
            self.assertEqual([(r['kind'], r['amount_g'], r['available_delta_g'], r['escrow_delta_g'])
                              for r in rows], expected)
            task_page = self.cli(who, 'history', '--task-id', task)
            ledger = task_page['items']
            net = totals['net_delta_g']
            self.assertEqual(task_page['task_totals'], dict(transfer_count=len(ledger), available_delta_g=net,
                                                            escrow_delta_g=0, net_delta_g=net))
            self.assertEqual(ledger[:2], [r | {'event_task': page['event_task']} for r in rows])
            actions = ['post'] if who == 'A' else ['extend', 'take']
            self.assertEqual([r['event_task']['action'] for r in ledger[2:]], actions)
            payment, = self.cli(who, 'history', '--payments')['items']
            pay = next(r for r in ledger if r['kind'] == 'pay')
            breakdown = (dict(publisher_spent_g=375, prior_forfeit_g=0, publisher_refund_g=125)
                         if who == 'A' else dict(deposit_returned_g=200))
            peer = row['worker'] if who == 'A' else row['publisher']
            self.assertEqual(payment, pay | breakdown | {'counterparty_id': peer})
            self.assertEqual(self.cli(who, 'history', '--payments-with', peer)['items'], [payment])
        row = self.cli('B', 'attempts')['items'][0]
        self.assertEqual((row['state'], row['worker_reward_g'], row['deposit_returned_g']), ('settled', 375, 200))
        latest, = self.cli('B', 'attempts', '--closed')['items']
        self.assertEqual(latest, row | {'seq': latest['seq']})
        self.check_funds(625, 1375, 0)

    def test_timer_scan_and_restart_guard(self):
        from yonder.genesis import initialize
        self.stop()
        self.guild = self.root / 'timed'
        initialize(self.guild, 1000, clock=lambda: utc_now() - 2 * 86_400_000)
        if sys.platform == 'linux':
            self.fork_server(serve_timed, self.guild)
        else:
            self.start_process('-c', 'from tests.test_cli import serve_timed; serve_timed()', 'serve', self.guild)
        self.join_members('B')
        task = self.cli('A', 'post', 'timed', '--criteria', 'text', '--reward', '500',
                        '--deposit', '100', '--duration-seconds', '1', '--retry', 'post')['task_id']
        take = ['take', task, '--version', '1', '--retry', 'take']
        self.cli('B', *take, error='state_changed')
        claim = self.cli('B', *take, '--duration-seconds', '1')
        self.assertTrue(claim['deadline_at'].endswith('+00:00'))
        limit = time.monotonic() + 8
        while self.cli('A', 'show', task)['state'] != 'open':
            self.assertLess(time.monotonic(), limit, 'automatic scan did not reopen task')
            time.sleep(.005)
        self.cli('B', 'submit', claim['attempt_id'], '--retry', 'late', body=b'late', error='expired')
        self.check_funds(500, 1000, 500)
        self.stop()
        # The second attempt began after reopening and expired before recovery.
        handle = Member.load(self.root / 'B' / 'member.key').handle
        execute(self.guild, handle, 'take', {'task_id': task, 'version': 2, 'duration_seconds': 1}, 'retry',
                clock=lambda: utc_now() - 2000)
        self.assert_resume_required(self.guild)
        self.assert_serve_refused(self.guild, b'--outage-start', '--resume-timers')
        self.assert_serve_refused(self.guild, b'unverified outage', '--resume-timers', '--outage-start', claim['at'])
        self.assertEqual(self.inspect(self.guild)['timers']['due_count'], 1)
        self.start(self.guild, '--resume-timers')
        row = self.cli('B', 'list')['items'][0]
        self.assertEqual((row['version'], row['reward_g'], row['duration_seconds']), (3, 500, 1))
        hit, = self.cli('B', 'list', 'text', '--sort', 'reward', '--min-reward', '500',
                        '--max-deposit', '100', '--max-duration-seconds', '1')['items']
        self.assertEqual(hit['task_id'], row['task_id'])
        self.assertEqual(hit['version'], 3)
        reopened, = self.cli('B', 'list', '--sort', 'reopened')['items']
        self.assertTrue(reopened.pop('first_posted_at'))
        self.assertEqual(reopened, row | dict(reopened=True))
        self.assertFalse(self.cli('B', 'list', '--sort', 'waiting')['items'])
        self.assertFalse(self.cli('B', 'list', '--min-reward', '501')['items'])
        self.check_funds(500, 1000, 500)


class Restart(SerialClientCase):
    """Also run against the container by python -m tests.compose_smoke."""

    def recreate(self):
        self.stop()
        self.start(self.guild)

    def resume(self):
        self.start(self.guild, '--resume-timers')

    def stop_and_inspect(self):
        self.stop()
        self.assert_resume_required(self.guild)
        return self.inspect(self.guild)

    def test_round_trip_restart_with_and_without_timers(self):
        a = self.cli('A', 'join', '甲', self.guild / 'root.invite')
        invitation = self.root / 'b.invite'
        receipt = self.cli('A', 'invite', invitation)
        self.assertEqual(receipt, self.cli('A', 'invite', invitation))
        b = self.cli('B', 'join', 'باء', invitation)
        self.assertEqual(b, self.cli('B', 'join', 'باء', invitation))
        self.assertNotEqual(a['member_id'], b['member_id'])
        self.assertEqual(self.cli('B', 'me')['invited_by'], a['member_id'])
        self.assertEqual(a['node_id'], b['node_id'])
        self.assertNotEqual(a['node_id'], b['guild_id'])
        self.check_funds(1000, 1000, 0)

        post = ['post', '翻译', '--criteria', '原样保留标点', '--reward', '500',
                '--deposit', '100', '--retry', 'publish.1']
        task = self.cli('A', *post)['task_id']
        self.assertEqual(self.cli('A', *post)['task_id'], task)
        self.cli('A', 'post', 'new', *post[2:], error='idempotency_conflict')
        self.check_funds(500, 1000, 500)
        self.assertEqual(self.cli('B', 'list')['items'][0]['task_id'], task)
        contract = self.cli('B', 'show', task)
        self.assertEqual(contract['criteria'], '原样保留标点')
        self.assertEqual(contract['terms']['acceptance'], 'manual_before_review_until_else_automatic_case')
        attempt = self.cli('B', 'take', task, '--version', str(contract['version']),
                           '--retry', 'claim.1')['attempt_id']
        self.check_funds(500, 900, 600)
        delivery = 'سلام，Yonder!\nnot a command: $(exit 1)\n'
        self.cli('B', 'submit', attempt, '--retry', 'delivery.1', body=delivery.encode())
        self.check_funds(500, 900, 600)
        self.assertEqual(self.cli('A', 'show', task)['submission']['body'], delivery)
        # Drop the connection without reading any response. Wait for the commit
        # via the other client so the retry cannot accidentally be the first write.
        conn = HTTPConnection('127.0.0.1', int(self.port), timeout=5)
        proof = self.proof('A', 'accept', {'attempt_id': attempt}, 'release.1')
        conn.request('POST', '/v1/accept', encode({'attempt_id': attempt}),
                     {'Content-Type': 'application/json', 'Authorization': proof,
                      'Idempotency-Key': 'release.1'})
        conn.close()
        deadline = time.monotonic() + 5
        while self.cli('B', 'show', task)['state'] != 'completed':
            self.assertLess(time.monotonic(), deadline, 'missing commit after disconnect')
            time.sleep(0.05)
        accept = ['accept', attempt, '--retry', 'release.1']
        settled = self.cli('A', *accept)
        self.check_funds(500, 1500, 0)
        history = self.cli('B', 'history')
        self.assertEqual([row['kind'] for row in history['items']], ['return', 'pay', 'lock', 'grant'])
        self.assertEqual(history['items'][0]['event_id'], settled['event_id'])

        def verify_settlement(records):
            self.assertEqual(self.cli('A', *accept), settled)
            self.cli('A', 'accept', attempt, '--retry', 'another', error='state_changed')
            self.assertEqual(self.cli('B', 'show', task)['state'], 'completed')
            self.assertEqual(self.records(), records)

        records = self.records()
        self.recreate()
        verify_settlement(records)
        self.check_funds(500, 1500, 0)

        # Restart with a live timer as well as a completed commission.
        duration = ['--duration-seconds', '3600']
        timed = self.cli('A', 'post', 'timed', '--criteria', 'text', '--reward', '200',
                         '--deposit', '100', *duration, '--retry', 'post.2')['task_id']
        claim = self.cli('B', 'take', timed, '--version', '1', *duration, '--retry', 'claim.2')
        self.check_funds(300, 1400, 300)
        records = self.records()
        report = self.stop_and_inspect()
        self.assertEqual((report['node_id'], report['guild_id']), (a['node_id'], a['guild_id']))
        self.assertEqual(report['timers'], dict(active_count=1, active_deposit_g=100,
                                                earliest_deadline_at=claim['deadline_at'],
                                                due_count=0, due_deposit_g=0))
        self.resume()
        verify_settlement(records)
        self.assertEqual(self.cli('B', 'show', timed)['attempt_id'], claim['attempt_id'])
        self.check_funds(300, 1400, 300)
