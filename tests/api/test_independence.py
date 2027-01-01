"""Residents keep their words, not anyone else's keys."""
from base64 import b64decode
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier

from yonder.common import epoch_ms
from yonder.store import Problem
from yonder.transitions import expire_due
from .guild import GuildTest, key_hash
from .test_mentions import address


class Independence(GuildTest):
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
        self.call(self.a, 'draft-access', dict(target, subject=self.bob, permissions=[]), 'stop')
        self.reject('invalid_reference', self.b, 'send', dict(public=True, body=frame))
        self.assertEqual(self.read(self.b, 'messages', member_id=self.alice)['items'][0]['body'], frame)
        self.call(self.a, 'write-draft', dict(body='next', parent_draft_id=draft['draft_id']), 'next')
        self.assertEqual(len(self.read(self.a, 'drafts', author_id=self.alice)['items']), 2)
        self.assertEqual(self.read(self.a, 'originals', keyword='private')['items'][0]['event_id'], draft['draft_id'])
        self.assert_ledger(10000)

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

    def test_inspect_cancel_and_compete_with_dispatch(self):
        plan = dict(member_id=self.bob, after_seconds=10, body='not yet')
        receipt = self.call(self.a, 'send', plan)
        ref = dict(arrangement_id=receipt['event_id'])
        self.assertEqual(self.read(self.b, 'outbox', **ref)['items'], [])
        self.reject('not_found', self.b, 'cancel-send', ref)
        self.assertEqual(b64decode(self.read(self.a, 'outbox', **ref)['items'][0]['block']), b'not yet')
        self.call(self.a, 'cancel-send', ref)
        self.assertEqual(self.call(self.a, 'send', plan)['undelivered'], 'cancelled')
        second = self.call(self.a, 'send', plan, 'race')
        self.now = epoch_ms(self.now) + 11000
        gate = Barrier(2, timeout=10)

        def deliver():
            gate.wait()
            expire_due(self.path, clock=lambda: self.now)

        with ThreadPoolExecutor() as workers:
            future = workers.submit(deliver)
            gate.wait()
            try:
                self.call(self.a, 'cancel-send', dict(arrangement_id=second['event_id']), 'race-cancel')
                cancelled = True
            except Problem as exc:
                self.assertEqual(exc.code, 'not_found')
                cancelled = False
            future.result()
        expire_due(self.path, clock=lambda: self.now)
        self.assertEqual(len(self.read(self.b, 'messages', mailbox=True)['items']), int(not cancelled))
        self.assertEqual('message_id' in self.call(self.a, 'send', plan, 'race'), not cancelled)
        self.assertEqual(self.read(self.a, 'outbox')['items'], [])
        self.assert_ledger(10000)

    def test_dispatch_checks_grants_and_does_not_reserve_custody(self):
        draft = self.call(self.b, 'write-draft', dict(body='not for everyone'))
        grant = dict(draft_id=draft['draft_id'], subject=self.alice, permissions=['read'])
        self.call(self.b, 'draft-access', grant)
        plan = dict(member_id=self.bob, body=address('F', draft, 'draft_id'), after_seconds=10)
        parcel = dict(member_id=self.bob, body='enclosed', object_ids=[self.seed], after_seconds=10)
        self.call(self.a, 'send', plan)
        self.call(self.a, 'send', parcel, 'parcel')
        self.assert_ledger(10000)
        self.call(self.b, 'draft-access', dict(grant, permissions=[]), 'revoke')
        self.call(self.a, 'give-object', dict(member_id=self.bob, object_id=self.seed))
        self.now = epoch_ms(self.now) + 11000
        expire_due(self.path, clock=lambda: self.now)
        self.assertEqual(self.call(self.a, 'send', plan)['undelivered'], 'invalid_reference')
        self.assertEqual(self.call(self.a, 'send', parcel, 'parcel')['undelivered'], 'forbidden')
        self.assertFalse(self.read(self.b, 'messages', mailbox=True)['items'])
        self.assert_ledger(10000)

    def test_combined_trigger_and_atomic_parcel(self):
        draft = self.call(self.a, 'write-draft', dict(body='package'))
        plan = dict(member_id=self.bob, after_seconds=5, on_sender_id=self.bob, match='all',
                    object_ids=[self.seed], original_id=draft['draft_id'])
        self.call(self.a, 'send', plan)
        self.call(self.b, 'send', dict(member_id=self.alice, body='please'))
        expire_due(self.path, clock=lambda: self.now)
        self.assertTrue(self.call(self.a, 'send', plan)['queued'])
        self.now = epoch_ms(self.now) + 6000
        expire_due(self.path, clock=lambda: self.now)
        mid = self.call(self.a, 'send', plan)['message_id']
        self.assertEqual(self.read(self.b, 'message', message_id=mid)['body'], 'package')
        self.call(self.b, 'take-object', dict(message_id=mid, object_id=self.seed))
        self.assert_ledger(10000)
