"""One local state input, exercised at the same boundary as real decisions."""
from types import SimpleNamespace

from yonder import access, service, store
from yonder.common import digest, hex_id
from yonder.genesis import initialize
from .guild import GuildTest, key_hash


class LocalActivity(GuildTest):
    funded = True

    def setUp(self):
        super().setUp()
        self.alice = self.read(self.a, 'me')['member_id']
        self.bob = self.read(self.b, 'me')['member_id']
        self.hall = hex_id(store.HALL)

    def test_time_property_identity_and_refusal_are_not_publication(self):
        possessions = self.read(self.b, 'objects')['items']
        self.assertTrue(possessions)
        self.limit_activity(self.b)
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.assertEqual(self.read(self.b, 'objects')['items'], possessions)
        self.assert_assets(self.b, 1000, pending=100)
        self.call(self.b, 'claim-ubi', dict(amount_g=100))
        self.assert_assets(self.b, 1100)
        self.assertEqual(self.read(self.b, 'history')['items'][0]['amount_g'], 100)
        self.call(self.b, 'block', dict(member_id=self.alice))
        self.reject('dm_blocked', self.a, 'send', dict(member_id=self.bob, body='no'))
        fresh = key_hash()
        self.call(self.b, 'rotate', dict(credential_id=self.read(self.b, 'me')['credential_id'], new_key_hash=fresh))
        self.assertEqual(self.read(fresh, 'me')['member_id'], self.bob)
        self.reject('restricted', fresh, 'send', dict(public=True, body='new credential'))

    def test_private_correspondence_not_publication_and_no_stale_decisions(self):
        public = dict(public=True, body='大家好')
        first = self.call(self.b, 'send', public, 'before')
        active = self.limit_activity(self.b)
        self.assertEqual(self.call(self.b, 'send', public, 'before'), first)
        self.reject('restricted', self.b, 'send', public)
        self.reject('restricted', self.b, 'send', dict(room_id=hex_id(store.PUBLIC_ROOM), body='alternate'))
        obj = self.read(self.b, 'objects')['items'][0]['object_id']
        private = dict(member_id=self.alice, body='给你', object_ids=[obj])
        sent = self.call(self.b, 'send', private, 'mail')
        self.assertEqual(self.read(self.a, 'message', message_id=sent['message_id'])['body'], '给你')
        self.call(self.a, 'take-object', dict(message_id=sent['message_id'], object_id=obj))
        self.reject('restricted', self.b, 'send', dict(describe='self', original_id=sent['event_id']))
        self.reject('restricted', self.b, 'publish-article', dict(title='稿', original_id=sent['event_id'], share_with_guild=True))
        self.call(self.a, 'block', dict(member_id=self.bob))
        self.reject('dm_blocked', self.b, 'send', dict(room_id=sent['room_id'], body='again'))
        active.clear()
        self.call(self.b, 'send', public)
        self.reject('dm_blocked', self.b, 'send', dict(member_id=self.alice, body='again'), 'blocked')

    def test_live_speech_uses_the_audience_of_the_address(self):
        guild = self.read(self.b, 'me')['guild_id']
        issue = self.call(self.a, 'post-issue', dict(title='板', body='公示'))['issue_id']
        space = self.call(self.b, 'create-space')['space_id']
        draft = self.call(self.b, 'write-draft', dict(space_id=space, body='原文', share_with_future=True))['draft_id']
        self.limit_activity(self.b)

        def say(**address):
            return service.execute(self.path, service.Intent(self.b, 'say', dict(text='现在', **address)), clock=lambda: self.now)

        for place in [dict(guild_id=guild), dict(space_id=self.hall), dict(issue_id=issue), dict(room_id=hex_id(store.PUBLIC_ROOM))]:
            with self.assertRaisesRegex(store.Problem, 'restricted'):
                say(place=place)
        self.assertIn('visit', say(place=dict(space_id=space)))
        self.assertIn('visit', say(place=dict(draft_id=draft)))
        self.assertEqual(say(peer_id=self.alice)['peer'], int(self.alice, 16))
        self.call(self.a, 'block', dict(member_id=self.bob))
        with self.assertRaisesRegex(store.Problem, 'dm_blocked'):
            say(peer_id=self.alice)

    def test_private_stay_and_preservation_do_not_grant_an_audience(self):
        home = self.call(self.b, 'create-space')['space_id']
        here = dict(space_id=home, version=1)
        hall = dict(space_id=self.hall, version=self.read(self.b, 'space', space_id=self.hall)['version'])
        self.limit_activity(self.b)
        self.reject('restricted', self.b, 'send', dict(hall, body='公告'))
        self.call(self.b, 'send', dict(here, body='日记'))
        self.reject('restricted', self.b, 'post-issue', dict(body='告示', title='海报'))
        self.call(self.b, 'post-issue', dict(body='便条', title='家', space_id=home))
        draft = dict(space_id=self.hall, body='底稿', share_with_future=True)
        self.reject('restricted', self.b, 'write-draft', draft)
        self.reject('restricted', self.b, 'write-draft', dict(draft, space_id=home, share_with_guild=True))
        ref = self.call(self.b, 'write-draft', dict(draft, space_access='none'))['draft_id']
        self.assertEqual(self.read(self.b, 'draft', draft_id=ref)['body'], '底稿')
        self.reject('restricted', self.b, 'draft-access', dict(draft_id=ref, space_access='read'))
        poll = self.call(self.a, 'open-space-poll', dict(hall, body='公开', title='投票', duration_seconds=60))
        self.reject('restricted', self.b, 'poll-vote', dict(poll_id=poll['poll_id'], body='答', share_with_space=True))
        self.call(self.b, 'leave-space', here)
        self.call(self.b, 'enter-space', dict(space_id=home))

    def test_payer_does_not_change_creator_or_author(self):
        home = self.call(self.a, 'create-space')['space_id']
        obj = self.call(self.a, 'create-object')['object_id']
        old = self.call(self.a, 'create-object', {}, 'old')['object_id']
        fixed = dict(space_id=home, object_id=old)
        self.call(self.a, 'fix-object', dict(fixed, place=True), 'first')
        self.call(self.a, 'unfix-object', fixed)
        frame = '\0{' + self.read(self.a, 'object', object_id=obj)['mark'] + '}'
        seal = dict(seal_id=self.seed)
        balance = self.read(self.a, 'fund', **seal)
        work = self.call(self.b, 'make-promise', dict(statement='work'))['promise_id']
        self.limit_activity(self.a)
        for action, fields in [('create-object', {}), ('create-object', seal), ('create-fund', dict(seal, amount_g=1)),
                               ('create-fund', dict(object_id=obj, amount_g=1)), ('create-space', {}),
                               ('open-interior', dict(seal, object_id=obj)), ('invite', dict(seal, invite_hash=digest('door'), object_id=obj)),
                               ('fix-object', dict(seal, space_id=home, object_id=obj, place=True)),
                               ('place-object', dict(object_id=obj)), ('place-reference', dict(space_id=self.hall, reference=frame)),
                               ('send', dict(describe=obj, body='海报')), ('make-promise', dict(statement='new')),
                               ('back-promise', dict(seal, work_id=work, statement='offer', amount_g=1, duration_seconds=60,
                                                     recipient_id=self.bob, reviewer_ids=[self.alice]))]:
            with self.subTest(action=action, fields=fields):
                self.reject('restricted', self.a, action, fields, 'new')
        self.assertEqual(self.read(self.a, 'fund', **seal), balance)
        self.assertEqual(self.call(self.a, 'fix-object', fixed)['cost_g'], 0)
        self.call(self.a, 'place-object', dict(space_id=home, object_id=obj))
        self.call(self.a, 'place-reference', dict(space_id=home, reference=frame))
        self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='done'))

    def test_same_key_elsewhere_and_right_to_answer(self):
        work = self.call(self.b, 'make-promise', dict(statement='归还'))['promise_id']
        self.limit_activity(self.b)
        self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='已交付'))
        other = self.path.parent / 'elsewhere'
        initialize(other, clock=lambda: self.now)
        service.invoke(other, self.b, 'join', dict(invite=(other / 'root.invite').read_text().strip()), 'join', clock=lambda: self.now)
        words = dict(public=True, body='远方')
        service.invoke(other, self.b, 'send', words, 'send', clock=lambda: self.now)
        self.reject('restricted', self.b, 'send', words)
        # Illustrative verbs only, not routes or a model for the other branch.
        for verb in ('accuse', 'support', 'clear', 'preserve'):
            access.enforce_activity(SimpleNamespace(action=verb, data={}), limited=True)
