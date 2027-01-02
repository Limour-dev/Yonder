"""A star outside, an inhabited ship and a key that can change hands."""
import sqlite3

from .guild import GuildTest
from yonder import audit, physics, store
from yonder.genesis import initialize
from yonder.common import digest
from yonder.secret_files import invite_code


class Interiors(GuildTest):
    genesis = 'genesis'
    personal = 100
    history_days = 90
    def setUp(self):
        super().setUp()
        self.bob = self.read(self.b, 'me')['member_id']

    def mint(self, key):
        return self.call(self.a, 'create-object', {}, key)['object_id']

    def open(self, obj):
        return self.call(self.a, 'open-interior', dict(object_id=obj, title='湖上'), obj)

    def join(self, **destination):
        code = invite_code()
        self.call(self.a, 'invite', dict(invite_hash=digest(code), **destination))
        return self.call(self.c, 'join', dict(invite=code))

    def test_resident_interiors_follow_entry_and_current_nickname(self):
        own = self.read(self.a, 'me')['member_id']
        target = dict(space_id=own, member_id=self.bob)

        def places():
            return {p['space_id']: p for p in self.read(self.b, 'spaces')['items']}

        self.assertNotIn(own, places())
        self.call(self.a, 'grant-entry', target)
        self.call(self.a, 'set-name', dict(name='青豆'))
        resident = dict(member_id=own, name='青豆', is_self=False)
        self.assertEqual(places()[own]['resident'], resident)
        self.assertEqual(self.read(self.b, 'space', space_id=own)['resident'], resident)
        route = next(p for p in self.read(self.b, 'passages')['items'] if p['space_id'] == own)
        self.assertEqual(route['resident'], resident)
        self.call(self.a, 'transfer-grant', target)
        self.call(self.b, 'leave-space', self.departure(self.b, own))
        self.assertNotIn(own, places())
        authority = next(p for p in self.read(self.b, 'authorities')['items'] if p['space_id'] == own)
        self.assertEqual(authority['resident'], resident)

    def test_a_home_moves_without_transferring_its_people_or_their_rights(self):
        shell = self.mint('shell')
        room = self.open(shell)
        ref = dict(space_id=room['space_id'])
        self.assertEqual(shell, ref['space_id'])
        self.reject('already_interior', self.a, 'open-interior', dict(object_id=shell), 'second')
        self.call(self.a, 'enter-space', ref)
        cargo = self.mint('cargo')
        self.put(self.a, dict(ref, object_id=cargo))
        self.join(**ref)
        self.call(self.a, 'deposit-g', dict(object_id=shell, amount_g=20))
        work = self.call(self.b, 'make-promise', dict(statement='draw'))['promise_id']
        terms = dict(eternity_g=2, work_id=work, statement='pay', recipient_id=self.bob, reviewer_ids=[self.bob],
                     duration_seconds=60, amount_g=10, source_id=shell)
        locked = self.call(self.a, 'back-promise', terms)['promise_id']
        self.call(self.a, 'send', dict(object_id=shell, member_id=self.bob))
        self.reject('forbidden', self.a, 'back-promise', terms, 'late')
        self.assertNotIn('held', self.read(self.a, 'object', object_id=shell))
        self.assertTrue(self.read(self.a, 'space', **ref)['can_grant'])
        self.reject('not_found', self.b, 'space', ref, '')
        self.reject('forbidden', self.b, 'enter-space', ref)
        self.assertFalse(self.read(self.c, 'space', **ref)['can_grant'])
        self.assertEqual(self.read(self.c, 'objects', **ref)['items'][0]['object_id'], cargo)
        self.assertEqual(self.read(self.b, 'object', object_id=shell)['held']['escrow_g'], 10)
        delivery = self.call(self.b, 'fulfil-promise', dict(promise_id=work, body='map'))
        self.call(self.b, 'confirm-delivery', dict(delivery_id=delivery['event_id'], promise_ids=[locked]))
        self.assertEqual(self.read(self.b, 'object', object_id=shell)['held']['available_g'], 8)
        self.assert_ledger(900)

    def test_display_right_and_visibility_are_independent(self):
        hall = self.read(self.host, 'me')['member_id']
        space = self.call(self.a, 'create-space', {})['space_id']
        mark = self.read(self.a, 'space', space_id=space)['mark']
        frame = '\0{S:' + mark.split(':', 1)[1].rsplit(':', 1)[0] + ':' + space + '}'
        self.call(self.a, 'place-reference', dict(space_id=hall, reference=frame))
        self.assertTrue(any(x['reference'] == frame for x in self.read(self.b, 'displays', space_id=hall)['items']))
        self.reject('not_found', self.b, 'space', dict(space_id=space), '')
        target = dict(space_id=space, member_id=self.bob)
        self.call(self.a, 'grant-entry', target)
        self.assertTrue(any(x['reference'] == frame for x in self.read(self.b, 'displays', space_id=hall)['items']))
        self.assert_ledger(900)


    def test_directions_and_a_letter_outside_the_door(self):
        from .test_mentions import address
        from .test_questions import search
        from .test_counts import query, rows
        library = self.call(self.a, 'create-space', dict(title='library'), 'library')
        garden = self.call(self.a, 'create-space', dict(title='garden'), 'garden')
        here = dict(space_id=library['space_id'])
        there = dict(space_id=garden['space_id'])
        door = address('S', garden, 'space_id')
        place = address('S', library, 'space_id')
        self.call(self.a, 'grant-entry', dict(here, public=True))
        for action in ('spaces', 'passages'):
            self.assertNotIn(here['space_id'], str(self.read(self.b, action)))
            self.assertIn(here['space_id'], str(self.read(self.b, action, explore=True)))
        self.call(self.a, 'send', dict(here, body=door), 'in-library')
        reader = self.join()['member_id']
        note = self.call(self.b, 'send', dict(member_id=reader, body=place))
        self.assertEqual(self.read(self.c, 'message', message_id=note['message_id'])['body'], place)
        ship = self.call(self.a, 'create-space', {}, 'ship')['space_id']
        self.put(self.a, dict(space_id=ship, object_id=here['space_id']))
        self.reject('not_found', self.c, 'space', dict(space_id=ship), '')
        self.call(self.c, 'enter-space', here)
        self.assertEqual(self.read(self.c, 'messages', **here)['items'][0]['body'], door)
        self.reject('forbidden', self.c, 'enter-space', there, 'locked')
        self.call(self.c, 'send', dict(public=True, body=door + door), 'sign')
        self.call(self.c, 'place-reference', dict(here, reference=door))
        self.assertEqual(door, str(self.read(self.c, 'displays', **here)['items'][0]['reference']))
        self.call(self.c, 'take-reference', dict(here, reference=door))
        self.assertEqual(self.read(self.c, 'messages', **here)['items'][0]['body'], door)
        self.call(self.a, 'send', dict(there, body='private'), 'secret')
        self.call(self.a, 'grant-entry', dict(there, member_id=self.bob), 'visitor')
        envelope = dict(there, to_right='grant', body='May I? ' + door)
        sent = self.call(self.c, 'send', envelope, 'ask')
        self.assertEqual(sent, self.call(self.c, 'send', envelope, 'ask'))
        key = dict(message_id=sent['message_id'])
        self.assertNotIn('room_id', sent)
        self.assertNotIn(self.alice, str(sent))
        self.assertEqual(self.read(self.c, 'message', **key)['body'], envelope['body'])
        self.assertEqual([m['body'] for m in self.read(self.b, 'messages', **there)['items']], ['private'])
        self.reject('not_found', self.b, 'message', key, '')
        self.reject('not_found', self.c, 'messages', there, '')
        self.reject('not_found', self.c, 'space', there, '')
        self.reject('not_found', self.c, 'message', dict(there, **key), '')
        self.assertFalse(self.read(self.c, 'messages', to_right='grant')['items'])
        def mail(actor):
            return self.read(actor, 'messages', to_right='grant', keyword=door)['items']
        def facts(actor):
            return rows(self.read(actor, 'answers', **query(search('ask', sql='SELECT 信件 FROM 权利来信'))))
        self.assertEqual(mail(self.a)[0]['sender'], reader)
        self.assertTrue(facts(self.a))
        self.assertFalse(facts(self.b))
        self.assertFalse(mail(self.b))
        self.call(self.a, 'transfer-grant', dict(there, member_id=self.bob))
        self.call(self.b, 'leave-space', self.departure(self.b, garden['space_id']))
        self.assertFalse(mail(self.a))
        self.reject('not_found', self.a, 'message', key, '')
        self.reject('forbidden', self.a, 'grant-entry', dict(there, member_id=reader), 'former')
        self.reject('not_found', self.b, 'space', there, '')
        self.assertEqual(mail(self.b)[0]['body'], envelope['body'])
        self.call(self.b, 'grant-entry', dict(there, member_id=reader))
        self.now = '2030-02-02T03:04:05.000+00:00'
        for actor, msg in ((self.c, note), (self.b, sent)):
            self.assertTrue(self.read(actor, 'message', message_id=msg['message_id'])['body']['faded'])
        self.assertFalse(mail(self.b))
        self.call(self.c, 'enter-space', there, 'winter')
        self.assert_ledger(900)

    def test_knocking_never_enumerates_or_broadcasts(self):
        from yonder.parameters import RIGHT_LETTERS_PER_HOUR
        from .test_mentions import address
        myself = self.read(self.a, 'me')
        door = address('S', myself, 'member_id')
        self.call(self.b, 'send', dict(public=True, body=door))
        self.reject('forbidden', self.a, 'send', dict(member_id=self.bob, body=address('O', myself, 'member_id')))
        self.call(self.a, 'block', dict(member_id=self.bob))
        letter = dict(space_id=self.alice, to_right='grant', body='敲门')
        for i in range(RIGHT_LETTERS_PER_HOUR):
            sent = self.call(self.b, 'send', letter, f'knock:{i}')
            self.assertNotIn('member_ids', sent)
        self.reject('rate_limited', self.b, 'send', dict(letter, space_id=self.bob), 'more')
        self.assertFalse(self.read(self.a, 'messages', to_right='grant')['items'])
        self.assertFalse(self.read(self.a, 'messages', space_id=self.alice)['items'])
        self.assertFalse(self.read(self.a, 'messages', keyword='敲门')['items'])

    def test_an_entrance_is_not_an_enclosure_even_alongside_the_object(self):
        from .test_mentions import address
        shop = self.call(self.a, 'create-space', {})
        door = address('S', shop, 'space_id')
        obj = address('O', shop, 'object_id')
        public = self.call(self.a, 'send', dict(public=True, body='Visit ' + door), 'sign')
        reused = self.call(self.a, 'send', dict(member_id=self.bob, original_id=public['message_id']), 'reuse')
        self.assertEqual(self.read(self.b, 'message', message_id=reused['message_id'])['body'], 'Visit ' + door)
        gift = dict(member_id=self.bob, body=door + obj + door)
        self.reject('eternity_required', self.a, 'send', gift, 'fee')
        parcel = self.call(self.a, 'send', dict(gift, eternity_g=1), 'gift')
        self.assertEqual(parcel['object_ids'], [shop['object_id']])
        key = dict(message_id=parcel['message_id'])
        self.call(self.b, 'take-object', dict(key, object_id=shop['object_id']))
        self.assertEqual(self.read(self.b, 'message', **key)['body'], door + obj.replace('{O:', '{z:') + door)
        self.assert_ledger(900)

    def test_founding_charges_the_ordinary_host(self):
        self.path = self.path.with_name('unfunded')
        initialize(self.path, clock=lambda: self.now)
        with store.connect(self.path, readonly=True) as db:
            costs = db.execute('''SELECT reference FROM transfers,world WHERE kind=20 AND source=host_u
                                  AND actor_u=host_u AND amount_g=1''').fetchall()
            self.assertEqual(len(costs), 1)
            self.assertEqual({r[0] for r in costs}, {r[0] for r in db.execute('SELECT id FROM custody')})
        self.personal = 0
        self.assert_ledger(100)
        self.call(self.a, 'join', dict(invite=(self.path / 'root.invite').read_text().strip()))
        floor = self.read(self.a, 'objects', hall=True)['items']
        gifts = self.read(self.a, 'objects')['items']
        self.assertEqual([item['available_g'] for item in gifts], [0])
        self.assertEqual(floor, [])
        self.assert_assets(self.a, 0)
        self.assert_ledger(100)

    def test_founding_interior_is_an_ordinary_movable_place(self):
        hall = self.read(self.host, 'me')['member_id']
        board_id = self.call(self.a, 'create-space', dict(title='告示栏'))['space_id']
        self.call(self.a, 'grant-entry', dict(space_id=board_id, via_space_id=hall))
        self.call(self.a, 'send', self.cargo(board_id, space_id=hall), 'place')
        self.call(self.a, 'fix-object', dict(space_id=hall, object_id=board_id))
        floor = {o['object_id']: o for o in self.read(self.b, 'objects', hall=True)['items']}
        for actor in (self.a, self.b):
            passage, = [p for p in self.read(actor, 'passages')['items'] if p.get('via_space_id') == hall]
            self.assertEqual(passage['via_space_id'], hall)
            room = dict(space_id=passage['space_id'])
            visit = self.call(actor, 'enter-space', room)
            self.assertFalse(visit['acquired'])
            if actor == self.b:
                self.assertEqual(visit['via_space_id'], hall)
        interior = self.read(self.b, 'space', **room)
        shell = dict(object_id=interior['object_id'])
        board = floor[shell['object_id']]
        self.assertTrue(board['fixed'])
        self.assertEqual(board['space_id'], room['space_id'])
        self.assertNotIn(board['key_id'], floor)
        self.call(self.a, 'send', dict(room, body='寻人'))
        message, = self.read(self.b, 'messages', **room)['items']
        self.assertEqual(message['body'], '寻人')
        frame = '\0{' + board['mark'] + '}'
        self.call(self.b, 'place-reference', dict(room, reference=frame))
        self.assertEqual(self.read(self.a, 'displays', **room)['items'][0]['reference'], frame)

        self.reject('forbidden', self.b, 'take-object', shell)
        self.call(self.a, 'send', dict(member_id=self.bob, object_id=board['key_id']), 'unlock')
        self.assertFalse(self.read(self.b, 'space', **room)['can_grant'])
        self.reject('forbidden', self.a, 'unfix-object', shell)
        self.call(self.b, 'unfix-object', dict(shell, take=True))
        self.assertFalse(self.read(self.b, 'space', **room)['can_grant'])
        self.call(self.a, 'transfer-grant', dict(room, member_id=self.bob), 'authorize')
        self.assertTrue(self.read(self.b, 'space', **room)['can_grant'])
        self.call(self.b, 'transfer-grant', dict(room, shared=True))
        self.assertTrue(self.read(self.a, 'space', **room)['can_grant'])
        other = self.call(self.b, 'create-space')['space_id']
        fixed = self.fasten(self.b, dict(shell, space_id=other))
        self.assertEqual((fixed['key_id'], fixed['cost_g']), (board['key_id'], 0))
        self.assert_ledger(900)
        self.assertNotIn(board['object_id'], [o['object_id'] for o in self.read(self.b, 'objects', hall=True)['items']])
        moved, = self.read(self.b, 'objects', space_id=other)['items']
        self.assertEqual(moved['mark'], board['mark'])
        self.assertEqual(self.read(self.a, 'space', **room)['object_id'], moved['object_id'])

    def test_a_passage_through_a_stay_does_not_become_personal(self):
        source = self.call(self.a, 'create-space')['space_id']
        target = dict(space_id=self.call(self.b, 'create-space')['space_id'])
        grant = dict(target, via_space_id=source)
        self.reject('forbidden', self.a, 'grant-entry', grant)
        self.reject('forbidden', self.b, 'grant-entry', grant)
        self.call(self.a, 'grant-entry', dict(space_id=source, member_id=self.bob))
        self.call(self.b, 'enter-space', dict(space_id=source))
        receipt = self.call(self.b, 'grant-entry', grant)
        self.assertEqual(self.read(self.b, 'receipt', event_id=receipt['event_id'])['via_space_id'], source)
        self.call(self.a, 'enter-space', target)
        self.call(self.a, 'leave-space', self.departure(self.a, source))
        self.reject('not_found', self.a, 'space', target, '')
        self.reject('forbidden', self.a, 'enter-space', target, 'return')
        self.assertNotIn(target['space_id'], [p['space_id'] for p in self.read(self.a, 'passages')['items']])
        self.assert_ledger(900)

    def test_passages_are_alternatives_not_blanket_consent(self):
        target = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        card = dict(object_id=self.mint('ticket'))
        self.call(self.a, 'grant-entry', target | card | dict(acquire=True))
        self.call(self.a, 'send', card | dict(member_id=self.bob))
        self.reject('forbidden', self.b, 'enter-space', target)
        source = self.call(self.a, 'create-space', {}, 'source')['space_id']
        self.call(self.a, 'grant-entry', dict(space_id=source, member_id=self.bob), 'door')
        self.call(self.b, 'enter-space', dict(space_id=source), 'arrive')
        self.call(self.a, 'grant-entry', target | dict(via_space_id=source), 'via')
        visit = self.call(self.b, 'enter-space', target, 'visit')
        self.assertEqual(visit['via_space_id'], source)
        self.assertFalse(visit['acquired'])
        self.assertNotIn('grant_id', self.read(self.b, 'space', **target))
        self.call(self.b, 'enter-space', target | card | dict(acquire_only=True), 'redeem')
        self.assertFalse(self.read(self.b, 'passages', **card)['items'])
        self.assertNotIn('via_space_id', self.call(self.b, 'enter-space', target, 'personal'))
        self.assert_ledger(900)

    def test_a_space_needs_grant_authority_but_not_an_exterior(self):
        space = self.call(self.a, 'create-space')
        self.assertEqual(space['authority_id'], self.read(self.a, 'me')['member_id'])
        with store.connect(self.path) as db:
            self.assertNotIn('authority_id', {r[1] for r in db.execute('PRAGMA table_info(spaces)')})

    def test_an_empty_library_keeps_its_books_not_an_audience(self):
        possessions = self.read(self.a, 'objects')
        created = self.call(self.a, 'create-space', dict(title='山中图书馆'))
        ref = dict(space_id=created['space_id'])
        self.assertEqual(len(self.read(self.a, 'objects')['items']), len(possessions['items']) + 1)
        self.assertEqual(self.read(self.a, 'space', **ref)['object_id'], created['object_id'])
        self.assertEqual(created['object_id'], created['space_id'])
        self.call(self.a, 'grant-entry', dict(ref, member_id=self.bob))
        self.assertEqual(self.read(self.b, 'passages')['items'][0]['space_id'], ref['space_id'])
        self.read(self.b, 'space', **ref)
        book = self.mint('book')
        inside = self.open(book)['space_id']
        self.fasten(self.a, dict(ref, object_id=book))
        self.call(self.b, 'enter-space', ref)
        self.assertFalse(self.read(self.b, 'space', **ref)['can_grant'])
        self.reject('forbidden', self.b, 'grant-entry', dict(ref, member_id=self.bob))
        old = self.call(self.b, 'send', dict(ref, body='那年山中下了雪。'))
        self.call(self.a, 'leave-space', self.departure(self.a, **ref))
        self.assertEqual(self.read(self.b, 'message', message_id=old['message_id'])['body'], '那年山中下了雪。')
        self.call(self.b, 'leave-space', self.departure(self.b, **ref))
        self.now = '2060-01-01T00:00:00.000+00:00'
        self.regrant(self.a, self.b, **ref)
        self.assertEqual(self.read(self.b, 'space', **ref)['member_ids'], [self.bob])
        self.assertEqual(self.read(self.b, 'message', message_id=old['message_id'])['body'], {'faded': True})
        item, = self.read(self.b, 'objects', **ref)['items']
        self.assertEqual((item['object_id'], item['fixed']), (book, True))
        self.assertEqual(item['space_id'], inside)
        self.reject('forbidden', self.b, 'enter-space', dict(space_id=inside), 'book')
        self.call(self.a, 'enter-space', dict(space_id=inside))
        self.assert_ledger(900)

    def test_grant_can_be_lost_found_and_left_in_an_empty_place(self):
        ref = dict(space_id=self.call(self.a, 'create-space')['space_id'])
        note = self.call(self.a, 'send', dict(ref, body='请不要转告别人。'))
        reader = self.join(outside=True)['member_id']
        stamp = dict(object_id=self.mint('stamp'))
        self.call(self.a, 'transfer-grant', ref | stamp)
        self.put(self.a, stamp)
        guest = dict(ref, member_id=reader)
        self.reject('forbidden', self.a, 'grant-entry', guest)
        self.call(self.b, 'take-object', stamp)
        self.call(self.b, 'grant-entry', guest)
        self.reject('forbidden', self.b, 'enter-space', ref)
        self.reject('not_found', self.b, 'message', dict(message_id=note['message_id']), '')
        self.call(self.b, 'transfer-grant', dict(ref, shared=True))
        self.reject('forbidden', self.b, 'grant-entry', dict(ref, member_id=self.bob), 'after')
        self.call(self.a, 'leave-space', self.departure(self.a, **ref))
        self.reject('forbidden', self.a, 'grant-entry', dict(ref, member_id=self.bob))
        self.call(self.c, 'enter-space', ref)
        self.call(self.c, 'grant-entry', dict(ref, member_id=self.bob))
        self.call(self.b, 'enter-space', ref)
        self.assertEqual(self.read(self.b, 'messages', **ref)['items'][0]['message_id'], note['message_id'])
        self.assert_ledger(900)

    def test_search_current_descriptions_and_follow_birth_separately(self):
        first, other, last = [self.mint(key) for key in ('first', 'other', 'last')]
        for obj in (first, other, last):
            self.call(self.a, 'send', dict(describe=obj, body='搬家的时候用。'), obj)
        self.call(self.a, 'send', dict(describe=other, body='不用了。'), 'edit')
        query = dict(keyword='搬家', page_size=1)
        found = self.read(self.a, 'objects', **query)
        self.assertEqual(found['items'][0]['object_id'], last)
        more = self.read(self.a, 'objects', before=found['next_before'], **query)
        self.assertEqual(more['items'][0]['object_id'], first)
        self.assertIsNone(more['next_before'])
        self.put(self.a, dict(object_id=last))
        self.assertEqual(self.read(self.b, 'objects', hall=True, **query)['items'][0]['object_id'], last)
        trail = dict(object_id=last, oldest=True, page_size=1)
        birth = self.read(self.a, 'movements', **trail)
        self.assertEqual(birth['items'][0]['action'], 'create-object')
        move = self.read(self.a, 'movements', before=birth['next_before'], **trail)
        self.assertEqual(move['items'][0]['action'], 'send')
        self.assertTrue(self.read(self.b, 'movements', **trail)['items'])

    def test_displays_copy_references_not_things_or_reading_rights(self):
        hall = self.read(self.host, 'me')['member_id']
        ref = dict(space_id=self.open(self.mint('gallery'))['space_id'])
        self.call(self.a, 'enter-space', ref)
        star = self.mint('star')
        mark = self.read(self.a, 'object', object_id=star)['mark']
        frame = '\0{' + mark + '}'
        first = dict(space_id=hall, reference=frame)
        self.call(self.a, 'place-reference', first)
        self.call(self.a, 'place-reference', dict(reference=frame, **ref), 'second')
        self.reject('already_displayed', self.b, 'place-reference', first)
        self.reject('invalid_reference', self.b, 'place-reference', dict(first, reference=frame.replace('z:', 'K:')))
        self.reject('forbidden', self.b, 'displays', ref, '')
        self.reject('forbidden', self.b, 'take-object', dict(object_id=star))
        self.assertEqual(self.read(self.b, 'displays', space_id=hall)['items'][0]['reference'], frame)
        self.assertEqual(self.call(self.b, 'take-reference', first)['reference'], frame)
        self.assertNotIn(frame, [x['reference'] for x in self.read(self.a, 'displays', space_id=hall)['items']])
        self.assertEqual(self.read(self.a, 'displays', **ref)['items'][0]['reference'], frame)
        self.assert_ledger(900)

    def test_grant_authority_is_conserved_and_independent_of_entry(self):
        opened = self.open(self.mint('studio'))
        ref = dict(space_id=opened['space_id'])
        self.assertEqual(opened['authority_id'], self.alice)
        self.call(self.a, 'transfer-grant', dict(member_id=self.bob, **ref))
        self.reject('forbidden', self.a, 'grant-entry', dict(member_id=self.bob, **ref))
        self.reject('forbidden', self.b, 'enter-space', ref)
        personal, = [x for x in self.read(self.b, 'authorities')['items'] if x['space_id'] == ref['space_id']]
        self.assertEqual((personal['space_id'], personal['object_id'], personal['shared']), (ref['space_id'], None, False))
        card = dict(object_id=self.mint('card'))
        self.reject('forbidden', self.b, 'transfer-grant', ref | card)
        self.call(self.a, 'send', dict(member_id=self.bob, **card))
        self.call(self.b, 'transfer-grant', ref | card)
        self.call(self.b, 'grant-entry', dict(member_id=self.bob, **ref))
        self.call(self.b, 'enter-space', ref)
        self.call(self.b, 'transfer-grant', dict(shared=True, **ref), 'share')
        self.reject('forbidden', self.b, 'transfer-grant', dict(ref, shared=True), 'reclaim')
        self.call(self.a, 'enter-space', ref)
        self.assertTrue(any(x['shared'] and x['space_id']==ref['space_id'] for x in self.read(self.a, 'authorities')['items']))
        guest = self.join(**ref)
        self.assertTrue(self.read(self.c, 'space', **ref)['can_grant'])
        self.call(self.c, 'leave-space', self.departure(self.c, **ref))
        self.assertEqual([s['space_id'] for s in self.read(self.c, 'authorities')['items']], [self.read(self.c, 'me')['member_id']])
        self.reject('forbidden', self.c, 'grant-entry', dict(member_id=guest['member_id'], **ref))
        self.assert_ledger(900)

    def test_fix_from_hand_is_atomic_and_personal(self):
        book = self.mint('book')
        ref = dict(space_id=self.open(book)['space_id'])
        self.call(self.a, 'enter-space', ref)
        self.reject('containment_cycle', self.a, 'send', self.cargo(book, **ref))
        data = dict(object_id=self.seed)
        hall = self.read(self.a, 'spaces')['items'][-1]['space_id']
        plan = dict(steps=[dict(action='send', **self.cargo(self.seed, space_id=hall)), dict(action='fix-object', **data)])
        result, thief = self.race((self.a, 'together', plan), (self.b, 'take-object', data))
        self.assertEqual(thief, 'forbidden')
        self.assertEqual(result, self.call(self.a, 'together', plan))
        receipt = self.read(self.a, 'objects', hall=True)['items'][0]
        self.assertEqual(self.read(self.a, 'wallet')['available_g'], 97)
        self.call(self.a, 'unfix-object', dict(object_id=self.seed))
        self.call(self.b, 'take-object', dict(object_id=self.seed))
        again = self.fasten(self.b, data)
        self.assertEqual((again['key_id'], again['cost_g']), (receipt['key_id'], 0))
        self.assert_ledger(900)

    def test_unlock_and_take_does_not_leave_the_object_on_the_floor(self):
        book = dict(object_id=self.mint('book'))
        fixed = self.fasten(self.a, book)
        self.call(self.a, 'send', dict(member_id=self.bob, object_id=fixed['key_id']))
        request = book | dict(take=True)
        self.reject('forbidden', self.a, 'unfix-object', request)
        released, thief = self.race((self.b, 'unfix-object', request), (self.a, 'take-object', book))
        self.assertEqual(thief, 'forbidden')
        self.assertEqual(released['key_id'], fixed['key_id'])
        self.assertEqual(self.read(self.b, 'object', **book)['held']['key_id'], fixed['key_id'])
        self.assertNotIn(book['object_id'], [o['object_id'] for o in self.read(self.a, 'objects', hall=True)['items']])
        again = self.fasten(self.b, book)
        self.assertEqual(again['cost_g'], 0)
        self.assertEqual(released, self.call(self.b, 'unfix-object', request))
        floor = {o['object_id']: o for o in self.read(self.a, 'objects', hall=True)['items']}
        self.assertTrue(floor[book['object_id']]['fixed'])
        self.assert_ledger(900)

    def test_presence_and_key_can_contribute_to_one_exact_delivery(self):
        alice = self.read(self.a, 'me')['member_id']
        reader = self.join(outside=True)['member_id']
        room = dict(space_id=self.open(self.mint('cabinet'))['space_id'])
        self.call(self.a, 'enter-space', room)
        book = dict(object_id=self.seed)
        fixed = self.fasten(self.a, book | room)
        key = fixed['key_id']
        self.call(self.a, 'send', dict(object_id=key, member_id=self.bob))
        terms = dict(key_id=key, peer_id=alice, recipient_id=reader, **book)
        self.reject('forbidden', self.a, 'offer-key', terms)
        self.reject('forbidden', self.b, 'offer-key', terms | dict(peer_id=self.bob))
        offer = self.call(self.b, 'offer-key', terms)
        self.reject('already_offered', self.b, 'offer-key', terms, 'duplicate')
        ref = dict(release_id=offer['event_id'])
        delivery = dict(recipient_id=reader, **book, **room, **ref)
        visible, = self.read(self.a, 'key-offers')['items']
        self.assertEqual(visible, self.read(self.b, 'receipt', event_id=offer['event_id'])['items'][0])
        self.assertEqual(visible['issuer'], self.bob)
        self.assertNotIn('space_id', visible)
        self.assertFalse(self.read(self.c, 'key-offers')['items'])
        self.reject('not_found', self.c, 'receipt', dict(event_id=offer['event_id']), '')
        self.reject('forbidden', self.b, 'enter-space', room)
        self.reject('forbidden', self.b, 'unfix-object', book | dict(space_id=key))
        self.reject('forbidden', self.a, 'unfix-object', book | room)
        self.reject('forbidden', self.a, 'unfix-object', delivery | dict(recipient_id=alice))
        self.reject('invalid_fields', self.a, 'unfix-object', book | room | ref)
        self.reject('invalid_fields', self.a, 'unfix-object', delivery | dict(take=True))
        self.call(self.a, 'leave-space', self.departure(self.a, **room))
        self.assertEqual(self.read(self.a, 'key-offers')['items'], [visible])
        del delivery['space_id']
        self.call(self.b, 'offer-key', terms | dict(recipient_id=alice), 'alternative')
        self.assert_ledger(900)
        self.reject('forbidden', self.b, 'deposit-g', dict(object_id=self.seed, amount_g=1))
        result, theft = self.race((self.a, 'unfix-object', delivery), (self.a, 'take-object', book | room))
        self.assertEqual(theft, 'forbidden')
        self.assertEqual(result['issuer'], self.bob)
        self.assertEqual(result, self.call(self.a, 'unfix-object', delivery))
        self.assertEqual(offer, self.call(self.b, 'offer-key', terms))
        self.assertFalse(self.read(self.b, 'key-offers')['items'])
        for who in self.a, self.b:
            outcome, = self.read(who, 'receipt', event_id=offer['event_id'])['items']
            self.assertEqual(outcome, visible | dict(state='delivered'))
        self.reject('not_found', self.c, 'receipt', dict(event_id=offer['event_id']), '')
        self.assertEqual(self.read(self.c, 'object', **book)['held']['key_id'], key)
        self.reject('not_found', self.c, 'space', room, '')
        self.assertGreater(self.read(self.c, 'object', object_id=self.seed)['held']['available_g'], 0)
        self.assert_ledger(900)

    def test_moving_a_key_even_temporarily_ends_consent(self):
        book = dict(object_id=self.mint('book'))
        key = self.fasten(self.a, book)['key_id']
        terms = dict(key_id=key, peer_id=self.bob, recipient_id=self.bob, **book)

        def offer(label):
            return dict(release_id=self.call(self.a, 'offer-key', terms, label)['release_id'])

        first = offer('first')
        sent = self.call(self.a, 'send', self.cargo(key, member_id=self.bob, body='钥匙'))
        self.call(self.b, 'take-object', dict(object_id=key, message_id=sent['message_id']))
        self.call(self.b, 'send', dict(object_id=key, member_id=self.read(self.a, 'me')['member_id']))
        current = offer('current')
        self.assertEqual(self.read(self.a, 'receipt', event_id=first['release_id'])['items'][0]['state'], 'ended')
        self.assertEqual(self.read(self.b, 'receipt', event_id=first['release_id'])['items'][0]['state'], 'ended')
        self.reject('forbidden', self.b, 'unfix-object', dict(recipient_id=self.bob, **book, **first))
        self.call(self.b, 'unfix-object', dict(recipient_id=self.bob, **book, **current))
        self.assertFalse(self.read(self.b, 'key-offers')['items'])
        self.assert_ledger(900)

    def test_existing_key_authority_can_be_used(self):
        self.call(self.c, 'join', self.invitation())
        alice = self.read(self.a, 'me')['member_id']
        book = dict(object_id=self.mint('book'))
        key = self.fasten(self.a, book)['key_id']
        self.call(self.a, 'send', dict(member_id=self.bob, object_id=key))
        terms = dict(key_id=key, peer_id=alice, recipient_id=alice, **book)
        ref = dict(release_id=self.call(self.b, 'offer-key', terms)['release_id'])
        self.reject('forbidden', self.c, 'unfix-object', dict(recipient_id=alice, **book, **ref))
        self.limit_activity(self.b)
        self.call(self.a, 'unfix-object', dict(recipient_id=alice, **ref, **book))
        self.assertIn('held', self.read(self.a, 'object', **book))
        self.assert_ledger(902)

    def test_offers_are_reconciled_even_before_anyone_uses_them(self):
        book = dict(object_id=self.mint('book'))
        key = self.fasten(self.a, book)['key_id']
        self.call(self.a, 'offer-key', dict(key_id=key, peer_id=self.bob, recipient_id=self.bob, **book))
        with store.connect(self.path) as db:
            db.execute('DELETE FROM key_offers')
        with self.assertRaisesRegex(audit.AuditError, 'key offers'):
            self.assert_ledger(900)

    def test_the_book_itself_carries_g(self):
        book = dict(object_id=self.mint('book'))
        original = self.read(self.a, 'object', **book)
        ref = dict(space_id=self.open(book['object_id'])['space_id'])
        args = dict(amount_g=12, source_id=self.seed, **book)
        self.reject('insufficient_funds', self.a, 'deposit-g', args | dict(amount_g=1000))
        self.assertEqual(self.read(self.a, 'object', **book)['held']['available_g'], 0)
        self.reject('forbidden', self.b, 'deposit-g', dict(amount_g=1, **book))
        receipt = self.call(self.a, 'deposit-g', args)
        self.assertEqual(receipt['mark'], original['mark'])
        self.call(self.a, 'deposit-g', dict(amount_g=1, **book), 'another')
        self.call(self.a, 'send', dict(member_id=self.bob, **book))
        self.assertEqual(receipt, self.call(self.a, 'deposit-g', args))
        self.reject('forbidden', self.b, 'enter-space', ref)
        self.call(self.a, 'enter-space', ref)
        self.reject('forbidden', self.a, 'deposit-g', args, 'late')
        self.assertEqual(self.read(self.b, 'object', **book)['held']['available_g'], 13)
        self.assert_ledger(900)

    def test_object_powers_follow_custody_and_acquisition_need_not_begin_a_stay(self):
        first, second = [dict(space_id=self.open(self.mint(key))['space_id']) for key in ('one', 'two')]
        card = dict(object_id=self.mint('card'))
        self.call(self.a, 'grant-entry', dict(acquire=True, **first, **card))
        self.call(self.a, 'grant-entry', second | card, 'ticket')
        self.call(self.a, 'transfer-grant', second | card)
        self.call(self.a, 'send', dict(member_id=self.bob, **card))
        self.assertNotIn('held', self.read(self.a, 'object', **card))
        for page in ('passages', 'authorities'):
            self.reject('forbidden', self.a, page, card, '')
        held = self.read(self.b, 'object', **card)['held']
        self.assertEqual((held['passage_count'], held['grant_count']), (2, 1))
        authority, = self.read(self.b, 'authorities', **card)['items']
        self.assertEqual(authority['space_id'], second['space_id'])
        page = self.read(self.b, 'passages', page_size=1, **card)
        self.assertFalse(page['items'][0]['acquire'])
        invite, = self.read(self.b, 'passages', before=page['next_before'], **card)['items']
        self.assertEqual(invite['space_id'], first['space_id'])
        self.assertTrue(invite['acquire'])
        redeem = dict(acquire_only=True, **card)
        self.reject('forbidden', self.b, 'enter-space', redeem | second)
        self.reject('invalid_fields', self.b, 'enter-space', dict(acquire_only=True, **first))
        result = self.call(self.b, 'enter-space', redeem | first)
        self.assertTrue(result['acquired'])
        self.assertNotIn('version', result)
        self.read(self.b, 'space', **first)
        self.reject('forbidden', self.b, 'enter-space', redeem | first, 'again')
        self.assertEqual(self.read(self.b, 'object', **card)['held']['passage_count'], 1)
        self.call(self.b, 'send', dict(member_id=self.read(self.a, 'me')['member_id'], **card))
        self.assertEqual(result, self.call(self.b, 'enter-space', redeem | first))
        self.assertIn('grant_id', self.read(self.b, 'space', **first))
        self.assert_ledger(900)

    def test_star_outside(self):
        star = self.mint('star')
        receipt = self.join(object_id=star, outside=True)
        self.assertNotIn('space_id', receipt)
        self.assertEqual(self.read(self.c, 'object', mark=receipt['mark'])['object_id'], star)
        self.assertIn(receipt['member_id'], [s['space_id'] for s in self.read(self.c, 'spaces')['items']])
        self.read(self.c, 'objects', hall=True)  # This layout explicitly opens the hall to everyone.
        self.reject('not_found', self.c, 'send', self.cargo(star, space_id=self.read(self.a, 'spaces')['items'][0]['space_id']))
        self.reject('insufficient_funds', self.c, 'open-interior', dict(object_id=star))
        self.now = '2030-01-03T03:04:05.000+00:00'
        self.call(self.c, 'claim-ubi', dict(amount_g=2))
        opened = self.call(self.c, 'open-interior', dict(object_id=star))
        ref = dict(space_id=opened['space_id'])
        self.call(self.c, 'enter-space', ref)
        self.assertEqual(self.read(self.c, 'space', **ref)['member_ids'], [receipt['member_id']])
        self.reject('forbidden', self.a, 'enter-space', ref)
        self.reject('containment_cycle', self.c, 'send', self.cargo(star, **ref))
        self.assert_ledger(902)

    def test_ship(self):
        ship, table = self.mint('ship'), self.mint('table')
        opened = self.open(ship)
        ref = dict(space_id=opened['space_id'])
        self.call(self.a, 'enter-space', ref)
        self.call(self.a, 'send', dict(body='昨日', **ref), 'yesterday')
        item = dict(object_id=table, **ref)
        self.put(self.a, item)
        fixed = self.call(self.a, 'fix-object', item)
        self.assertEqual(fixed['cost_g'], 1)
        sent = self.call(self.a, 'send', self.cargo(ship, member_id=self.bob, body='船'))
        self.call(self.b, 'take-object', dict(object_id=ship, message_id=sent['message_id']))
        self.reject('forbidden', self.b, 'enter-space', ref)
        self.reject('forbidden', self.b, 'take-object', item, 'table')
        self.call(self.a, 'grant-entry', dict(member_id=self.bob, **ref))
        self.call(self.b, 'enter-space', ref)
        self.assertEqual(self.read(self.b, 'messages', **ref)['items'][-1]['body'], '昨日')
        self.assertTrue(self.read(self.b, 'objects', **ref)['items'][0]['fixed'])
        self.call(self.a, 'send', dict(member_id=self.bob, object_id=fixed['key_id']))
        self.reject('forbidden', self.a, 'unfix-object', item)
        self.reject('forbidden', self.b, 'take-object', item, 'fixed')
        self.call(self.b, 'unfix-object', item)
        self.call(self.b, 'take-object', item, 'released')
        self.put(self.b, dict(object_id=table))
        again = self.call(self.b, 'fix-object', dict(object_id=table))
        self.assertEqual((again['key_id'], again['cost_g']), (fixed['key_id'], 0))
        self.assert_ledger(900)

    def test_entry_is_not_authority(self):
        opened = self.open(self.mint('book'))
        ref = dict(space_id=opened['space_id'])
        guest = self.join(**ref)
        self.assertIn(ref['space_id'], [r['space_id'] for r in self.read(self.c, 'spaces')['items']])
        target = dict(member_id=self.bob, **ref)
        self.reject('forbidden', self.c, 'grant-entry', target)
        self.call(self.a, 'transfer-grant', dict(member_id=guest['member_id'], space_id=opened['space_id']))
        self.reject('forbidden', self.a, 'grant-entry', target)
        self.call(self.c, 'grant-entry', target)
        self.call(self.b, 'enter-space', ref)
        self.assert_ledger(900)
        with store.connect(self.path) as db:
            db.execute('DELETE FROM grants WHERE subject=?', (int(self.bob, 16),))
        with self.assertRaisesRegex(audit.AuditError, 'passages'):
            self.assert_ledger(900)

    def test_acquisition_is_not_a_reusable_ticket(self):
        ref = dict(space_id=self.open(self.mint('book'))['space_id'])
        card = dict(object_id=self.mint('card'))
        self.call(self.a, 'grant-entry', dict(acquire=True, **ref, **card))
        self.call(self.a, 'send', dict(member_id=self.bob, **card))
        entered = self.call(self.b, 'enter-space', ref | card)
        self.assertTrue(entered['acquired'])
        self.assertIn('grant_id', self.read(self.b, 'space', **ref))
        self.assertEqual(entered, self.call(self.b, 'enter-space', ref | card))
        self.reject('forbidden', self.b, 'enter-space', ref | card, 'again')
        self.call(self.b, 'enter-space', ref, 'personal')
        self.assert_ledger(900)

    def test_reusable_ticket_follows_the_holder_not_the_maker(self):
        ref = dict(space_id=self.open(self.mint('book'))['space_id'])
        card = dict(object_id=self.mint('ticket'))
        self.call(self.a, 'grant-entry', ref | card)
        self.call(self.a, 'send', dict(member_id=self.bob, **card))
        visit = self.call(self.b, 'enter-space', ref | card)
        self.assertFalse(visit['acquired'])
        guest = self.join(outside=True)
        self.call(self.b, 'send', dict(member_id=guest['member_id'], **card))
        self.reject('not_found', self.b, 'space', ref, '')
        self.reject('forbidden', self.b, 'enter-space', ref | card, 'again')
        self.call(self.c, 'enter-space', ref | card)
        self.assert_ledger(900)

    def test_a_passage_can_go_to_the_door_via_a_messenger(self):
        ref = dict(space_id=self.open(self.mint('book'))['space_id'])
        card = dict(object_id=self.mint('card'))
        self.call(self.a, 'grant-entry', dict(acquire=True, **ref, **card))
        for obj in (card['object_id'], self.seed):
            self.call(self.a, 'send', dict(member_id=self.bob, object_id=obj), obj)
        code = invite_code()
        letter = dict(invite_hash=digest(code), **ref, source_id=self.seed)
        self.reject('forbidden', self.b, 'invite', letter)
        self.call(self.b, 'invite', letter | card)
        receipt = self.call(self.c, 'join', dict(invite=code))
        self.assertEqual(receipt['space_id'], ref['space_id'])
        self.assertEqual(receipt['object_id'], card['object_id'])
        personal, = [p for p in self.read(self.c, 'passages')['items'] if p['space_id'] == ref['space_id']]
        self.assertFalse(personal.get('object_id'))
        self.assert_ledger(900)

    def test_door_ticket_is_not_a_personal_grant(self):
        ref = dict(space_id=self.open(self.mint('ship'))['space_id'])
        ticket = dict(object_id=self.mint('ticket'))
        self.call(self.a, 'grant-entry', ref | ticket)
        for obj in (ticket['object_id'], self.seed):
            self.call(self.a, 'send', dict(member_id=self.bob, object_id=obj), obj)
        code = invite_code()
        letter = dict(invite_hash=digest(code), **ref, source_id=self.seed)
        self.reject('forbidden', self.b, 'invite', letter | ticket)
        self.reject('forbidden', self.b, 'invite', dict(ticket=True, object_id=self.seed, **letter))
        self.call(self.b, 'invite', dict(ticket=True, **letter, **ticket))
        joined = self.call(self.c, 'join', dict(invite=code))
        self.assertTrue(joined['ticket'])
        visit = self.read(self.c, 'space', **ref)
        self.assertFalse(visit['can_grant'])
        self.call(self.c, 'send', dict(member_id=self.bob, **ticket))
        self.reject('not_found', self.c, 'space', ref, '')
        self.reject('forbidden', self.c, 'enter-space', ref)
        self.call(self.b, 'enter-space', ref | ticket)
        self.assert_ledger(900)

    def test_interiors_have_marks_but_marks_do_not_reveal_interiors(self):
        hall = self.read(self.host, 'me')['member_id']
        identity = self.read(self.a, 'object', space_id=hall)
        self.assertEqual(self.read(self.b, 'object', mark=identity['mark']), identity)
        self.call(self.a, 'send', dict(member_id=self.bob, body='大厅 \0{' + identity['mark'] + '}'))
        self.reject('forbidden', self.b, 'take-object', dict(object_id=identity['object_id']))
        book = self.mint('book')
        opened = self.open(book)
        ref = dict(space_id=opened['space_id'])
        self.call(self.a, 'enter-space', ref)
        view = self.read(self.a, 'space', **ref)
        self.assertTrue(view['can_grant'])
        self.assertEqual(view['object_id'], book)
        self.assertEqual(self.read(self.a, 'object', mark=view['mark']), self.read(self.a, 'object', **ref))
        self.assertEqual(self.read(self.b, 'object', mark=view['mark'])['space_id'], book)
        with self.assertRaises(store.Problem):
            self.read(self.b, 'object', **ref)
        self.call(self.a, 'grant-entry', dict(member_id=self.bob, **ref))
        self.call(self.b, 'enter-space', ref)
        self.assertFalse(self.read(self.b, 'space', **ref)['can_grant'])
        key = dict(object_id=self.mint('stamp'), **ref)
        self.call(self.a, 'transfer-grant', key)
        self.put(self.a, key)
        self.assertFalse(self.read(self.b, 'space', **ref)['can_grant'])
        self.call(self.b, 'take-object', key, 'key')
        self.assertTrue(self.read(self.b, 'space', **ref)['can_grant'])
        self.assertFalse(self.read(self.a, 'space', **ref)['can_grant'])
        self.assert_ledger(900)

    def test_a_resident_has_a_mark_but_is_not_cargo(self):
        person = self.read(self.a, 'object', member_id=self.bob)
        profile = self.read(self.a, 'profile', member_id=self.bob)
        self.assertEqual(profile['mark'], person['mark'])
        self.assertEqual(profile['object_id'], person['object_id'])
        self.assertEqual(self.read(self.b, 'object', mark=person['mark']), person)
        self.call(self.a, 'send', dict(member_id=self.bob, body='你好 \0{' + person['mark'] + '}'))
        self.reject('forbidden', self.a, 'take-object', dict(object_id=person['object_id']))
        self.reject('forbidden', self.b, 'send', self.cargo(person['object_id'], member_id=self.alice))

    def test_containment_checks_the_full_ancestry(self):
        db = sqlite3.connect(':memory:')
        self.addCleanup(db.close)
        db.executescript('''CREATE TABLE deliveries(message_id INTEGER PRIMARY KEY, stream INTEGER);
            CREATE TABLE custody(id INTEGER PRIMARY KEY, holder INTEGER, space_id INTEGER, attached_to INTEGER, message_id INTEGER);''')
        db.executemany('INSERT INTO deliveries VALUES (?,?)', ((2*i, 2*i+1) for i in range(1, 1001)))
        db.executemany('INSERT INTO custody VALUES (?,NULL,NULL,NULL,?)', ((2*i+1, 2*i+2) for i in range(1, 1001)))
        self.assertFalse(physics.contains(db, 1, 2))
        self.assertTrue(physics.contains(db, 2002, 2))

    def test_the_key_can_contain_the_room_it_unlocks(self):
        box, book = self.mint('box'), self.mint('book')
        room = self.open(box)['space_id']
        self.call(self.a, 'enter-space', dict(space_id=room))
        fixed = self.fasten(self.a, dict(object_id=book, space_id=room))
        pocket = self.open(fixed['key_id'])['space_id']
        self.call(self.a, 'enter-space', dict(space_id=pocket), 'pocket')
        self.put(self.a, dict(object_id=box, space_id=pocket))
        # Attaching the key here closes a cycle. Lifting the book with its
        # key in one act leaves no loop, and must not require a second hand.
        self.reject('containment_cycle', self.a, 'unfix-object', dict(object_id=book))
        self.call(self.a, 'unfix-object', dict(object_id=book, take=True))
        self.assertIn('held', self.read(self.a, 'object', object_id=book))
        self.assert_ledger(900)

    def test_physical_law_even_without_a_verb(self):
        shell = self.mint('shell')
        cabin = self.open(shell)['space_id']
        ref = dict(space_id=cabin)
        self.call(self.a, 'enter-space', ref)
        with store.connect(self.path) as db:
            db.execute('BEGIN IMMEDIATE')
            alice, shell, cabin = (int(key, 16) for key in (self.alice, shell, cabin))
            self.assertFalse(physics.contains(db, shell, alice))
            self.assertEqual(cabin, shell)
            with self.assertRaisesRegex(sqlite3.IntegrityError, 'containment_cycle'):
                db.execute('UPDATE custody SET holder=NULL,space_id=? WHERE id=?', (cabin, shell))
            self.assertFalse(physics.contains(db, shell, alice))
            self.assertEqual(db.execute('SELECT holder FROM custody WHERE id=?', (shell,)).fetchone()[0], alice)

    def test_a_cycle_rolls_back_the_entire_joint_motion(self):
        ship = self.mint('ship')
        room = self.open(ship)['space_id']
        self.call(self.a, 'grant-entry', dict(space_id=room, member_id=self.bob))
        self.call(self.b, 'enter-space', dict(space_id=room))
        self.call(self.a, 'enter-space', dict(space_id=room))
        give = dict(action='send', member_id=self.bob)
        plan = dict(steps=[dict(give, object_id=self.seed), dict(action='send', **self.cargo(ship, space_id=room))])
        self.reject('containment_cycle', self.a, 'together', plan)
        self.assertIn('held', self.read(self.a, 'object', object_id=self.seed))
        self.call(self.a, 'send', dict(object_id=ship, member_id=self.bob))
        self.assertIn('held', self.read(self.b, 'object', object_id=ship))
        self.assert_ledger(900)

    def test_replay_requires_an_acyclic_result_not_an_acyclic_prefix(self):
        ship = self.mint('ship')
        cabin = self.open(ship)['space_id']
        self.call(self.a, 'enter-space', dict(space_id=cabin))
        # Temporarily omit the live write guard on this isolated test guild
        # to construct a historical prefix. Restore it before both audits.
        with self.checkout() as db:
            guard, = db.execute("SELECT sql FROM sqlite_schema WHERE name='acyclic_custody_UPDATE'").fetchone()
            db.execute('DROP TRIGGER acyclic_custody_UPDATE')
            try:
                self.put(self.a, dict(space_id=cabin, object_id=ship))
            finally:
                db.execute(guard)
        with self.assertRaisesRegex(audit.AuditError, 'containment cycle'):
            self.assert_ledger(900)
        self.call(self.a, 'take-object', dict(space_id=cabin, object_id=ship))
        self.assert_ledger(900)

    def test_nesting_cannot_close_a_cycle(self):
        a, b = self.mint('a'), self.mint('b')
        left, right = [dict(space_id=self.open(obj)['space_id']) for obj in (a, b)]
        self.call(self.a, 'enter-space', left, 'left')
        self.call(self.a, 'enter-space', right, 'right')
        self.put(self.a, dict(object_id=b, **left))
        self.reject('containment_cycle', self.a, 'send', self.cargo(a, **right), 'cycle')
        self.assert_ledger(900)
