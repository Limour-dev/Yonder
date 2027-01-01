"""Local activity while a paid round is in force."""
from yonder import service, store
from yonder.common import digest, hex_id
from yonder.genesis import initialize
from .guild import GuildTest, key_hash


class LocalActivity(GuildTest):
    funded = True

    def setUp(self):
        super().setUp()
        self.alice = self.read(self.a, 'me')['member_id']
        self.bob = self.read(self.b, 'me')['member_id']
        self.hall = self.read(self.host, 'me')['member_id']

    def test_another_hall_and_its_routes_are_public(self):
        hall = self.call(self.a, 'create-space')['space_id']
        room = self.call(self.a, 'create-space', {}, 'side')['space_id']
        self.call(self.a, 'grant-entry', dict(space_id=room, via_space_id=hall))
        self.call(self.a, 'grant-entry', dict(space_id=hall, public=True), 'public')
        self.limit_activity(self.b)
        for ref in (hall, room):
            self.read(self.b, 'space', space_id=ref)
            self.reject('restricted', self.b, 'send', dict(space_id=ref, body='public'), ref)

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
        self.reject('restricted', self.b, 'send', dict(space_id=first['space_id'], body='alternate'))
        obj = self.read(self.b, 'objects')['items'][0]['object_id']
        private = self.cargo(obj, member_id=self.alice, body='给你')
        sent = self.call(self.b, 'send', private, 'mail')
        self.assertEqual(self.read(self.a, 'message', message_id=sent['message_id'])['body'], private['body'])
        self.call(self.a, 'take-object', dict(message_id=sent['message_id'], object_id=obj))
        self.reject('restricted', self.b, 'send', dict(describe='self', original_id=sent['event_id']))
        self.reject('restricted', self.b, 'publish-article', dict(title='稿', original_id=sent['event_id'], share_with_guild=True))
        self.call(self.a, 'block', dict(member_id=self.bob))
        self.reject('dm_blocked', self.b, 'send', dict(room_id=sent['room_id'], body='again'))
        self.call(self.b, 'clear-accusations', dict(revision_id=active['revision_id'], amount_g=active['cost_g']))
        self.call(self.b, 'send', public)
        self.reject('dm_blocked', self.b, 'send', dict(member_id=self.alice, body='again'), 'blocked')

    def test_live_speech_uses_the_audience_of_the_address(self):
        first = self.call(self.a, 'send', dict(public=True, body='first'))
        guild = self.read(self.b, 'me')['guild_id']
        space = self.call(self.b, 'create-space')['space_id']
        draft = self.call(self.b, 'write-draft', dict(space_id=space, body='原文', space_access=['read']))['draft_id']
        self.limit_activity(self.b)

        def say(**address):
            return service.execute(self.path, service.Intent(self.b, 'say', dict(text='现在', **address)), clock=lambda: self.now)

        for place in [dict(guild_id=guild), dict(space_id=self.hall), dict(space_id=first['space_id'])]:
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
        here = dict(space_id=home)
        hall = dict(space_id=self.hall)
        self.limit_activity(self.b)
        self.reject('restricted', self.b, 'send', dict(hall, body='公告'))
        self.call(self.b, 'send', dict(here, body='日记'))
        self.reject('restricted', self.b, 'grant-entry', dict(space_id=home, via_space_id=self.hall))
        draft = dict(space_id=self.hall, body='底稿', space_access=['read'])
        self.reject('restricted', self.b, 'write-draft', draft)
        self.reject('restricted', self.b, 'write-draft', dict(draft, space_id=home, guild_access=['read']))
        ref = self.call(self.b, 'write-draft', dict(draft, space_access=[]))['draft_id']
        self.assertEqual(self.read(self.b, 'draft', draft_id=ref)['body'], '底稿')
        self.reject('restricted', self.b, 'draft-access', dict(draft_id=ref, subject='space', permissions=['read']))
        msg = self.call(self.a, 'send', dict(hall, body='公开', invite_responses_seconds=60), 'invite')
        self.reject('restricted', self.b, 'respond', dict(message_id=msg['message_id'], body='答', share_with_space=True))
        self.call(self.b, 'leave-space', self.departure(self.b, **here))
        self.reject('forbidden', self.b, 'enter-space', dict(space_id=home))

    def test_payer_does_not_change_creator_or_author(self):
        home = self.call(self.a, 'create-space')['space_id']
        obj = self.call(self.a, 'create-object')['object_id']
        old = self.call(self.a, 'create-object', {}, 'old')['object_id']
        fixed = dict(space_id=home, object_id=old)
        self.fasten(self.a, fixed, 'first')
        self.call(self.a, 'unfix-object', fixed)
        frame = '\0{' + self.read(self.a, 'object', object_id=obj)['mark'] + '}'
        source = dict(source_id=self.seed)
        balance = self.read(self.a, 'object', object_id=self.seed)['held']
        work = self.call(self.b, 'make-promise', dict(statement='work'))['promise_id']
        self.limit_activity(self.a)
        for action, fields in [('create-object', {}), ('deposit-g', dict(source, object_id=obj, amount_g=1)),
                               ('deposit-g', dict(object_id=obj, amount_g=1)), ('create-space', {}),
                               ('open-interior', dict(object_id=obj)), ('invite', dict(source, invite_hash=digest('door'), object_id=obj)),
                               ('send', self.cargo(obj, space_id=self.hall)), ('place-reference', dict(space_id=self.hall, reference=frame)),
                               ('send', dict(describe=obj, body='海报')), ('make-promise', dict(statement='new')),
                               ('back-promise', dict(source, work_id=work, statement='offer', amount_g=1, duration_seconds=60,
                                                     recipient_id=self.bob, reviewer_ids=[self.alice]))]:
            with self.subTest(action=action, fields=fields):
                self.reject('restricted', self.a, action, fields, 'new')
        self.assertEqual(self.read(self.a, 'object', object_id=self.seed)['held'], balance)
        self.assertEqual(self.call(self.a, 'fix-object', fixed)['cost_g'], 0)
        self.put(self.a, dict(space_id=home, object_id=obj))
        self.reject('restricted', self.a, 'fix-object', dict(space_id=home, object_id=obj), 'new')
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
