"""A discussion follows one uninterrupted stay, not a wall clock or a roster snapshot."""
from .guild import GuildTest
from .test_mentions import address


class Discussion(GuildTest):
    def setUp(self):
        super().setUp()
        self.scope = dict(space_id=self.call(self.a, 'create-space', dict(title='Garden'))['space_id'])

    def test_unnamed_spaces_have_distinct_boundaries(self):
        first = self.call(self.a, 'create-space', {}, 'first')
        self.assertEqual(self.call(self.a, 'create-space', {}, 'first'), first)
        self.scope = dict(space_id=first['space_id'])
        second = self.call(self.a, 'create-space', {}, 'second')['space_id']
        view = self.read(self.a, 'space', **self.scope)
        self.assertEqual(view['title'], '')
        self.assertEqual(view['member_ids'], [self.read(self.a, 'me')['member_id']])
        self.send(self.a, 1, 'private')
        self.invite(self.b, 1)
        self.assertEqual(self.read(self.b, 'space-messages', **self.scope)['items'], [])
        self.assertEqual(self.read(self.b, 'spaces')['items'][0]['title'], '')
        self.reject('not_found', self.b, 'space', dict(space_id=second))

    def invite(self, actor, version):
        peer = self.read(actor, 'me')['member_id']
        offer = self.call(self.a, 'offer-space', dict(self.scope, version=version, kind='invite', member_id=peer),
                          str(version))
        self.call(actor, 'decide-space', dict(offer_id=offer['offer_id'], response='accept'), str(version))

    def send(self, actor, version, body):
        return self.call(actor, 'send', dict(self.scope, version=version, body=body), body)

    def position(self):
        return self.read(self.b, 'positions', baseline=[self.scope])['positions'][0]

    def wait(self, position, **options):
        source = dict(self.scope, kind='space', **position, **options)
        return self.read(self.b, 'wait', timeout_seconds=0, sources=[source])['events']

    def test_another_join_changes_the_roster_but_not_my_history(self):
        self.send(self.a, 1, 'before')
        self.invite(self.b, 1)
        start = self.position()
        self.assertEqual(start, dict(joined_version=2, after='start'))
        first = self.send(self.a, 2, 'first')['message_id']
        self.call(self.c, 'join', self.invitation())
        self.invite(self.c, 2)
        second = self.send(self.c, 3, 'second')['message_id']
        mine = self.send(self.b, 3, 'mine')['message_id']
        event, = self.wait(start)
        self.assertEqual(event['message_id'], first)
        self.assertEqual(self.wait(event['position'], latest_incoming=True)[0]['message_id'], second)
        self.assertEqual(self.position(), dict(joined_version=2, after=mine))
        page = self.read(self.b, 'space-messages', **self.scope, page_size=2)
        self.assertEqual([m['message_id'] for m in page['items']], [mine, second])
        tail = self.read(self.b, 'space-messages', **self.scope, before=page['next_before'])
        self.assertEqual([m['message_id'] for m in tail['items']], [first])
        window = self.read(self.b, 'message-context', message_id=second)
        self.assertEqual(window['space_id'], self.scope['space_id'])
        self.assertNotIn('room_id', window)
        self.assertFalse(window['has_earlier'])
        self.assertEqual([m['message_id'] for m in window['items']], [first, second, mine])
        self.assertFalse(any('seq' in m for m in window['items']))

    def test_a_definition_in_the_discussion_belongs_to_that_stay(self):
        self.invite(self.b, 1)
        fields = [dict(name='座位', kind='number')]
        note = self.call(self.a, 'send', dict(self.scope, version=2, body='为后来者留空', roles=fields))
        key = dict(relation_id=note['message_id'], scope=self.scope)
        self.assertEqual(self.read(self.b, 'space-messages', **self.scope)['items'][0]['roles'], fields)
        self.call(self.b, 'send', dict(self.scope, version=2, body=address('M', note, 'message_id') + '（座位：4）'))
        self.assertEqual(len(self.read(self.b, 'find', **key)['items']), 1)
        self.call(self.b, 'leave-space', dict(self.scope, version=2))
        self.invite(self.b, 3)
        self.reject('not_found', self.b, 'find', key, '')
        self.assertEqual(len(self.read(self.a, 'find', **key)['items']), 1)

    def test_rejoining_retires_even_an_empty_subscription_and_my_own_old_letters(self):
        self.invite(self.b, 1)
        empty = self.position()
        self.send(self.a, 2, 'earlier')
        old = self.send(self.b, 2, 'then')
        previous = self.position()
        cursor = self.read(self.b, 'space-messages', **self.scope, page_size=1)['next_before']
        self.call(self.b, 'leave-space', dict(self.scope, version=2))
        self.send(self.a, 3, 'away')
        self.invite(self.b, 3)
        fresh = self.position()
        self.assertEqual(fresh, dict(joined_version=4, after='start'))
        for stale in (empty, previous):
            self.reject('source_changed', self.b, 'wait', dict(timeout_seconds=0, sources=[dict(
                self.scope, kind='space', **stale)]), '')
        mid = old['message_id']
        self.reject('cursor_lost', self.b, 'wait', dict(timeout_seconds=0, sources=[dict(
            self.scope, kind='space', joined_version=4, after=mid)]), '')
        self.reject('not_found', self.b, 'space-messages', dict(self.scope, before=cursor), '')
        self.reject('not_found', self.b, 'message', dict(message_id=mid), '')
        self.reject('not_found', self.b, 'message-context', dict(message_id=mid), '')
        self.reject('invalid_reference', self.b, 'send', dict(self.scope, version=4,
                                                                  body=address('M', old, 'message_id')), 'cite')
        now = self.send(self.b, 4, 'now')
        speech = next(r for r in self.read(self.b, 'relations')['items'] if r['title'] == '发言')
        hits = self.read(self.b, 'find', scope=self.scope, relation_id=speech['relation_id'])['items']
        self.assertEqual([hit['source'] for hit in hits], [address('M', now, 'message_id')])

    def test_rejoining_does_not_restore_a_poll_through_its_successor(self):
        self.invite(self.b, 1)
        proposal = dict(self.scope, title='Plant trees?', body='Where?', rule='survey', duration_seconds=30)
        old = self.call(self.a, 'open-space-poll', dict(proposal, version=2))['poll_id']
        self.call(self.b, 'leave-space', dict(self.scope, version=2))
        self.invite(self.b, 3)
        new = self.call(self.a, 'open-space-poll', dict(proposal, version=4, previous_poll_id=old), 'again')
        self.assertEqual(self.read(self.a, 'poll', poll_id=new['poll_id'])['previous_poll_id'], old)
        item, = self.read(self.b, 'space-polls', **self.scope)['items']
        self.assertEqual((item['poll_id'], item['previous_poll_id']), (new['poll_id'], None))
        self.reject('not_found', self.b, 'poll', dict(poll_id=old), '')
