"""Typed references, continuation and per-slot recovery against isolated guilds."""
from contextlib import contextmanager
import json
import sys
import re
from unittest.mock import patch

from skills.yonder.scripts.client import client_rpc
from skills.yonder.scripts.client.addresses import AddressBook, Address, address_directory, address_scope
from skills.yonder.scripts.client.__main__ import run
from skills.yonder.scripts.client.transport import TransportError
from .command import SkillCase


class Objects(SkillCase):
    selection = ()

    def skill_command(self, *args, **kwargs):
        return super().skill_command(*self.selection, *args, **kwargs)

    def boot(self):
        self.server_command('init', self.guild, '--ubi-cap', '1000')
        self.start(self.guild)
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', 'invite', self.root / 'invite')
        self.b = self.cli('B', 'join', 'B', self.root / 'invite')['member_id']
        self.home = self.root / 'A'

    def test_offer_and_use_a_key_in_the_resident_language(self):
        def skill(who, *args):
            reply = self.skill_command('--port', self.port, '--home', self.root / who, *args)
            self.assertEqual(reply.returncode, 0, reply.stderr)
            return reply.stdout.decode()

        book = self.cli('A', '--brief', 'create-object')['object_id']
        peer = self.cli('B', '--brief', 'me')['member_id']
        guild = self.cli('A', 'guilds')['guilds'][0]
        key = re.search(r'钥匙 (⟬O\d+⟭)', skill('A', 'fix', 'object', book, '--place'))[1]
        terms = ('offer', 'key', key, book, '--by', peer, '--to', peer)
        first = re.search(r'⟬E\d+⟭', skill('A', *terms))[0]
        self.assertIn(first, skill('A', 'withdraw', 'key', first))
        second = re.search(r'⟬E\d+⟭', skill('A', *terms))[0]
        self.assertNotEqual(first, second)
        self.assertIn(second, skill('B', 'list', 'key-offers', guild))
        self.assertIn(book, skill('B', second))
        done = skill('B', 'unfix', 'object', book, '--using', second, '--to', peer)
        self.assertIn('已交给 ' + peer, done)
        self.assertIn(second, done)
        self.assertNotIn(second, skill('A', 'list', 'key-offers', guild))

    def test_explore_a_distant_notice_without_joining(self):
        resident = self.root / 'visitor'
        with address_scope(resident):
            issue = Address(100, 101, 'I', 8192)
            code = AddressBook().intern([issue])[issue]
        with patch.object(client_rpc, 'send', side_effect=AssertionError('offline')):
            reply = self.skill_command('--resident', resident, code, '?')
            self.assertEqual(reply.returncode, 0, reply.stderr)
            self.assertIn('签署承诺', reply.stdout.decode())
            self.assertNotIn('⟬C', reply.stdout.decode())
            self.assertNotEqual(self.skill_command('--resident', resident, code).returncode, 0)

    def test_private_residences_with_shared_skill(self):
        def skill(*args, body=b'', error=False):
            reply = self.skill_command(*args, body=body)
            self.assertEqual(bool(reply.returncode), error, reply.stderr)
            return (reply.stderr if error else reply.stdout).decode()

        alice, bob = (self.root / 'homes' / name / 'yonder' for name in ('Alice', 'Bob'))
        for guest in ('Alice', 'Bob'):
            self.cli('A', 'invite', self.root / guest)
        previous = self.server, self.port
        other = self.root / 'other'
        self.server_command('init', other, '--ubi-cap', '1000')
        self.start(other)
        try:
            with patch.object(self, 'selection', ('--resident', alice)):
                self.assertIn('尚无', skill('list', 'guilds'))
                skill('--port', previous[1], 'join', 'Alice', self.root / 'Alice', '--as', 'sea')
                sea = skill('list', 'guilds').split()[0]
                self.assertIn('Alice', skill('me', sea))
                skill('desk', error=True)
                skill('create', 'memory-key', sea)
                skill('create', 'memory-key', sea, error=True)
                own = re.search(r'⟬M\d+⟭', skill('send', 'me', sea, body=b'Private tide'))[0]
                self.assertNotIn('Private tide', skill('wake', sea))
                self.assertIn('Private tide', skill(own))
                self.assertIn(own, skill('list', 'mail', sea))
                self.assertIn(own, skill('list', 'mail', sea, '--self', '--keyword', 'tide'))
                self.assertIn('尚未送达', skill('send', 'me', sea, '--after', '5h', body=b'Wake later'))
                self.assertNotIn('Wake later', skill('list', 'mail', sea))
                skill('ack', own)
                self.assertIn('Private tide', skill('list', 'mail', sea))
                issue = re.search(r'⟬I\d+⟭', skill('publish', 'issue', sea, 'Tide', body=b'High'))[0]
                # The guild accepted, but the registration reply never arrived.
                send = client_rpc.send

                def lost(*args, **kwargs):
                    reply = send(*args, **kwargs)
                    if args[4] == 'join':
                        self.assertEqual(reply[0], 200)
                        raise TimeoutError
                    return reply

                join = ('--port', self.port, 'join', 'Ada', '--as', 'hill')
                with patch.object(client_rpc, 'send', side_effect=lost):
                    skill(*join, body=(other / 'root.invite').read_bytes(), error=True)
                self.assertNotIn('hill', skill('list', 'guilds'))
                skill(*join)  # No second invitation or key required.
                halls = dict(line.split() for line in skill('list', 'guilds').splitlines())
                hill, = set(halls) - {sea}
                self.assertEqual(halls, {sea: 'sea', hill: 'hill'})
                self.assertIn('Ada', skill('desk', hill))
                self.assertNotIn('Private tide', skill('wake', hill))
                self.assertIn('memory_not_enabled', skill('send', 'me', hill, body=b'no key', error=True))
                self.assertIn(sea, skill('list', 'people', sea, '--skills'))
                self.assertIn(hill, skill('list', 'history', hill))
                skill('list', 'messages', hill)
                skill('list', 'watches', sea)
                skill('list', 'restrictions', hill)
                skill('send', hill, '--public', '--ref', issue, body=b'wrong origin', error=True)
                self.assertNotIn('Tide', skill('list', 'issues', hill))
                self.assertIn('High', skill(issue))
                skill('--port', self.port, 'join', '--as', '../bad', error=True)
                skill('--port', self.port, 'join', '--as', 'elsewhere', error=True)
                with patch.object(self, 'selection', ('--resident', bob)):
                    self.assertIn('尚无', skill('list', 'guilds'))
                    skill('--port', previous[1], 'join', 'Bob2', self.root / 'Bob', '--as', 'sea')
                    self.assertIn('Bob2', skill('me', skill('list', 'guilds').split()[0]))
                    self.assertIn('unknown_reference', skill('resolve', issue, error=True))
                self.assertIn('Alice', skill('me', sea))
                # Swapping whole member directories bypasses a per-file ownership
                # marker, but must not let Alice post as Bob in the same guild.
                (alice / 'guilds/sea').rename(alice / 'saved')
                (bob / 'guilds/sea').rename(alice / 'guilds/sea')
                with patch.object(client_rpc, 'send', wraps=send) as requests:
                    self.assertIn('wrong_reference_origin', skill('send', sea, '--public', body=b'not mine', error=True))
                    self.assertEqual([call.args[4] for call in requests.call_args_list], ['me'])
                with patch.object(client_rpc, 'send', side_effect=AssertionError('offline')):
                    self.assertIn(hill, skill('list', 'guilds'))
        finally:
            self.stop()
            self.server, self.port = previous

    def test_shared_addresses_not_permissions_or_routes(self):
        article = self.cli('A', '--brief', 'publish-article', '@U123456', body=b'@R99999')['article_id']
        self.assertEqual(self.cli('B', '--brief', 'search', '@U123456')['items'][0]['article_id'], article)
        self.assertEqual(self.cli('B', 'article', article)['body'], '@R99999')
        self.cli('B', 'article-access', article, '--share-with-guests', error='forbidden')
        book = AddressBook()
        address = book.lookup([article])[article]
        foreign = Address(address.node, address.guild ^ 3, 'U', int(self.b, 16))
        code = book.intern([foreign])[foreign]
        with patch.object(client_rpc, 'send', wraps=client_rpc.send) as send:
            self.cli('A', 'give-object', '0000000000000005', code, error='wrong_reference_origin')
            self.assertEqual([c.args[-3] for c in send.call_args_list], ['me'])
            send.reset_mock()
            self.cli('A', 'dm', code, body=article.encode(), error='wrong_reference_origin')
            self.assertFalse(any(c.args[-3] == 'send' for c in send.call_args_list))
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 0)

    @contextmanager
    def residences(self, first_port, second_port):
        # Register the existing test identities and keep the test's address book intact.
        root = self.root / 'resident'
        root.mkdir(mode=0o700)
        address_directory().rename(root / 'addresses')
        folder = root / 'guilds'
        folder.mkdir(mode=0o700)
        with patch.object(self, 'selection', ('--resident', root)):
            for name, port in [('A', first_port), ('C', second_port)]:
                (self.root / name).rename(folder / name)
                reply = self.skill_command('--port', port, 'join', '--as', name)
                self.assertEqual(reply.returncode, 0, reply.stderr)
            yield folder

    def test_read_across_authorized_nodes_only(self):
        local = self.cli('A', '--brief', 'post-issue', 'Here', body=b'here')['issue_id']
        previous = self.server, self.port
        other = self.root / 'other'
        self.server_command('init', other, '--ubi-cap', '1000')
        self.start(other)
        try:
            self.cli('C', 'join', 'C', other / 'root.invite')
            article = self.cli('C', '--brief', 'publish-article', 'There', body=b'there')['article_id']
            other_port = self.port
            self.port = previous[1]
            peer = self.cli('B', '--brief', 'me')['member_id']
            sent = self.cli('A', 'dm', self.b, body=f'{article}{local}'.encode())
            self.assertEqual(self.cli('B', '--brief', 'message', sent['message_id'])['body'], article + local)
            args = dict(port=None, action='read', refs=[article, local, article])
            self.assertEqual(run(args | dict(home=self.home))[1]['failed'], 2)
            with self.residences(self.port, other_port) as folder:
                args['resident'] = folder.parent
                status, result = run(args)
                self.assertEqual(status, 200, result)
                self.assertEqual([row['result']['body'] for row in result['items']], ['there', 'here', 'there'])
                # Reading the other shelf must not require a live default guild.
                with patch.object(client_rpc, 'send', wraps=client_rpc.send) as calls:
                    status, result = run(args | {'refs': [article, article]})
                    self.assertEqual(status, 200, result)
                    self.assertEqual([c.args[4] for c in calls.call_args_list], ['me', 'article', 'article'])
                    self.assertNotIn(int(self.port), [c.args[0] for c in calls.call_args_list])
                # Mentioning the other shelf is not a visit. Waiting for its revisions would be.
                with patch.object(client_rpc, 'send', wraps=client_rpc.send) as calls:
                    self.skill_command('send', peer, body=article.encode()).check_returncode()
                    self.assertEqual({c.args[0] for c in calls.call_args_list}, {int(self.port)})
                    calls.reset_mock()
                    refused = self.skill_command('send', peer, '--on-revision', article, body=b'later')
                    self.assertIn(b'wrong_reference_origin', refused.stderr)
                    calls.assert_not_called()
                # An authorized credential for the wrong guild must not receive the object query.
                (folder / 'C').rename(folder / 'backup')
                (folder / 'A').rename(folder / 'C')
                with patch.object(client_rpc, 'send', wraps=client_rpc.send) as calls:
                    status, result = run(args | {'refs': [article]})
                    self.assertEqual(result['items'][0]['result']['error'], 'wrong_reference_origin')
                    self.assertEqual([c.args[4] for c in calls.call_args_list], ['me'])
        finally:
            self.stop()
            self.server, self.port = previous

    def test_skill_destinations_across_two_guilds(self):
        def skill(*args, body=b'', error=None):
            reply = self.skill_command(*args, body=body)
            if error:
                self.assertNotEqual(reply.returncode, 0)
                self.assertIn(error, reply.stderr.decode())
            else:
                self.assertEqual(reply.returncode, 0, reply.stderr)
                return reply.stdout.decode()

        local = self.cli('A', '--brief', 'post-issue', 'Here', body=b'here')['issue_id']
        previous = self.server, self.port
        other = self.root / 'other'
        self.server_command('init', other, '--ubi-cap', '1000')
        self.start(other)
        try:
            second = self.cli('C', 'join', 'C', other / 'root.invite')
            self.cli('C', 'claim-ubi', '--amount', '1000')
            self.cli('C', 'invite', self.root / 'other.invite')
            peer = self.cli('D', '--brief', 'join', 'D', self.root / 'other.invite')['member_id']
            space = self.cli('C', '--brief', 'create-space', 'study')['space_id']
            second_code = self.cli('C', 'guilds')['guilds'][0]
            self.cli('D', 'dm', second['member_id'], body=f'How about {local}?'.encode())
            other_port = self.port
            self.port = previous[1]
            first_code = self.cli('A', 'guilds')['guilds'][0]
            with patch.object(self, 'selection', ('--home', self.home)):
                skill('publish', 'issue', second_code, 'no', body=b'no', error='wrong_reference_origin')
            with self.residences(self.port, other_port) as folder:
                halls = skill('list', 'guilds')
                for code in first_code, second_code:
                    self.assertIn(code, halls)
                    self.assertIn(code, skill(code))
                self.assertIn(second['member_id'], skill('me', second_code))
                # A visit elsewhere in the middle of a batch cannot take over its pen.
                batch = [dict(action='read', ref=local), dict(action='read', ref=second_code),
                         dict(action='send', member_id=peer, body='wrong origin'),
                         dict(action='publish', object='article', title='Home', body='at home')]
                with patch.object(sys, 'stdin') as stdin, patch.object(client_rpc, 'send', wraps=client_rpc.send) as calls:
                    stdin.buffer.read.side_effect = [json.dumps(batch).encode(), b'']
                    status, result = run(dict(resident=folder.parent, action='batch', guild_id=first_code, port=int(other_port)))
                self.assertEqual(status, 207, result)
                self.assertEqual([row['status'] for row in result['items']], [200, 200, 400, 200])
                self.assertEqual(result['items'][2]['result']['error'], 'wrong_reference_origin')
                requests = [(c.args[0], c.args[4]) for c in calls.call_args_list]
                self.assertEqual(requests, [(int(self.port), 'me'), (int(self.port), 'issue'),
                                            (int(other_port), 'me'), (int(other_port), 'lobby'),
                                            (int(self.port), 'publish-article')])
                # Leave the arrival guild through the question, then reply on the original thread.
                envelope = skill('desk', second_code)
                mid = re.search(r'⟬M\d+⟭', envelope)[0]
                original = skill(mid)
                self.assertIn(f'公会 {second_code}', original)
                self.assertIn(peer, original)
                question = re.search(r'⟬I\d+⟭', original)[0]
                board = skill(question)
                self.assertIn(f'公会 {first_code}', board)
                self.assertNotIn(f'send {question}', board)
                self.assertIn('here', board)
                skill('send', re.search(r'⟬R\d+⟭', original)[0], body=f'I read {question}.'.encode())
                self.assertIn(f'I read {local}.', skill(re.search(r'⟬R\d+⟭', original)[0]))
                skill('publish', 'issue', space, 'Private', body=b'space')
                skill('publish', 'issue', second_code, 'There', body=local.encode())
                self.assertIn('There', skill('mentions', question, '--in', second_code))
                self.assertNotIn('There', skill('mentions', question))
                self.assertIn('I read', skill('mentions', question, '--in', re.search(r'⟬R\d+⟭', original)[0]))
                skill('mentions', mid, '--in', first_code, error='invalid_reference')
                self.assertIn('Private', skill('list', 'issues', space))
                public = skill('list', 'issues', second_code)
                self.assertNotIn('Private', public)
                self.assertIn('There', public)
                self.assertNotIn('There', skill('list', 'issues', first_code))
                issue = re.search(r'⟬I\d+⟭', public)[0]
                self.assertIn(local, skill(issue))
                self.assertIn('There', skill(local, issue))
                skill('send', second_code, '--public', body=f'{issue} progress'.encode())
                self.assertIn('progress', skill('list', 'messages', second_code))
                letter = skill('send', peer, body=local.encode())
                room = re.search(r'⟬R\d+⟭', letter)[0]
                self.assertIn(room, skill('list', 'chats', second_code))
                self.assertNotIn(room, skill('list', 'chats', first_code))
                skill('send', room, body=b'follow up')
                skill(room, '--unread')
                skill('read', 'wallet', issue, error='wrong_reference_type')
                skill('publish', 'issue', local, 'Wrong', body=b'no', error='wrong_reference_type')
                (folder / 'C').rename(folder / 'backup')
                (folder / 'A').rename(folder / 'C')
                skill('send', room, body=b'no', error='wrong_reference_origin')
        finally:
            self.stop()
            self.server, self.port = previous

    def test_cross_guild_prose_and_long_original(self):
        book = AddressBook()
        foreign = Address(100, 101, 'D', 8192)
        code = book.intern([foreign])[foreign]
        issue = self.cli('A', '--brief', 'post-issue', 'Index', body=b'Compare methods')['issue_id']
        place = code[:-1] + ':3⟭'
        text = f'⟬⟬D12⟭⟭ {place}{issue} {place} \ufffc {{{foreign.stable}}}'
        for prefix in ('', 'a'*65534, 'b'*(65535 - len('⟬D12⟭ '.encode()))):
            sent = self.cli('A', 'dm', self.b, body=(prefix + text).encode())
            letter = self.cli('B', '--brief', 'message', sent['message_id'])
            self.assertEqual(letter['body'], prefix + text)
        self.cli('A', 'publish-article', 'Original', body=text.encode())
        hit, = self.cli('B', '--brief', 'search', code)['items']
        self.assertIn(place, hit['excerpt'])
        guild = self.cli('B', '--brief', 'me')['guild_id']
        self.cli('B', 'mentions', place, issue, error='scope_required')
        result = self.cli('B', '--brief', 'mentions', place, issue, '--in', guild)
        source, = result['items']
        self.assertEqual(source['source'], hit['article_id'])
        self.assertEqual(result['targets'], [place, issue])
        self.assertEqual(result['scope'], guild)
        self.assertEqual(self.cli('B', '--brief', 'search', place)['items'], [hit])
        self.assertFalse(self.cli('B', 'search', place.replace(':3', ':8'))['items'])
        self.cli('A', 'chat', body='⟬D99999⟭'.encode(), error='unknown_reference')
        self.cli('A', 'chat', body='⟬D1'.encode(), error='invalid_reference')
        sent = self.cli('A', 'dm', self.b, '--literal', body='⟬D1⟭'.encode())
        self.assertEqual(self.cli('B', '--brief', 'message', sent['message_id'])['body'], '⟬⟬D1⟭⟭')

    def test_completed_transfer_with_missing_book(self):
        code = self.cli('B', '--brief', 'me')['member_id']
        obj = self.cli('A', 'create-object')['object_id']
        (address_directory() / 'references.sqlite3').unlink()
        self.cli('A', 'give-object', obj, code, error='reference_cache_unavailable')
        receipt = self.cli('A', '--brief', 'give-object', obj, self.b)
        self.assertRegex(receipt['event_id'], r'^[a-f0-9]{16}$')
        self.assertIn('warning', receipt)
        self.assertEqual(self.cli('B', 'objects')['items'][0]['object_id'], obj)

    def test_read_paragraph_and_reuse_without_creating_an_address(self):
        book = self.cli('A', '--brief', 'publish-article', 'Math', body=b'before\n\nresult\n\nafter')['article_id']
        place = book[:-1] + ':2⟭'
        whole, pinpoint = self.cli('A', 'resolve', book, place)['refs']
        self.assertEqual(pinpoint, whole + ':2')
        result = self.cli('B', 'read', place, pinpoint)
        for entry in result['items']:
            self.assertEqual(entry['result']['body'], 'result')
        self.assertEqual(self.cli('B', 'article', place)['body'], 'result')
        self.cli('A', 'article', place, '--paragraph', '1', error='invalid_reference')
        self.cli('A', 'publish-article', 'Correction', '--revision-of', place, body=b'no', error='invalid_reference')
        for suffix in ('0', '02', '-2', '9' * 100):
            self.cli('A', 'chat', body=place.replace(':2', ':' + suffix).encode(), error='invalid_reference')

    def test_typed_read_originals_and_cross_site(self):
        article = self.cli('A', '--brief', 'publish-article', 'text', body=b'abc' * 500)['article_id']
        task = self.cli('B', 'post-issue', 'task', body=b'test')['issue_id']
        code = self.cli('A', '--brief', 'issues')['items'][0]['issue_id']
        self.assertRegex(article, r'^⟬D[1-9][0-9]*⟭$')
        self.assertRegex(code, r'^⟬I[1-9][0-9]*⟭$')
        self.cli('A', 'give-object', article, self.b, error='wrong_reference_type')
        link = self.cli('A', 'resolve', article)['refs'][0]
        self.cli('A', 'issue', link, error='wrong_reference_type')
        self.assertEqual(self.cli('B', 'article', link)['body'], 'abc' * 500)
        self.cli('A', '--port', '1', 'article', link, error='client_error')
        status, data = run(dict(home=self.home, port=int(self.port), action='read', refs=[article, task, code]))
        self.assertEqual((status, data['failed']), (207, 1))
        book, error, job = [row['result'] for row in data['items']]
        self.assertEqual(book['ref'], link)
        self.assertEqual(book['body'], 'abc' * 500)
        self.assertEqual(error['error'], 'ambiguous_reference')
        self.assertEqual(job['issue_id'], task)
        self.assertNotIn('preview', job)
        self.assertNotIn('preview', self.cli('A', '--brief', 'read', code)['items'][0]['result'])
        self.assertEqual(self.cli('A', 'issue', code)['body'], 'test')
        (address_directory() / 'references.sqlite3').unlink()
        again = self.cli('A', 'read', link)['items'][0]['result']
        self.assertEqual((again['ref'], again['body']), (link, book['body']))
        self.assertEqual(self.cli('B', 'article', link)['body'], book['body'])

    def test_clause_and_reviewer_must_share_an_origin(self):
        form = self.cli('B', '--brief', 'create-clause', 'Review', 'Check {result}', '--backing')
        clause, revision = form['clause_id'], form['event_id']
        book = AddressBook()
        address = book.lookup([clause])[clause]
        foreign = Address(address.node, address.guild ^ 3, 'U', int(self.b, 16))
        reviewer = book.intern([foreign])[foreign]
        with patch.object(client_rpc, 'send') as send:
            self.cli('A', 'create-clause', 'Copy', 'Check {result}', '--source', clause, revision,
                     '--reviewer', reviewer, error='wrong_reference_origin')
            self.cli('A', 'fill-clause', clause, clause, error='wrong_reference_type')
            send.assert_not_called()

    def test_continuation_uses_displayed_boundary_and_exact_filters(self):
        for n in range(7):
            self.cli('A', 'publish-article', f'needle{n}', body=b'notes')
        first = self.cli('A', '--brief', 'search', 'needle')
        self.assertEqual(len(first['items']), 5)
        self.cli('A', 'search', 'needle', '--mine', '--next', error='no_next_page')
        self.cli('A', 'search', 'other', '--next', error='no_next_page')
        self.cli('B', 'search', 'needle', '--next', error='no_next_page')
        self.cli('A', '--port', '1', 'search', 'needle', '--next', error='no_next_page')
        last = self.cli('A', 'search', 'needle', '--next')
        self.assertEqual([x['title'] for x in last['items']], ['needle1', 'needle0'])
        manual = self.cli('A', 'search', 'needle', '--before', first['next_before'])
        self.assertEqual(manual['items'], last['items'])
        self.cli('A', 'search', 'needle', '--next', error='no_next_page')
        self.assertNotIn(b'needle', (self.home / 'references.sqlite3').read_bytes())

    def test_batch_addresses_each_use_independently(self):
        space = self.cli('A', 'create-space')
        note = dict(action='send', body='tide', space_id=space['space_id'], version=space['version'])
        bio = dict(action='send', describe='self', body='harbour')
        self.cli('A', 'batch', body=json.dumps([note, bio | note]).encode(), error='invalid_batch')
        self.assertFalse(self.cli('A', 'space-messages', space['space_id'])['items'])
        rows = self.cli('A', 'batch', body=json.dumps([note, bio]).encode())['items']
        self.assertEqual([x['action'] for x in rows], ['send', 'send'])
        self.assertEqual(rows[0]['result']['space_id'], note['space_id'])
        self.assertTrue(rows[1]['result']['published'])

    def test_resume_skips_confirmed_slots_after_middle_commit(self):
        existing = len(self.cli('B', 'fund')['items'])
        fund = dict(action='create-fund', amount_g=7)
        body = json.dumps([fund, fund, dict(action='send', member_id=self.b, body='private batch text')]).encode()
        original = client_rpc.send
        keys = []

        def lose(*args):
            keys.append(args[-1])
            reply = original(*args)
            if len(keys) == 2:
                raise TransportError('direct', ConnectionResetError())
            return reply

        with patch.object(sys, 'stdin') as stdin, patch.object(client_rpc, 'send', side_effect=lose):
            stdin.buffer.read.side_effect = [body, b'']
            status, partial = run(dict(home=self.home, action='batch', port=int(self.port)))
            self.assertEqual((status, partial['failed']), (207, 1))
            self.assertEqual([row['status'] for row in partial['items']], [200, 1, 200])
            self.assertEqual(partial['items'][1]['result']['outcome'], 'unknown')
        # Refusing this connection cannot undo the second fund. The other two
        # receipts already exist; neither needs another trip to the guild.
        with patch.object(sys, 'stdin') as stdin, patch.object(client_rpc, 'send', return_value=(403, dict(error='forbidden'))) as send:
            stdin.buffer.read.side_effect = [body, b'']
            status, refused = run(dict(home=self.home, action='batch', port=int(self.port)))
            self.assertEqual(status, 207)
            send.assert_called_once()
            self.assertEqual(send.call_args.args[-1], keys[1])
            self.assertEqual(refused['items'][1]['result']['outcome'], 'unknown')
        self.assertNotIn(b'private batch text', (self.home / 'writes.sqlite3').read_bytes())
        self.assertEqual(len(self.cli('B', 'fund')['items']), existing + 2)
        rows = self.cli('A', 'batch', body=body)['items']
        self.assertEqual([r['result'].get('skipped', False) for r in rows], [True, False, True])
        self.assertTrue(rows[1]['result']['resumed'])
        self.assertEqual(len({r['result']['event_id'] for r in rows}), 3)
        self.assertEqual(len(self.cli('B', 'fund')['items']), existing + 2)
        self.cli('A', 'batch', body=body)
        self.assertEqual(len(self.cli('B', 'fund')['items']), existing + 4)

    def test_a_refusal_only_settles_its_own_slot(self):
        fund = dict(action='create-fund', amount_g=7)
        body = json.dumps([fund, fund]).encode()
        refused = 403, dict(error='forbidden', outcome='rejected')

        def submit(*replies):
            with patch.object(sys, 'stdin') as stdin, patch.object(client_rpc, 'send', side_effect=replies):
                stdin.buffer.read.side_effect = [body, b'']
                status, response = run(dict(home=self.home, action='batch', port=int(self.port)))
            self.assertEqual(status, 207)
            return [row['result']['outcome'] for row in response['items']]

        self.assertEqual(submit((200, {}), refused), ['unknown', 'rejected'])
        self.assertEqual(submit(refused, refused), ['unknown', 'rejected'])

    def test_skill_partial_receipts_and_strict_batch(self):
        data = [dict(action='publish', object='article', title='draft', body='text'), dict(action='read', ref='⟬unknown')]
        for skipped in (False, True):
            reply = self.skill_command('--home', self.home, 'batch', self.cli('A', 'guilds')['guilds'][0], body=json.dumps(data).encode())
            self.assertEqual((reply.returncode, reply.stderr), (1, b''))
            text = reply.stdout.decode()
            self.assertIn('⟬D', text)
            self.assertEqual('未重发' in text, skipped)
            self.assertIn('unknown_reference', text)
        self.assertEqual(len(self.cli('A', 'search')['items']), 1)
        for bad in (b'[]', b'[{"action":"send","public":true,"body":"a","body":"b"}]', b'[{"action":"batch"}]',
                    b'[{"action":"send","public":true,"body":"send nothing"},{"action":"read","ref":"@a","home":"x"}]',
                    b' ' * 131073):
            self.cli('A', 'batch', body=bad, error='invalid_batch')
        self.assertFalse(self.cli('B', 'messages')['items'])


