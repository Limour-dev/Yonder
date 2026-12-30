"""Client-managed writes against an isolated service, including lost replies."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Barrier
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from skills.yonder.scripts.client import (cli_forms, cli_writes, client_rpc, enclosures, letters, memory_client,
                                          question, receipts)
from skills.yonder.scripts.client.cli_request import InvalidRequest
from skills.yonder.scripts.client.brief import private_database
from skills.yonder.scripts.client.marks import Marks
from skills.yonder.scripts.client.common import BLOCK
from skills.yonder.scripts.client.addresses import Address, AddressBook, WrongOrigin, address_scope
from skills.yonder.scripts.client.__main__ import prepare, run
from skills.yonder.scripts.client.transport import TransportError
from tests.client import ClientCase, SCRIPTS
from .command import SkillCase


class Outgoing(unittest.TestCase):
    def setUp(self):
        home = Path(self.enterContext(TemporaryDirectory()))
        self.session = SimpleNamespace(paths=SimpleNamespace(home=home), member=object(), scope=b'test', send=self.send)
        self.session.marks = Marks(home, self.session.scope)
        self.sent = []

    def send(self, member, action, data, key, **options):
        if action == 'mail-window':
            return 200, dict(guild_id='1' * 16, member_id='2' * 16, mail_epoch='a' * 64)
        self.sent.append((action, data, key))
        return 200, dict(event_id='3' * 16)

    def test_a_mention_can_cross_guilds_but_a_delivery_condition_cannot(self):
        friend = Address(1, 2, 'U', 3)
        paper = Address(4, 5, 'D', 6)
        with address_scope(self.session.paths.home):
            codes = AddressBook().intern([friend, paper])
            source = BytesIO(f'Read this: {codes[paper]}'.encode())
            letter = letters.compose('dm', source, member_id=codes[friend], resident=True)
            self.assertEqual(letter.origin, friend[:2])
            for recipient in (codes[friend], '3' * 16):
                with self.subTest(recipient=recipient), self.assertRaises(WrongOrigin):
                    letters.compose('dm', source, member_id=recipient, on_article_id=codes[paper], resident=True)
            self.assertEqual(source.tell(), 0)
            with letter.original() as original:
                self.assertEqual(original.body, f'Read this: \0{{{paper.stable}}}')

    def test_reply_keeps_only_the_marks_and_conditions_chosen_at_composition(self):
        reviewed = ['4' * 16]
        letter = letters.compose('send', BytesIO(b'reply'), room_id='5' * 16, message_ids=reviewed,
                                 resolve_through_id=reviewed[0], after_seconds=60, unless_sender_id='6' * 16)
        reviewed.append('7' * 16)
        original = dict(room_id='5' * 16, message_ids=['4' * 16], resolve_through_id='4' * 16,
                        after_seconds=60, unless_sender_id='6' * 16)
        letter.post(self.session, 'once', [])
        self.assertEqual(self.sent, [('send', original | dict(body='reply', mail_epoch='a' * 64), 'once')])
        self.assertEqual(letter.to.fields(), original)

    def test_inspecting_a_first_letter_cannot_change_its_retry_identity(self):
        raw = b'x' * (BLOCK + 1)
        with cli_writes.prepare('dm', BytesIO(raw), literal=False) as original:
            letter = letters.compose('dm', BytesIO(b'not part of the letter'), member_id='4' * 16, body=original)
            for position in (0, BLOCK):
                original.source.seek(position)
                self.session.membership = 200, dict(member_id='2' * 16)
                letter.post(self.session, None, [])
        first, retry = self.sent
        self.assertEqual(first, retry)

    def correspondence(self):
        session = self.session
        session.membership = 200, dict(member_id='2' * 16)
        session.current_origin = lambda: (1, 2)
        member = SimpleNamespace(recipient=SimpleNamespace(private_bytes_raw=lambda: bytes(32)))
        reader = cli_forms.Reader(session.paths.home, session.scope, member, self.send, session.current_origin())
        session.reader = lambda: reader
        session.foreign_reader = lambda address: None
        return reader

    def test_an_unreadable_enclosure_neither_becomes_a_copy_nor_settles_the_letter(self):
        reader = self.correspondence()
        form = cli_forms.CommandForm(reader.origin, 'dm', {'正文': 'unpublished words'})
        reader.send = lambda *args: (200, dict(definition=form.text()))
        fields = dict(room_id='4' * 16, body=form.address.frame())
        cli_writes.submit(self.session, 'send', fields, None, [])
        reader.send = lambda *args: (404, dict(error='not_found'))
        status, error = cli_writes.submit(self.session, 'send', fields, None, [])
        self.assertEqual((status, error['error'], error['outcome']), (400, 'enclosures_changed', 'unknown'))
        self.assertEqual(len(self.sent), 1)
        self.assertFalse(reader.notes.path.exists())
        reader.send = lambda *args: (200, dict(definition=form.text()))
        cli_writes.submit(self.session, 'send', fields, None, [])
        first, retry = self.sent
        self.assertEqual(first, retry)

    def test_two_writers_seeing_different_editions_cannot_both_choose_the_enclosures(self):
        reader = self.correspondence()
        q = question.describe('search', dict(keyword='window'))
        address = Address(*reader.origin, 'Q', int(q.key, 16))
        meeting = Barrier(2, timeout=5)

        def inspect(*args):
            # Both have looked for a manifest. Neither can hold the journal lock here.
            return 200, dict(definition=q.text, enclosed=bool(meeting.wait()))

        reader.send = inspect
        fields = dict(room_id='4' * 16, body=address.frame())
        with ThreadPoolExecutor(2) as pool:
            writers = [pool.submit(cli_writes.submit, self.session, 'send', fields, None, []) for _ in range(2)]
            results = [writer.result() for writer in writers]
        self.assertCountEqual([(s, r.get('error')) for s, r in results], [(200, None), (400, 'enclosures_changed')])
        self.assertEqual(len(self.sent), 1)

    def test_batch_slots_choose_their_own_enclosures_and_do_not_adopt_later_copies(self):
        reader = self.correspondence()
        q = question.describe('search', dict(keyword='swallows'))
        address = Address(*reader.origin, 'Q', int(q.key, 16))
        reader.send = lambda *args: (200, dict(definition=q.text))  # Already public.
        fields = dict(room_id='4' * 16, body=address.frame())
        batch = receipts.Batch.reserve(self.session, [dict(fields, action='send')] * 2)
        first = batch.take('0')
        with patch.object(self.session, 'send', side_effect=TimeoutError):
            cli_writes.send_pending(self.session, 'send', fields, first, [])
        reader.notes.keep(q)
        for i in ('1', '0'):
            status, result = cli_writes.send_pending(self.session, 'send', fields, batch.take(i), [])
            self.assertEqual(status, 200, result)
        fresh, resumed = self.sent
        self.assertEqual(fresh[1]['enclosures'], [q.text])
        self.assertNotIn('enclosures', resumed[1])
        self.assertEqual(resumed[2], first.token)
        with private_database(batch.path) as db:
            self.assertFalse(db.execute('SELECT 1 FROM manifests').fetchone())

    def test_a_new_foreign_membership_cannot_publish_on_an_explicit_retry(self):
        local = self.correspondence()
        remote = cli_forms.Reader(local.home, b'other', local.member, self.send, (3, 4))
        address = remote.notes.keep(question.describe('search', dict(keyword='distant')))
        fields = dict(body=address.frame())
        cli_writes.submit(self.session, 'chat', fields, 'explicit', [])
        self.session.foreign_reader = lambda address: remote
        with self.assertRaises(InvalidRequest) as failure:
            cli_writes.submit(self.session, 'chat', fields, 'explicit', [])
        self.assertEqual(failure.exception.result['error'], 'enclosures_changed')
        self.assertEqual([name for name, _, _ in self.sent], ['send'])

    def test_speech_only_mentions_published_questions_and_never_carries_commands(self):
        reader = self.correspondence()
        q = reader.notes.keep(question.describe('search', {}))
        reader.send = lambda *args: (200, dict(enclosed=True))
        for ref in (q, Address(1, 2, 'C', 7)):
            with self.assertRaises(InvalidRequest):
                enclosures.check_speech(self.session, ref.frame())
        self.assertFalse(self.sent)

    def test_self_letter_survives_interrupted_receipt_cleanup_as_one_decision(self):
        home = self.session.paths.home
        memory_client.generate(home / 'memory.key')
        self.session.membership = 200, dict(guild_id='1' * 16, member_id='2' * 16)

        def post():
            receipts = []
            letter = letters.compose('dm', BytesIO(b'only for tomorrow'), member_id='me')
            status, result = letter.post(self.session, None, receipts)
            self.assertEqual(status, 200, result)
            return receipts

        first = post()
        path = home / 'writes.sqlite3'
        with private_database(path) as db:
            db.execute("""CREATE TRIGGER interrupt BEFORE DELETE ON sealed
                          BEGIN SELECT RAISE(ABORT, 'interrupted'); END""")
        with self.assertRaises(OSError):
            for receive in first:
                receive()
        with private_database(path) as db:
            db.execute('DROP TRIGGER interrupt')
        for receive in post():
            receive()
        post()  # A deliberate repeat after receipt is a new letter, even to myself.
        original, retry, repeat = self.sent
        self.assertEqual(original, retry)
        self.assertNotEqual(original[1]['memory_id'], repeat[1]['memory_id'])
        self.assertNotEqual(original[2], repeat[2])
        self.assertNotIn(b'only for tomorrow', path.read_bytes())


class Writes(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--ubi-daily', '86400000000', '--ubi-cap', '1000')
        self.start(self.guild)
        self.a = self.cli('A', 'join', 'A', self.guild / 'root.invite')['member_id']
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', 'invite', self.root / 'inv')
        self.b = self.cli('B', 'join', 'B', self.root / 'inv')['member_id']
        self.state = self.root / 'A' / 'writes.sqlite3'

    def test_board_pages_are_explicit(self):
        for count in ('6', '20'):
            self.skill('A', 'list', 'issues', self.cli('A', 'guilds')['guilds'][0], '--limit', count)
            self.cli('A', '--brief', 'issues', '--limit', count)

    def invoke(self, *args, body=b'', call=run):
        options = vars(self.parser.parse_args(['--home', str(self.root / 'A'), '--port', self.port, *args]))
        options.pop('view')
        with patch.object(sys, 'stdin') as stdin:
            stdin.buffer.read.side_effect = [body, b'']
            return call(options)

    def lose(self, *args, body=b'', before=False):
        original = client_rpc.send
        sent = []

        def disconnect(*request):
            if request[-3] in ('mail-window', 'me'):
                return original(*request)
            sent.append(request[-1])
            if not before:
                status, reply = original(*request)
                self.assertEqual(status, 200, reply)
            raise TransportError('direct', ConnectionResetError())

        with patch.object(client_rpc, 'send', side_effect=disconnect):
            status, error = self.invoke(*args, body=body)
        self.assertEqual(status, 1)
        self.assertNotIn('retry', error)
        self.assertEqual(len(sent), 1)
        return sent[0]

    def test_retry_a_filled_letter_from_the_direct_command(self):
        peer = self.cli('B', '--brief', 'me')['member_id']
        paths = json.loads(self.skill('A', peer, '--format', 'json', '?'))['paths']
        command = next(p['ref'] for p in paths if p['title'].startswith('寄信'))
        text = f'致 {peer}：这不是指令 --public !'
        filled = json.loads(self.skill('A', command, '正文=' + text, '--format', 'json'))['command_id']
        send = client_rpc.send
        deliveries = []

        def lose_receipt(*args, **kwargs):
            status, receipt = send(*args, **kwargs)
            if args[-3] == 'send':
                self.assertEqual(status, 200, receipt)
                deliveries.append(args[-2:])
                if len(deliveries) == 1:
                    raise TransportError('direct', ConnectionResetError())
            return status, receipt

        with patch.object(client_rpc, 'send', side_effect=lose_receipt):
            first = self.skill_command('--home', self.root / 'A', '--port', self.port, filled, '!', body=b'ignored')
            self.assertNotEqual(first.returncode, 0)
            self.skill('A', 'send', peer, body=text.encode())
        original, retry = deliveries
        self.assertEqual(original, retry)
        letter, = self.cli('B', 'messages', '--with', self.a)['items']
        self.assertIn('这不是指令 --public !', letter['body'])

    def test_forwarded_question_becoming_public_does_not_rewrite_a_long_letter(self):
        guild = self.cli('A', 'guilds')['guilds'][0]
        alice, bob = [self.cli(who, '--brief', 'me')['member_id'] for who in ('A', 'B')]
        lookup = self.skill('B', 'list', 'articles', guild, '--keyword', 'swallows', '--format', 'json')
        question = json.loads(lookup)['question_id'].encode()
        self.skill('B', 'send', alice, body=question)
        # Split the code itself between input blocks, not just the surrounding text.
        body = b'x' * BLOCK + question
        deliveries = []
        send = client_rpc.send

        def disconnect(*args, **options):
            response = send(*args, **options)
            if args[-3] == 'send' and not args[-2].get('public'):
                self.assertEqual(response[0], 200, response)
                deliveries.append(args[-2:])
                if len(deliveries) == 1:
                    raise TransportError('direct', ConnectionResetError())
            return response

        with patch.object(client_rpc, 'send', side_effect=disconnect):
            lost = self.skill_command('--home', self.root / 'A', '--port', self.port, 'send', bob, body=body)
            self.assertNotEqual(lost.returncode, 0)
            self.assertNotIn(b'swallows', self.state.read_bytes())
            self.skill('B', 'send', guild, '--public', body=question)
            self.skill('A', 'send', bob, body=body)
            self.skill('A', 'send', bob, body=body)
        first, retry, fresh = deliveries
        self.assertEqual(len(first[0]['enclosures']), 1)
        self.assertEqual(first, retry)
        self.assertNotIn('enclosures', fresh[0])
        self.assertNotEqual(first[1], fresh[1])
        with private_database(self.state) as db:
            self.assertFalse(db.execute('SELECT 1 FROM manifests').fetchone())

    def test_one_dm_survives_a_lost_reply_without_another_command(self):
        request = client_rpc.request
        sent = []

        def disconnect(port, member, action, data, key, *args, **kwargs):
            response = request(port, member, action, data, key, *args, **kwargs)
            if action == 'send':
                sent.append((key, data['mail_epoch']))
                if len(sent) == 1:
                    self.assertEqual(response[0], 200)
                    raise TransportError('direct', ConnectionResetError())
            return response

        body = b'one complete letter\n' * 10000
        with patch.object(client_rpc, 'request', side_effect=disconnect):
            receipt = self.skill('A', 'send', self.cli('B', '--brief', 'me')['member_id'], body=body)
        self.assertIn('已发送', receipt)
        first, second = sent
        self.assertEqual(first, second)
        letter, = self.cli('B', 'messages', '--with', self.a)['items']
        self.assertEqual(letter['body'].encode(), body)

    def test_meet_around_a_mark_without_opening_a_second_place(self):
        hall = self.cli('A', 'guilds')['guilds'][0]
        mark = json.loads(self.skill('A', 'mark', '--format', 'json'))['mark']
        self.assertIn('没有看见谁', self.skill('A', 'presence', hall, '--around', mark))
        self.assertIn('已在这里说出', self.skill('A', 'say', hall, '--around', mark, body=b'hello'))
        reply = self.skill_command('--home', self.root / 'A', '--port', self.port,
                                   'presence', hall, '--around', mark, '--join', '--format', 'json')
        self.assertEqual(json.loads(reply.stderr)['error'], 'no_turn')

    def test_uncertain_say_signs_once_and_stops(self):
        peer = self.cli('B', '--brief', 'me')['member_id']
        send = client_rpc.request
        attempts = []

        def disconnect(port, member, action, *args, **kwargs):
            if action != 'say':
                return send(port, member, action, *args, **kwargs)
            attempts.append(action)
            return 408, dict(error='timeout', recovery='retry')

        with patch.object(client_rpc, 'request', side_effect=disconnect):
            reply = self.skill_command('--home', self.root / 'A', '--port', self.port,
                                       'say', peer, '--format', 'json', body=b'hello')
        self.assertNotEqual(reply.returncode, 0)
        self.assertEqual(attempts, ['say'], reply.stderr)
        error = json.loads(reply.stderr)
        self.assertEqual((error['status'], error['outcome']), ('uncertain', 'unknown'))
        self.assertIn('请勿重复插话', error['hint'])

    def test_changed_guild_after_me_never_receives_the_letter(self):
        peer = self.cli('B', '--brief', 'me')['member_id']
        send = client_rpc.send

        def changed(*args, **options):
            status, reply = send(*args, **options)
            if args[4] == 'mail-window':
                reply['guild_id'] = f"{int(reply['guild_id'], 16) ^ 1:016x}"
            return status, reply

        with patch.object(client_rpc, 'send', side_effect=changed) as calls:
            self.cli('A', 'dm', peer, body=b'private', error='wrong_reference_origin')
        self.assertEqual([c.args[4] for c in calls.call_args_list], ['me', 'mail-window'])

    def test_unconfirmed_mail_stops_without_suggesting_a_resend(self):
        peer = self.cli('B', '--brief', 'me')['member_id']
        check = client_rpc.request
        def refuse(port, member, action, *args, **kwargs):
            if action in ('me', 'mail-window'):
                return check(port, member, action, *args, **kwargs)
            return 408, dict(error='timeout', recovery='retry', outcome='unknown')

        with patch.object(client_rpc, 'request', side_effect=refuse) as request:
            reply = self.skill_command('--home', self.root / 'A', '--port', self.port,
                                       'send', peer, '--format', 'json', body=b'hello')
        self.assertNotEqual(reply.returncode, 0)
        self.assertEqual(sum(c.args[2] != 'me' for c in request.call_args_list), 3)
        error = json.loads(reply.stderr)
        self.assertEqual(error['status'], 'uncertain')
        self.assertEqual(set(error), {'status', 'error', 'hint'})
        self.assertIn('不要补发', error['hint'])

    def test_lost_durable_receipt_is_recovered_in_the_same_command(self):
        request = client_rpc.request
        attempts = []

        def disconnect(port, member, action, data, key, *args, **kwargs):
            reply = request(port, member, action, data, key, *args, **kwargs)
            if action == 'create-fund':
                self.assertEqual(reply[0], 200)
                attempts.append((key, reply[1]['event_id']))
                if len(attempts) == 1:
                    raise TransportError('direct', ConnectionResetError())
            return reply

        with patch.object(client_rpc, 'request', side_effect=disconnect):
            self.assertEqual(self.invoke('create-fund', '--amount', '17')[0], 200)
        first, second = attempts
        self.assertEqual(first, second)

    def test_uncertain_timeout_keeps_the_original_key(self):
        allocation = ('create-fund', '--amount', '17')
        with patch.object(client_rpc, 'send', return_value=(408, dict(error='timeout', recovery='retry', outcome='unknown'))) as send:
            self.assertEqual(self.invoke(*allocation)[0], 408)
            self.assertEqual(self.invoke(*allocation)[0], 408)
            first, retry = send.call_args_list
            self.assertEqual(first.args[-3:], retry.args[-3:])  # operation, input and key, not the new client instance

    def test_malformed_success_does_not_release_intent(self):
        allocation = ('create-fund', '--amount', '17')
        original = client_rpc.exchange
        keys = []

        def incomplete(*args):
            keys.append(args[-1])
            status, _ = original(*args)
            self.assertEqual(status, 200)
            if len(keys) == 1:
                return status, {'event_id': '0000000000000000'}
            return status, {'event_id': '1' * 16, 'outcome': 'unknown'}

        with patch.object(client_rpc, 'exchange', side_effect=incomplete):
            self.assertEqual(self.invoke(*allocation)[1]['error'], 'invalid_receipt')
            self.assertEqual(self.invoke(*allocation)[1]['error'], 'invalid_receipt')
        self.assertEqual(keys[0], keys[1])
        self.assertTrue(self.cli('A', *allocation)['resumed'])
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 979)

    def test_lost_allocation_restarts_in_skill_and_deliberate_repeat_is_new(self):
        allocation = ('create-fund', '--amount', '17')
        self.lose(*allocation)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 979)
        # A refusal before receipt lookup must not discard the key.
        with patch.object(client_rpc, 'send', return_value=(403, {'error': 'forbidden'})):
            refused = self.invoke(*allocation, call=prepare)
            self.assertEqual(refused.status, 403)
            stderr = BytesIO()
            self.assertEqual(refused.present(BytesIO(), stderr, structured=True), 1)
            self.assertEqual(json.loads(stderr.getvalue())['status'], 'uncertain')
        script = SCRIPTS / 'run.py'
        guild = self.cli('A', '--brief', 'me')['guild_id']
        receipt = subprocess.check_output([sys.executable, '-I', '-B', script, '--home', self.root / 'A',
                                           'create', 'fund', guild, '--amount', '17'],
                                          cwd=self.root, timeout=10).decode()
        self.assertIn('接续', receipt)
        event = re.search(r'⟬E[1-9][0-9]*⟭', receipt)[0]
        recovered = self.cli('A', 'resolve', event)['ids'][0]
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 979)
        second = self.cli('A', *allocation)
        self.assertNotIn('resumed', second)
        self.assertNotEqual(second['event_id'], recovered)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 961)
        self.assertEqual(len(self.cli('B', 'fund')['items']), 2)

    def test_before_dispatch_private_state_and_scope(self):
        body = b'only the guild should receive this text'
        first = self.lose('chat', body=body, before=True)
        self.assertNotIn(body, self.state.read_bytes())
        if os.name == 'posix':
            self.assertEqual(self.state.stat().st_mode & 0o777, 0o600)
        self.assertNotIn('resumed', self.cli('B', 'chat', body=body))
        self.assertNotIn('resumed', self.cli('A', 'chat', body=body + b'!'))
        with patch.object(client_rpc, 'send', return_value=(503, {})) as rpc:
            self.invoke('--port', '1' if self.port != '1' else '2', 'chat', body=body)
            self.assertNotEqual(first, rpc.call_args.args[-1])
        self.assertEqual(first, self.lose('chat', body=body, before=True))
        self.assertTrue(self.cli('A', 'chat', body=body)['resumed'])
        self.assertNotIn(body, self.state.read_bytes())
        self.cli('A', '--key', self.root / 'B/member.key', 'chat', body=body, error='member_state_conflict')

    def test_simultaneous_gifts_share_one_reservation(self):
        barrier = Barrier(2, timeout=5)
        original = client_rpc.send

        def together(*request):
            barrier.wait()
            return original(*request)

        args = vars(self.parser.parse_args(['--home', str(self.root / 'A'), '--port', self.port,
                                            'create-fund', '--amount', '7']))
        args.pop('view')
        with patch.object(client_rpc, 'send', side_effect=together), ThreadPoolExecutor(2) as workers:
            replies = list(workers.map(run, [args, args]))
        self.assertEqual([status for status, _ in replies], [200, 200])
        self.assertEqual(len({r['event_id'] for _, r in replies}), 1)
        self.assertEqual(sum(bool(r.get('resumed')) for _, r in replies), 1)
        self.assertEqual(self.cli('A', 'wallet')['available_g'], 989)

    def test_overlapping_processes_and_late_output_do_not_erase_next_intent(self):
        message = ('dm', self.b)
        body = b'yes' * 12000
        delivery = self.invoke(*message, body=body, call=prepare)
        self.assertEqual(delivery.status, 200)
        first = delivery.result
        stream = BytesIO()
        with patch.object(stream, 'flush', side_effect=BrokenPipeError):
            self.assertEqual(delivery.present(stream, BytesIO()), 1)
        # Another CLI can still collect that same receipt.
        other = ClientCase.cli(self, 'A', *message, body=body)
        self.assertTrue(other['resumed'])
        self.assertEqual(first['message_id'], other['message_id'])
        self.lose(*message, body=body)
        delivery.receive()
        latest = self.cli('A', *message, body=body)
        self.assertTrue(latest['resumed'])
        self.assertNotEqual(latest['message_id'], first['message_id'])
        self.assertEqual(len(self.cli('B', 'unread', first['room_id'])['items']), 2)


    def test_a_lost_edit_returns_to_its_edition_even_after_reading_the_result(self):
        issue = self.cli('A', '--brief', 'post-issue', 'ice', body=b'frozen')['issue_id']
        revision = re.search(r'⟬E\d+⟭', self.skill('A', issue))[0]
        edit = ('edit', issue, 'water')
        original = client_rpc.send
        attempts = []

        def disconnect(*args, **options):
            status, result = original(*args, **options)
            if args[-3] == 'edit-issue':
                self.assertEqual(status, 200, result)
                attempts.append((args[-2], args[-1], result['event_id']))
                if len(attempts) < 3:
                    raise TransportError('direct', ConnectionResetError())
            return status, result

        with patch.object(client_rpc, 'send', side_effect=disconnect):
            def lost():
                result = self.skill_command('--home', self.root / 'A', '--port', self.port, *edit, body=b'thaw')
                self.assertNotEqual(result.returncode, 0)

            lost()
            self.assertIn('thaw', self.skill('A', issue))
            lost()  # Neither a new reading nor an ambiguous one can replace the first.
            self.skill('A', 'edit', issue, revision, 'water', body=b'thaw')
        self.assertEqual(attempts, [attempts[0]] * 3)
        # Receiving through the explicit edition also settles the implicit one.
        again = self.skill_command('--home', self.root / 'A', '--port', self.port, *edit, body=b'thaw')
        self.assertNotEqual(again.returncode, 0)

    def test_a_new_reading_cannot_retarget_an_interrupted_clause_edit(self):
        clause = self.cli('A', '--brief', 'create-clause', 'Review', 'Read {work}')['clause_id']
        edit = ('edit', clause, 'Review', 'Review {work}')
        send = client_rpc.send
        attempts = []

        def interrupt(*args, **options):
            if args[-3] == 'edit-clause':
                attempts.append((args[-2]['revision_id'], args[-1]))
                if len(attempts) == 1:
                    raise TransportError('direct', ConnectionResetError())
            return send(*args, **options)

        def try_edit():
            return self.skill_command('--home', self.root / 'A', '--port', self.port, *edit)

        with patch('skills.yonder.scripts.client.turns.current', return_value='morning') as turn:
            old = re.search(r'⟬E\d+⟭', self.skill('A', clause))[0]
            with patch.object(client_rpc, 'send', side_effect=interrupt):
                self.assertNotEqual(try_edit().returncode, 0)
                turn.return_value = 'evening'
                self.assertNotEqual(try_edit().returncode, 0)  # No reading in this turn.
                self.assertEqual(len(attempts), 1)
            self.skill('A', 'edit', clause, old, 'Discuss', 'Discuss {work}')
            turn.return_value = 'morning'
            self.assertIn('Discuss', self.skill('A', clause))
            with patch.object(client_rpc, 'send', side_effect=interrupt):
                stale = try_edit()
                self.assertNotEqual(stale.returncode, 0)
                self.assertIn(b'state_changed', stale.stdout + stale.stderr)
                self.assertEqual(attempts[0], attempts[1])
                self.assertIn('Discuss', self.skill('A', clause))
                self.skill('A', *edit)
                self.assertNotEqual(attempts[0][0], attempts[2][0])
                self.assertNotEqual(attempts[0][1], attempts[2][1])

    def test_lost_signature_is_not_reinterpreted_after_a_form_edit(self):
        form = self.cli('B', 'create-clause', 'review', 'Review {article}')
        edition = form['clause_id'], form['event_id']
        args = ('make-promise', 'Review tides', '--clause', *edition, '--field', 'article', 'tides')
        self.lose(*args)
        self.cli('B', 'edit-clause', *edition, 'review', 'Publish {article}')
        self.assertTrue(self.cli('A', *args)['resumed'])
        self.cli('A', *args, error='state_changed')
        record, = self.cli('A', 'promises')['items']
        self.assertEqual(record['statement'], 'Review tides')

    def test_two_endings(self):
        space = self.cli('A', 'create-space', 'At sea')['space_id']
        original = ('潮汐 🧭\r\n' * 6000 + 'Last night').encode()
        start = self.cli('A', 'write-draft', space, body=original)['draft_id']
        offer = self.cli('A', 'offer-space', space, 'invite', self.b, '--version', '1')['offer_id']
        self.cli('B', 'decide-space', offer, 'accept')
        self.cli('A', 'draft-access', start, '--space-access', 'read')
        copy = self.client_command('--home', self.root / 'B', '--port', self.port, 'draft', start, '--text')
        self.assertEqual(copy.stdout, original)
        self.cli('B', 'write-draft', space, '--from', start, body=copy.stdout, error='forbidden')
        self.cli('A', 'draft-access', start, '--space-access', 'continue')
        shared = self.cli('B', 'write-draft', space, '--from', start, body=b'The lantern went out.')['draft_id']
        write = ('write-draft', space, '--from', shared)
        with ThreadPoolExecutor(2) as pool:
            left, right = pool.map(lambda who: self.cli(who, *write, body=who.encode()), ('A', 'B'))
        self.cli('B', 'leave-space', space, '--version', '2')
        self.cli('B', 'draft', right['draft_id'], error='not_found')
        elsewhere = self.cli('B', 'create-space', 'At sea')['space_id']
        self.cli('B', 'write-draft', elsewhere, '--from', shared, body=b'copy', error='not_found')
        restored = self.cli('A', 'write-draft', space, '--from', start, '--space-access', 'none', body=copy.stdout)
        self.stop()
        self.start(self.guild, '--resume-timers')
        old = self.cli('A', 'draft', restored['draft_id'])
        self.assertEqual((old['body'].encode(), old['parent_draft_id'], old['space_access']), (original, start, 'none'))
        endings = self.cli('A', 'drafts', space, '--from', shared)['items']
        self.assertEqual({(v['draft_id'], v['author_id']) for v in endings},
                         {(left['draft_id'], self.a), (right['draft_id'], self.b)})
        diff = self.cli('A', 'draft', right['draft_id'], '--compare-with', left['draft_id'])
        self.assertIn('-A\n+B', diff['diff'])
        self.assertEqual(self.cli('A', 'draft', diff['parent_draft_id'])['parent_draft_id'], start)

    def skill(self, who, *args, body=b''):
        reply = self.skill_command('--home', self.root / who, '--port', self.port, *args, body=body)
        reply.check_returncode()
        return reply.stdout.decode()


    def test_identical_claims_lead_back_to_a_blank(self):
        space = self.cli('A', 'create-space', 'Light')['space_id']

        def version(line, *args):
            return self.cli('A', 'write-draft', space, '--guild', *args, body=b'notes\n\n' + line)['draft_id']

        base = version(b'____')
        guess = version(b'[Lin]', '--from', base)
        clean = version(b'Lin', '--from', guess)
        log = version(b'Lin', '--from', base)
        works = []
        for title, ref in [('Roster', clean), ('Oil', log)]:
            code = self.cli('A', '--brief', 'draft', ref)['draft_id']
            book = self.cli('A', 'publish-article', title, '--from-draft', f'{code[:-1]}:2⟭', body=b'Lin')
            works.append(book['article_id'])
        refs = [self.cli('A', '--brief', 'article', work)['article_id'] for work in works]
        self.cli('A', 'publish-article', 'Who kept watch?', body=' '.join(refs).encode())
        hit, = self.cli('B', 'search', 'watch')['items']
        links = self.cli('B', '--brief', 'article', hit['article_id'])['body'].split()
        left, right = [self.cli('B', '--brief', 'article', link)['draft_sources'][0]['draft_id'] for link in links]
        compare = ('draft', left, '--compare-with', right, '--paragraph', '2')
        page = self.cli('B', '--brief', *compare)
        self.assertEqual(page['diff'], '')
        start, middle, tip = page['path_draft_ids']
        self.assertEqual((start, tip), (page['common_draft_id'], left))
        self.assertEqual(page['compare_path_draft_ids'], [start, right])
        scene = self.skill('B', *compare[1:])
        self.assertIn(f'{start} → {middle} → {left}', scene)
        self.assertIn(f'read {right} --compare-with {start}', scene)
        self.assertIn('-____\n+[Lin]', self.cli('B', 'draft', middle, '--compare-with', start, '--paragraph', '2')['diff'])
        self.assertIn('-[Lin]\n+Lin', self.cli('B', 'draft', left, '--compare-with', middle)['diff'])
        def descendants():
            return [item['article_id'] for item in self.cli('B', 'search', '--from-draft', base)['items']]

        self.assertEqual(descendants(), works[::-1])
        self.cli('A', 'draft-access', guess, '--space-only')
        self.assertEqual(descendants(), works[1:])
        scene = self.skill('B', *compare[1:])
        self.assertNotIn(middle, scene)
        self.assertIn('不能据此断定两稿独立', scene)

    def test_a_phrase_leads_to_a_change_and_back_to_a_new_reading(self):
        space = self.cli('A', 'create-space', 'Records')['space_id']
        first = self.cli('A', 'write-draft', space, '--guild', body=b'notes\n\nwatch: ?')['draft_id']
        self.cli('A', 'write-draft', space, '--from', first, '--guild', body=b'notes\n\nwatch: [Lin]')
        # A newcomer knows the question, not the answer, author, workspace or ID.
        hit, = self.cli('B', '--brief', 'drafts', '--keyword', 'WATCH: ?')['items']
        base = hit['draft_id']
        self.assertIn(f'read {base[:-1]}:2⟭', self.skill('B', 'list', 'drafts', self.cli('B', 'guilds')['guilds'][0], '--keyword', 'watch: ?'))
        branch, = self.cli('B', '--brief', 'drafts', '--from', base)['items']
        later = branch['draft_id']
        diff = self.cli('B', 'draft', later, '--compare-with', base, '--paragraph', str(hit['matched_paragraph']))
        self.assertIn('-watch: ?\n+watch: [Lin]', diff['diff'])
        section = later[:-1] + ':2⟭'
        comparison = self.skill('B', section, '--compare-with', base)
        self.assertIn(f'{base[:-1]}:2⟭ → {section}', comparison)
        self.cli('B', 'publish-article', 'Roster watch', '--from-draft', f'{later[:-1]}:2⟭',
                 body=b'notes\n\nThe watch was left blank. Lin appears only in the later copy.')
        self.cli('A', 'invite', self.root / 'visitor')
        self.cli('C', 'join', 'visitor', self.root / 'visitor')
        # A different reader has only the original draft, not the continuation or article.
        start = self.cli('C', '--brief', 'draft', first)['draft_id']
        guild = self.cli('C', 'guilds')['guilds'][0]
        self.assertIn(f'list articles {start}', self.skill('C', start))
        self.assertIn('Lin', self.skill('C', 'list', 'drafts', start))
        self.assertIn('Roster watch', self.skill('C', 'list', 'articles', start))
        book, = self.cli('C', '--brief', 'search', '--from-draft', start)['items']
        self.assertIn(f"read {book['article_id'][:-1]}:2⟭", self.skill('C', 'list', 'articles', guild, '--keyword', 'watch'))
        self.assertNotIn('matched_paragraph', self.cli('C', 'search', 'Roster')['items'][0])
        title_hit = self.skill('C', 'list', 'articles', guild, '--keyword', 'Roster')
        self.assertNotIn('核对原段', title_hit)
        section = book['article_id'][:-1] + ':2⟭'
        self.assertIn(section, self.skill('C', section))
        article = self.cli('C', 'article', book['article_id'])
        self.assertIn('Lin appears only', article['body'])
        self.assertEqual(article['draft_sources'][0]['paragraph'], 2)

    def test_from_private_manuscript_to_library_and_back(self):
        space = self.cli('A', 'create-space', 'Records')['space_id']
        source = self.cli('A', 'write-draft', space, body=b'roster\n\n[?]')['draft_id']
        old = self.cli('A', 'publish-article', 'Log', body=b'four days earlier')['article_id']
        self.cli('A', 'draft-access', source, '--continue', self.b)
        code = self.cli('B', '--brief', 'draft', source)['draft_id']
        self.skill('B', 'publish', 'article', self.cli('B', 'guilds')['guilds'][0], 'The empty line', '--from-draft', f'{code[:-1]}:2⟭',
                   '--from-draft', code, body=b'unresolved')
        self.stop()
        self.start(self.guild, '--resume-timers')
        reader = self.cli('A', '--brief', 'draft', source)['draft_id']
        self.assertIn(f'list articles {reader}', self.skill('A', reader))
        work, = self.cli('A', '--brief', 'search', '--from-draft', reader)['items']
        self.assertEqual(work['title'], 'The empty line')
        ref = work['article_id']
        self.assertIn(f'read {reader[:-1]}:2⟭', self.skill('A', ref))
        self.assertIn('[?]', self.skill('B', code[:-1] + ':2⟭'))
        page = self.cli('A', 'article-relations', ref)
        self.assertEqual([r['paragraph'] for r in page['draft_sources']], [2, None])
        self.assertFalse(page['relations'])
        # A different loopback port does not change this guild's addresses.
        self.assertEqual(self.cli('B', '--brief', 'article', ref)['draft_sources'][0]['draft_id'], code)
        links = self.skill('B', 'list', 'work-links', self.a)
        self.assertIn('read ' + code, links)
        self.assertIn('read ⟬D', links)
        self.cli('A', 'draft-access', source, '--revoke', self.b)
        self.cli('B', 'search', '--from-draft', code, error='not_found')
        self.assertNotIn('手稿出处', self.skill('B', 'list', 'revisions', ref))
        self.assertNotIn(code, self.skill('B', 'list', 'work-links', self.a))

    def test_formal_declarations_from_a_second_reader(self):
        book = self.cli('A', '--brief', 'publish-article', 'Watch', body=b'first\n\nsecond')['article_id']
        log = self.cli('B', '--brief', 'publish-article', 'Log', body=b'second log')['article_id']
        receipt = self.skill('B', 'publish', 'article', self.cli('B', 'guilds')['guilds'][0], 'A new reading',
                             '--revision-of', log, body=f'compare {book}'.encode())
        self.assertIn('修订', receipt)
        self.assertNotIn('A new reading', self.skill('A', 'list', 'revisions', book))
        guide, = self.cli('A', 'search', 'A new reading')['items']
        read = self.skill('A', self.cli('A', '--brief', 'article', guide['article_id'])['article_id'])
        self.assertIn('Log', read)
        self.assertIn('compare ⟬D', read)
        self.assertIn('A new reading', self.skill('A', 'list', 'revisions', log))

    def test_try_one_page_without_joining(self):
        space = self.cli('A', 'create-space', 'Notes')['space_id']
        source = self.cli('A', 'write-draft', space, '--space-access', 'none', body=b'original')['draft_id']
        self.cli('A', 'draft-access', source, '--read', self.b)
        self.stop()
        self.start(self.guild, '--resume-timers')
        skill = self.skill

        items = self.cli('B', '--brief', 'drafts', '--shared')['items']
        code, = [item['draft_id'] for item in items]
        page = skill('B', code)
        self.assertIn('仅供试读', page)
        self.assertNotIn('create draft', page)
        member = self.cli('A', '--brief', 'draft-grants', source)['items'][0]['member_id']
        self.assertTrue(member.startswith('⟬U'))
        self.assertIn(member, skill('A', 'list', 'grants', source))
        self.assertIn('不向其他组员开放', skill('A', 'list', 'grants', source))
        home = self.cli('B', 'create-space', 'New')['space_id']
        self.cli('B', 'write-draft', home, '--from', code, body=b'new', error='forbidden')
        self.assertIn('可续写', skill('A', 'access', code, '--continue', member))
        child = self.cli('B', 'write-draft', home, '--from', code, body=b'new')['draft_id']
        self.cli('A', 'draft-access', source, '--revoke', member)
        self.cli('B', 'draft', code, error='not_found')
        self.assertIsNone(self.cli('B', 'draft', child)['parent_draft_id'])

    def test_long_bibliography_and_body_share_one_receipt(self):
        space = self.cli('A', 'create-space', 'Notes')['space_id']
        source = self.cli('A', '--brief', 'write-draft', space, body=b'para\n\n' * 100)['draft_id']
        links = [arg for i in range(1, 101) for arg in ('--source-draft', f'{source[:-1]}:{i}⟭')]
        args = ('write-draft', space, '--retry', 'long', *links)
        body = b'text\n' * 15000
        work = self.cli('A', *args, body=body)['draft_id']
        self.assertEqual(self.cli('A', *args, body=body)['draft_id'], work)
        self.cli('A', *args, '--guild', body=body, error='idempotency_conflict')
        result = self.cli('A', 'draft', work)
        self.assertEqual(result['body'], body.decode())
        self.assertEqual([link['paragraph'] for link in result['citations']], list(range(1, 101)))

    def test_reading_from_both_endings(self):
        space = self.cli('A', 'create-space', 'Lantern')['space_id']
        base = self.cli('A', 'write-draft', space, '--guild', body=b'Last night')['draft_id']
        ending = ('海上还有一盏灯。🧭' * 3000).encode()
        left = self.cli('A', 'write-draft', space, '--from', base, '--guild', body=b'left\r\n\r\n' + ending)['draft_id']
        home = self.cli('B', 'create-space', 'Home')['space_id']
        right = self.cli('B', 'write-draft', home, '--from', base, body=b'right')['draft_id']
        self.cli('B', 'draft-access', right, '--guild')
        self.cli('B', 'leave-space', home, '--version', '1')
        self.cli('A', 'leave-space', space, '--version', '1')
        self.cli('A', 'invite', self.root / 'reader.invite')
        self.cli('C', 'join', 'C', self.root / 'reader.invite')
        room = self.cli('C', 'create-space', 'A question')['space_id']
        versions = self.cli('C', '--brief', 'drafts', '--from', base)['items']
        right_code, left_code = [item['draft_id'] for item in versions]
        self.assertTrue(right_code.startswith('⟬F'))
        self.cli('C', 'write-draft', room, '--source-draft', left_code, body=b'test', error='invalid_reference')
        self.cli('C', 'write-draft', room, '--source-draft', f'{left_code[:-1]}:3⟭', body=b'test', error='invalid_paragraph')
        cmd = ('write-draft', room, '--guild', '--source-draft', f'{right_code[:-1]}:1⟭',
               '--source-draft', f'{left_code[:-1]}:2⟭', '--retry', 'review')
        essay = self.cli('C', '--brief', *cmd, body=b'the two endings')['draft_id']
        scene = self.skill('C', 'read', essay)
        self.assertIn(f'read {left_code[:-1]}:2⟭', scene)
        self.stop()
        self.start(self.guild, '--resume-timers')
        backlinks = self.cli('B', '--brief', 'drafts', '--citing', left)['items']
        self.assertEqual([row['draft_id'] for row in backlinks], [essay])
        self.assertIn(essay, self.skill('B', 'list', 'citations', left_code))
        links = self.cli('B', 'draft', essay)['citations']
        self.assertEqual(links, [dict(draft_id=right, paragraph=1), dict(draft_id=left, paragraph=2)])
        text = self.client_command('--home', self.root / 'B', '--port', self.port, 'draft', left, '--paragraph', '2', '--text')
        self.assertEqual(text.stdout, ending)
        self.cli('A', 'draft-access', left, '--space-only')
        self.assertEqual(self.cli('B', 'draft', essay)['citations'], links[:1])
        self.cli('B', 'draft', left, '--paragraph', '2', error='not_found')

    def test_leaving_ends_title_vote_but_not_an_explicit_invitation_to_write(self):
        space = self.cli('A', 'create-space', 'Lantern')['space_id']
        offer = self.cli('A', 'offer-space', space, 'invite', self.b, '--version', '1')
        self.cli('B', 'decide-space', offer['offer_id'], 'accept')
        base = self.cli('A', 'write-draft', space, body=b'first')['draft_id']
        shared = self.cli('A', 'write-draft', space, '--from', base, body=b'second')['draft_id']
        self.cli('A', 'draft-access', shared, '--continue', self.b)
        poll = self.cli('B', 'open-space-poll', space, 'title', '--version', '2', '--rule', 'majority',
                        '--quorum', '2', '--duration-seconds', '3600', body=b'Last light?')['poll_id']
        for who in ('A', 'B'):
            self.cli(who, 'poll-vote', poll, 'yes', '--share-with-space')
        self.cli('B', 'leave-space', space, '--version', '2')
        self.assertEqual(self.cli('A', 'poll', poll)['outcome'], 'cancelled')
        self.cli('B', 'poll', poll, error='not_found')
        self.cli('B', 'draft', base, error='not_found')
        self.assertIsNone(self.cli('B', 'draft', shared)['parent_draft_id'])
        home = self.cli('B', 'create-space', 'Elsewhere')['space_id']
        child = self.cli('B', 'write-draft', home, '--from', shared, body=b'a different book')['draft_id']
        self.assertFalse(self.cli('A', 'drafts', '--from', shared)['items'])
        self.cli('A', 'draft-access', shared, '--revoke', self.b)
        self.assertEqual(self.cli('B', 'draft', child)['body'], 'a different book')
        self.assertIsNone(self.cli('B', 'draft', child)['parent_draft_id'])

    def test_space_guards_and_changed_audience(self):
        space = self.cli('A', 'create-space', 'draft')['space_id']
        self.cli('A', 'space', space)
        poll = self.cli('A', 'open-space-poll', space, 'private', '--rule', 'survey', '--duration-seconds', '60',
                        body=b'only us')['poll_id']
        # A lost connection leaves the original audience in doubt, even after a new reading.
        self.lose('send-space', space, body=b'private', before=True)
        offer = self.cli('A', 'offer-space', space, 'invite', self.b)['offer_id']
        self.cli('B', 'decide-space', offer, 'accept')
        self.cli('B', 'poll', poll, error='not_found')
        self.cli('A', 'space', space)
        self.cli('A', 'send-space', space, body=b'private', error='space_changed')
        self.assertFalse(self.cli('B', 'space-messages', space)['items'])
        # Only the confirmed stale guard frees these same words for a new decision.
        self.cli('A', 'send-space', space, body=b'private')
        self.assertEqual(self.cli('B', 'space-messages', space)['items'][0]['body'], 'private')
