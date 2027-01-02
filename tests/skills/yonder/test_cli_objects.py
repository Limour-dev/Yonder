"""Typed references and recovery in the resident language."""
from unittest.mock import patch
import re

from skills.yonder.scripts.client.addresses import Address, AddressBook, address_scope
from skills.yonder.scripts.client import client_rpc
from .command import SkillCase


class Objects(SkillCase):
    def boot(self):
        self.server_command('init', self.guild, '--ubi-cap', '1000')
        self.start(self.guild)
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        self.cli('A', 'invite', self.root / 'invite')
        self.b = self.cli('B', 'join', 'B', self.root / 'invite')['member_id']
        self.home = self.root / 'A'

    def test_resident_interiors_are_not_unnamed_spaces(self):
        guild = self.cli('A', 'guilds')['guilds'][0]
        def view(*args):
            reply = self.skill_command('--port', self.port, '--home', self.home, *args)
            self.assertEqual(reply.returncode, 0, reply.stderr)
            return reply.stdout.decode()

        places = view('list', 'spaces', guild)
        self.assertIn('「世界」的内部', places)
        self.assertNotIn('「B」的内部', places)
        own = re.search(r'我自己 +查看 read (⟬S\d+⟭)', places)[1]
        self.assertIn('随身物', view('read', own))
        self.assertIn('我的内部', view('list', 'passages', guild))
        self.assertIn('我的内部', view('list', 'authorities', guild))

    def test_knock_from_a_shared_address(self):
        def visit(who, *args, body=''):
            reply = self.skill_command('--port', self.port, '--home', self.root / who, *args, body=body.encode())
            self.assertEqual(reply.returncode, 0, reply.stderr)
            return reply.stdout.decode()

        place = self.cli('A', '--brief', 'create-space', 'Garden')['space_id']
        guild = self.cli('B', 'guilds')['guilds'][0]
        host = self.cli('A', '--brief', 'me')['member_id']
        visit('A', 'send', guild, '--public', body='门口 ' + place)
        letter = visit('B', 'list', 'messages', guild)
        door = re.search(r'门口 (⟬S\d+⟭)', letter)[1]
        visit('B', 'carry', 'reference', guild, door)
        self.assertIn('敲门', visit('B', 'send', door, '--knock', body='可以进来吗？'))
        mail = visit('A', 'list', 'messages', place, '--knock')
        self.assertIn('可以进来吗？', mail)
        self.assertIn('可以进来吗？', visit('A', 'list', 'messages', guild, '--knock'))
        peer = re.search(r'--member (⟬U\d+⟭)', mail)[1]
        self.assertNotEqual(peer, host)
        visit('A', 'grant', 'entry', place, '--member', peer)
        visit('B', 'enter', door)

    def test_offer_and_use_a_key_in_the_resident_language(self):
        def skill(who, *args):
            reply = self.skill_command('--port', self.port, '--home', self.root / who, *args)
            self.assertEqual(reply.returncode, 0, reply.stderr)
            return reply.stdout.decode()

        book = self.cli('A', '--brief', 'create-object')['object_id']
        peer = self.cli('B', '--brief', 'me')['member_id']
        guild = self.cli('A', 'guilds')['guilds'][0]
        space = self.cli('A', '--brief', 'spaces')['items'][-1]['space_id']
        self.cli('A', 'send', '--space', space, body=book.encode())
        key = re.search(r'钥匙 (⟬O\d+⟭)', skill('A', 'fix', 'object', book))[1]
        terms = ('offer', 'key', key, book, '--by', peer, '--to', peer)
        offer = re.search(r'⟬E\d+⟭', skill('A', *terms))[0]
        self.assertIn(offer, skill('B', 'list', 'key-offers', guild))
        self.assertIn(book, skill('B', offer))
        done = skill('B', 'unfix', 'object', book, '--using', offer, '--to', peer)
        self.assertIn('已交给 ' + peer, done)
        self.assertIn(offer, done)
        self.assertNotIn(offer, skill('A', 'list', 'key-offers', guild))

    def test_explore_a_distant_promise_without_joining(self):
        resident = self.root / 'visitor'
        with address_scope(resident):
            promise = Address(100, 101, 'V', 8192)
            code = AddressBook().intern([promise])[promise]
        with patch.object(client_rpc, 'send', side_effect=AssertionError('offline')):
            reply = self.skill_command('--resident', resident, code, '?')
            self.assertEqual(reply.returncode, 0, reply.stderr)
            self.assertIn('签署承诺', reply.stdout.decode())
            self.assertNotIn('⟬C', reply.stdout.decode())
            self.assertNotEqual(self.skill_command('--resident', resident, code).returncode, 0)