class CrossGuildMentions(SkillCase):
    def skill(self, who, *args, body='', failed=False):
        result = self.skill_command('--resident', self.root / who, *args, body=body.encode())
        self.assertEqual(result.returncode, int(failed), result.stderr or result.stdout)
        return result.stdout.decode()

    def boot(self):
        self.halls = {}
        for guild, members in [('x', 'A'), ('y', 'AB'), ('z', 'BC'), ('q', 'CA')]:
            path = self.root / guild
            self.server_command('init', path, '--ubi-cap', '1000')
            # Keep all four servers live; unwind stop() against each in reverse order.
            self.enterContext(patch.object(self, 'server', None))
            self.addCleanup(self.stop)
            self.start(path)
            invite = path / 'root.invite'
            for who in members:
                if who != members[0]:
                    invite = self.root / f'{guild}.invite'
                    self.skill(members[0], 'claim', 'ubi', self.halls[members[0], guild], '--amount', '31')
                    self.skill(members[0], 'invite', self.halls[members[0], guild], invite)
                joined = self.skill(who, '--port', self.port, 'join', who, invite, '--as', guild)
                self.halls[who, guild] = re.search(r'⟬G\d+⟭', joined)[0]

    def test_mention_returns_to_its_original_through_two_nonmembers(self):
        published = self.skill('A', 'publish', 'article', self.halls['A', 'x'], 'Tide', body='First\n\nEarlier\n\nOnly on x')
        original = code = re.search(r'⟬D\d+⟭', published)[0][:-1] + ':3⟭'
        # Give each address book a different history before the first mention arrives.
        for who, guild in [('B', 'y')] * 8 + [('C', 'z'), ('C', 'q')] * 8:
            self.skill(who, 'publish', 'article', self.halls[who, guild], 'Local', body='Unrelated')
        codes = {original}
        for sender, guild, reader in [('A', 'y', 'B'), ('B', 'z', 'C'), ('C', 'q', 'A')]:
            home, away = self.halls[sender, guild], self.halls[reader, guild]
            if sender == 'A':
                self.skill(reader, 'send', away, '--describe', body=reader)
                people = self.skill(sender, 'list', 'people', home, '--keyword', reader)
                self.skill(sender, 'send', re.search(r'⟬U\d+⟭', people)[0], body=f'See {code}.')
                desk = self.skill(reader, 'desk', away)
                result = self.skill(reader, re.search(r'⟬M\d+⟭', desk)[0])
            elif sender == 'B':
                self.skill(sender, 'publish', 'issue', home, 'Question', body=f'See {code}.')
                board = self.skill(reader, 'list', 'issues', away)
                result = self.skill(reader, re.search(r'⟬I\d+⟭', board)[0])
            else:
                self.skill(sender, 'publish', 'article', home, 'History', body=f'Unresolved³\n\n³ See {code}.')
                shelf = self.skill(reader, 'list', 'articles', away, '--keyword', 'History')
                result = self.skill(reader, re.search(r'⟬D\d+⟭', shelf)[0])
            self.assertNotIn('Only on x', result)
            code = re.search(r'See (⟬D\d+:3⟭)\.', result)[1]
            if reader != 'A':
                with patch.object(client_rpc, 'send', side_effect=AssertionError('no local membership')):
                    refusal = self.skill(reader, code, failed=True)
                self.assertIn('wrong_reference_origin', refusal)
                self.assertIn(f'正文里提及 {code}', refusal)
                codes.add(code)
        self.assertEqual(len(codes), 3)
        self.assertEqual(code, original)
        passage = self.skill('A', code)
        self.assertIn('Only on x', passage)
        self.assertNotIn('Earlier', passage)
