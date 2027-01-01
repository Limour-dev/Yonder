"""Signed loopback restart and access separation in the plain CLI."""
from tests.client import SerialClientCase


class TwoClients(SerialClientCase):
    def join_members(self, *others):
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'claim-ubi', '--amount', '1000')
        ids = {}
        for member in others:
            path = self.root / f'{member}.invite'
            self.cli('A', 'invite', path)
            ids[member] = self.cli(member, 'join', member, path)['member_id']
        return ids

    def test_private_retry_recovers_the_same_receipt_after_restart(self):
        peer = self.join_members('B')['B']
        args = ('dm', peer, '--retry', 'only-once')
        original = self.cli('A', *args, body=b'private')
        self.stop()
        self.start(self.guild)
        self.assertEqual(self.cli('A', *args, body=b'private'), original)
        self.assertEqual(self.cli('B', 'inbox')['total_unread'], 1)
        letter, = self.cli('B', 'messages', '--mailbox')['items']
        self.assertEqual(letter['message_id'], original['message_id'])
        self.assertEqual(letter['body'], 'private')

    def test_replayed_space_acceptance_does_not_restore_access(self):
        ids = self.join_members('B', 'C')
        ref = ids['B']
        self.cli('B', 'enter-space', ref, '--retry', 'inside')
        self.cli('B', 'grant-entry', ref, '--member', ids['C'], '--retry', 'grant')
        accept = ('enter-space', ref, '--retry', 'yes')
        receipt = self.cli('C', *accept)
        message = self.cli('C', 'send', '--space', ref, '--retry', 'note', body=b'notes')['message_id']
        self.cli('B', 'send', '--space', ref, '--retry', 'reply', body=b'thanks')
        grant = self.cli('C', 'space', ref)['grant_id']
        self.cli('C', 'leave-space', ref, '--grant-id', grant, '--retry', 'out')
        self.assertEqual(self.cli('C', *accept), receipt)
        self.assertNotIn(ref, [item['space_id'] for item in self.cli('C', 'spaces')['items']])
        self.cli('C', 'space', ref, error='not_found')
        self.cli('C', 'space-message', ref, message, error='not_found')
        self.assertEqual(self.cli('B', 'space-message', ref, message)['body'], 'notes')

    def test_guest_access_is_separate_from_publication_and_receipts(self):
        self.join_members('B')
        article = self.cli('B', 'publish-article', 'one', '--retry', 'post', body=b'text')['article_id']
        self.assertFalse(self.cli('A', 'article', article)['guest_readable'])
        grant = ('article-access', article, '--share-with-guests', '--retry', 'open')
        self.cli('A', *grant, error='forbidden')
        self.cli('B', *grant)
        self.stop()
        self.start(self.guild)
        self.assertTrue(self.cli('A', 'search')['items'][0]['guest_readable'])
