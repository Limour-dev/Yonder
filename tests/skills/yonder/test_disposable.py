"""A portable credential opens the same guild, not the same short codes."""
import json
import re
import shutil

from skills.yonder.scripts.client.addresses import Address, AddressBook, address_scope, origin_of
from .command import SkillCase


class Disposable(SkillCase):
    def view(self, *args, body=b''):
        result = self.skill_command('--resident', self.home, *args, body=body)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.decode()

    def discover(self):
        guild = re.search('⟬G[0-9]+⟭', self.view('list', 'guilds'))[0]
        self.assertEqual(self.view(), self.view(guild))
        self.assertRegex(self.view(guild, '?'), '⟬[QC][0-9]+⟭')
        return guild

    def test_new_session(self):
        self.home = self.root / 'resident'
        self.view('--port', self.port, 'join', 'Alice', self.guild / 'root.invite', '--as', 'sea')
        who = 'resident/guilds/sea'
        me = self.cli(who, 'me')
        pair = origin_of(me)
        self.cli(who, 'claim-ubi', '--amount', '1000')
        self.cli(who, 'invite', self.root / 'invite')
        peer = self.cli('B', 'join', 'Bob', self.root / 'invite')['member_id']
        paper = self.cli(who, 'publish-article', 'lake', body=b'first\n\nsecond')['article_id']
        guild = self.discover()
        work = re.search('⟬V[0-9]+⟭', self.view('sign', '译稿', guild))[0]
        menu = json.loads(self.view(work, '--format=json', '?'))['paths']
        form = next(p['ref'] for p in menu if p['title'].startswith('出资保障'))
        query = re.search('⟬Q[0-9]+⟭', self.view('list', 'articles', guild))[0]
        funds = self.cli(who, 'wallet')['available_g']
        book = AddressBook()
        alice = Address(*pair, 'U', int(me['member_id'], 16))
        bob = Address(*pair, 'U', int(peer, 16))
        article = Address(*pair, 'D', int(paper, 16))
        distant = article._replace(node=12, guild=13)
        with address_scope(self.home):
            before = book.intern([alice, bob, article, distant])
            originals = book.lookup([work, form, query])
        body = f"look {before[alice]} {before[article][:-1]}:2⟭ {before[bob]} {before[distant]}"
        self.view('send', guild, '--public', body=body.encode())
        letter = self.cli('B', 'messages')['items'][0]
        self.assertNotIn('⟬', letter['body'])
        self.assertIn(article.frame(':2'), letter['body'])
        self.assertIn(distant.frame(), letter['body'])
        message = Address(*pair, 'M', int(letter['message_id'], 16))
        caches = list(self.home.rglob('*.sqlite3*'))
        self.assertTrue(caches)
        for path in caches:
            path.unlink()
        # Choose a different order deliberately. No old name is an input here.
        with address_scope(self.home):
            after = book.intern([article, message])
            self.assertNotEqual(before[article], after[article])
            refs = book.intern(originals.values())
        self.assertIn('译稿', self.view(refs[originals[work]]))
        self.view(refs[originals[form]], '?')
        self.assertIn('lake', self.view(refs[originals[query]]))
        self.assertEqual(funds, self.cli(who, 'wallet')['available_g'])
        self.discover()
        page = self.view(after[message])
        with address_scope(self.home):
            seen = book.lookup(re.findall('⟬[UD][0-9]+⟭', page))
            after.update({address: code for code, address in seen.items()})
        for address in (alice, bob, distant):
            self.assertIn(address, seen.values())
        paragraph = after[article][:-1] + ':2⟭'
        self.assertIn(paragraph, page)
        self.assertIn('second', self.view(paragraph))
        self.assertIn('Bob', self.view(after[bob]))
        self.view('send', after[bob], body=paragraph.encode())
        # Losing only the references file must not affect membership or finance.
        (self.home / 'cache/references.sqlite3').unlink()
        self.discover()
        self.assertEqual(funds, self.cli(who, 'wallet')['available_g'])
        old = self.home
        self.home = self.root / 'fresh'
        key = self.home / 'guilds/sea/member.key'
        for parent in (self.home, key.parent.parent, key.parent):
            parent.mkdir(mode=0o700)
        shutil.copy2(old / key.relative_to(self.home), key)
        current = self.discover()
        self.assertIn('look', self.view('list', 'messages', current))
        with address_scope(self.home):
            self.assertEqual(book.resolve(current)[0].origin, pair)

    def test_no_membership_still_lists_and_explicit_receipt_survives_cache_loss(self):
        self.home = self.root / 'resident'
        self.assertEqual(self.view(), self.view('list', 'guilds'))
        self.view('--port', self.port, 'join', 'Alice', self.guild / 'root.invite', '--as', 'sea')
        who = 'resident/guilds/sea'
        args = (who, 'claim-ubi', '--amount', '100', '--retry', 'one-decision')
        first = self.cli(*args)
        balance = self.cli(who, 'wallet')['available_g']
        for cache in list(self.home.rglob('cache')):
            shutil.rmtree(cache)
        self.assertEqual(first, self.cli(*args))
        self.assertEqual(balance, self.cli(who, 'wallet')['available_g'])
