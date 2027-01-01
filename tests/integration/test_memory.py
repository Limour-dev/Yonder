"""Encrypted references remain local even across mixed mailbox pages."""
from unittest.mock import patch

from skills.yonder.scripts.client import memory_client as mail
from tests.api.guild import GuildTest


class PrivateIndex(GuildTest):
    def test_reference_index_and_forgetting(self):
        me = self.read(self.b, 'me')
        home = self.path.parent
        mail.generate(home / 'memory.key')
        cipher, index = mail.keys(home, me)
        address = '\0{U:%s:%s:%s}' % (me['node_id'], me['guild_id'], me['member_id'])
        marker = 'not for the node'

        def save(body):
            note = mail.seal(mail.header('story') + body.encode(), cipher, me, index, 'story')
            return self.call(self.b, 'save-memory', note, note['memory_id'])['event_id']

        def send(member, action, data, key):
            self.assertEqual(action, 'messages')
            self.assertFalse(set(data) - {'before', 'mailbox', 'page_size'})
            return 200, self.call(member, action, data, key)

        def find(term, **options):
            status, result = mail.mail(home, b'local', self.b, send, dict(mailbox=True, keyword=term, **options))
            self.assertEqual(status, 200)
            return result

        ids = [save(marker + address) for _ in range(24)]
        save('unrelated')
        page = find(address)
        self.assertEqual(len(page['items']), 20)
        self.assertIsInstance(page['next_before'], str)
        with patch.object(mail, 'decrypt', wraps=mail.decrypt) as read:
            self.assertEqual(find(address), page)
            self.assertEqual(read.call_count, 20)  # Indexed non-match not opened again.
        second = find(address, before=page['next_before'])
        self.assertIsNone(second['next_before'])
        self.assertEqual([i['message_id'] for i in page['items'] + second['items']], ids[::-1])
        raw = (home / 'cache/memory.sqlite3').read_bytes()
        for text in (marker, address, ids[0]):
            self.assertNotIn(text.encode(), raw)
        mid = self.read(self.b, 'message', message_id=ids[-1])['memory_id']
        self.call(self.b, 'forget-memory', dict(memory_id=mid), 'forget:' + mid)
        self.assertEqual(find(address)['items'][0]['message_id'], ids[-2])
        self.assertEqual(find(marker)['items'][0]['message_id'], ids[-2])
