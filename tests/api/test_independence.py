"""Residents keep their words, not anyone else's keys."""

from yonder.common import epoch_ms
from yonder.transitions import expire_due
from .guild import GuildTest, key_hash
from .test_mentions import address


class Independence(GuildTest):
    personal = 10
    history_days = 1000
    def setUp(self):
        super().setUp()
        self.bob = self.read(self.b, 'me')['member_id']

    def test_private_writing_and_a_portable_address(self):
        draft = self.call(self.a, 'write-draft', dict(body='one\n\nprivate'))
        target = dict(draft_id=draft['draft_id'])
        self.assertIsNone(draft['space_id'])
        self.reject('not_found', self.b, 'draft', target)
        self.call(self.a, 'draft-access', dict(target, subject=self.bob, permissions=['read']))
        frame = address('F', draft, 'draft_id', ':2')
        self.call(self.a, 'send', dict(member_id=self.bob, body=frame))
        self.assertEqual(self.read(self.b, 'draft', **target, paragraph=2)['body'], 'private')
        self.call(self.b, 'write-draft', dict(body='See ' + frame))
        self.reject('forbidden', self.b, 'write-draft', dict(body='no', parent_draft_id=draft['draft_id']), 'next')
        self.reject('not_found', self.b, 'write-draft', dict(original_id=draft['draft_id']), 'copy')

    def test_large_audience_silence_and_a_personal_exit(self):
        others = [self.call(key_hash(), 'join', self.invitation())['member_id'] for _ in range(64)]
        room = self.circle(self.a, 'letters', self.bob, *others)['room_id']
        self.call(self.a, 'set-inlet', dict(title='desk', history_policy='granted', member_ids=[self.bob, *others],
                                           sender_policy='resident', notification_policy='readers'))
        group = dict(room_id=room)
        self.call(self.b, 'participation', dict(group, choice='mute'))
        first = self.call(self.a, 'send', dict(group, body='early', invite_responses_seconds=30))
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 0)
        self.assertEqual(self.read(self.b, 'messages', **group)['items'][0]['body'], 'early')
        self.assertEqual(len(self.read(self.b, 'unread', **group)['items']), 1)
        self.call(self.a, 'send', dict(member_id=self.bob, body='direct'), 'dm')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 1)
        self.call(self.b, 'participation', dict(group, choice='notify'), 'resume')
        self.assertEqual(self.read(self.b, 'inbox')['total_unread'], 2)
        self.call(self.b, 'participation', dict(group, choice='leave'), 'leave')
        last = self.call(self.a, 'send', dict(group, body='late', invite_responses_seconds=30), 'last')
        self.assertIn(self.bob, self.read(self.a, 'receipt', event_id=first['event_id'])['audience_ids'])
        self.assertNotIn(self.bob, self.read(self.a, 'receipt', event_id=last['event_id'])['audience_ids'])
        self.assertEqual([m['body'] for m in self.read(self.b, 'messages', **group)['items']], ['early'])
        self.reject('not_found', self.b, 'message', dict(message_id=last['message_id']))
        self.reject('not_found', self.b, 'send', dict(group, body='late'))
        self.assert_ledger(10000)

    def test_composable_reply_filters(self):
        for scope in (dict(public=True), dict(space_id=self.call(self.a, 'create-space')['space_id'])):
            key = next(iter(scope))
            msg = self.call(self.a, 'send', dict(scope, body='first'), key)
            self.call(self.a, 'send', dict(scope, body='needle'), 'decoy:' + key)
            ref = address('M', msg, 'message_id', ':1')
            sent = self.call(self.a, 'send', dict(scope, body=ref + 'needle'), 'hit:' + key)
            query = dict(replies_to=msg['message_id'], keyword='needle', sender_id=self.alice, since_ms=epoch_ms(self.now))
            self.assertEqual([m['message_id'] for m in self.read(self.a, 'messages', **query)['items']], [sent['message_id']])
            if 'space_id' in scope:
                self.assertEqual(len(self.read(self.a, 'space-messages', **scope, **query)['items']), 1)


    def test_combined_trigger_and_atomic_parcel(self):
        plan = self.cargo(self.seed, member_id=self.bob, after_seconds=5, on_sender_id=self.bob, match='all',
                          body='package', source_id=self.seed)
        self.call(self.a, 'send', plan)
        self.call(self.b, 'send', dict(member_id=self.alice, body='please'))
        expire_due(self.path, clock=lambda: self.now)
        self.assertTrue(self.call(self.a, 'send', plan)['queued'])
        self.now = epoch_ms(self.now) + 6000
        expire_due(self.path, clock=lambda: self.now)
        mid = self.call(self.a, 'send', plan)['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], plan['body'])
        self.call(self.b, 'take-object', dict(message_id=mid, object_id=self.seed))
        self.assert_ledger(10000)
