"""An address survives a change of reader. Its authority does not."""
from .guild import GuildTest
from yonder.service import invoke
from yonder.store import Problem


class Receipts(GuildTest):
    funded = True

    def test_citing_an_act_preserves_the_address_not_authority_or_truth(self):
        bob = self.read(self.b, 'me')['member_id']
        given = self.call(self.a, 'give-object', dict(object_id=self.seed, member_id=bob))
        frame = f"\0{{E:{given['node_id']}:{given['guild_id']}:{given['event_id']}}}"
        words = '我付过钱了。' + frame
        claim = self.call(self.a, 'make-promise', dict(statement=words))
        declaration = self.read(self.b, 'receipt', event_id=claim['event_id'])
        self.assertEqual((declaration['view'], declaration['statement']), ('promise', words))
        self.assertNotIn('guarantee', declaration)
        self.assertFalse(self.read(self.b, 'history', event_id=claim['event_id'])['items'])
        hit, = self.read(self.b, 'mentions', targets=[frame])['items']
        self.assertEqual(hit['kind'], 'promise')
        roles = [dict(name='往事', kind='E')]
        relation = self.call(self.b, 'define-relation', dict(title='想再问问', roles=roles))
        query = dict(relation_id=relation['relation_id'], bindings=[dict(name='往事', value=frame)])
        self.call(self.b, 'relate', query)
        note, = self.read(self.a, 'find', **query)['items']
        self.assertEqual(note['author_id'], bob)
        self.reject('not_found', self.b, 'receipt', dict(event_id=given['event_id']), '')
        self.assertEqual(self.read(self.a, 'receipt', event_id=given['event_id'])['action'], 'give-object')

    def test_a_passage_is_not_a_visit_or_the_power_to_make_another_grant(self):
        room = self.call(self.a, 'open-interior', dict(object_id=self.seed, title='private', seal_id=self.seed))
        opening = self.read(self.a, 'receipt', event_id=room['event_id'])
        self.assertEqual((opening['authority_id'], opening['cost_g'], opening['seal_id']), (room['authority_id'], 1, self.seed))
        self.assertNotIn('title', opening)
        space = dict(space_id=room['space_id'])
        card = dict(object_id=self.call(self.a, 'create-object')['object_id'])
        invite = self.call(self.a, 'grant-entry', dict(space, **card, acquire=True))
        who = dict(member_id=self.read(self.b, 'me')['member_id'])
        self.call(self.a, 'give-object', card | who)
        handoff = self.call(self.a, 'transfer-grant', space | who)
        redeemed = self.call(self.b, 'enter-space', dict(space, **card, acquire_only=True))
        seen = self.read(self.b, 'receipt', event_id=redeemed['event_id'])
        self.assertTrue(seen['acquired'] and seen['acquire_only'])
        self.assertNotIn('version', seen)
        self.assertFalse(self.read(self.b, 'passages', **card)['items'])
        self.assertTrue(self.read(self.a, 'receipt', event_id=invite['event_id'])['acquire'])
        self.assertEqual(self.read(self.a, 'receipt', event_id=handoff['event_id'])['action'], 'transfer-grant')
        self.reject('not_found', self.b, 'receipt', dict(event_id=invite['event_id']), '')
        self.reject('forbidden', self.a, 'grant-entry', space | who, 'again')

    def test_an_edition_is_not_a_redirect_to_the_latest(self):
        form = self.call(self.a, 'create-clause', dict(title='First', template='Do {what}'))
        original = dict(clause_id=form['clause_id'])
        first = dict(event_id=form['event_id'])
        self.assertEqual(self.read(self.b, 'receipt', **first), self.read(self.b, 'clause', **original) | dict(view='clause'))
        changed = self.call(self.a, 'edit-clause', dict(original, revision_id=form['event_id'], title='Next', template='Try'))
        self.reject('state_changed', self.b, 'receipt', first, '')
        self.assertEqual(self.read(self.b, 'receipt', event_id=changed['event_id'])['template'], 'Try')
        self.call(self.a, 'delete-clause', dict(original, revision_id=changed['event_id']))
        self.reject('not_found', self.b, 'receipt', first, '')

    def test_offer_edition_and_delivery_follow_current_membership(self):
        bob = self.read(self.b, 'me')['member_id']
        scope = dict(space_id=self.call(self.a, 'create-space', dict(title='studio'))['space_id'])
        sent = self.call(self.a, 'offer-space', dict(scope, version=1, kind='invite', member_id=bob))
        offer = dict(entry_id=sent['offer_id'])
        self.reject('not_found', self.a, 'receipt', offer, '')
        self.assertEqual(self.read(self.b, 'receipt', **offer)['items'], self.read(self.b, 'space-offers')['items'])
        posted = self.call(self.a, 'post-issue', dict(scope, title='First', body='private'))
        issue = dict(issue_id=posted['issue_id'])
        self.reject('unknown_action', self.a, 'edit-issue', dict(issue, revision_id=posted['event_id'], title='Next', body='new'))
        signed = self.call(self.a, 'make-promise', dict(issue, statement='Review'))
        body = '燕子' * 15000
        delivered = self.call(self.a, 'fulfil-promise', dict(promise_id=signed['promise_id'], body=body))
        delivery = dict(event_id=delivered['event_id'])
        first = dict(event_id=posted['event_id'])
        self.reject('not_found', self.b, 'receipt', first, '')
        self.call(self.b, 'decide-space', dict(offer_id=offer['entry_id'], response='accept'))
        self.reject('not_found', self.b, 'receipt', offer, '')
        self.assertEqual(self.read(self.b, 'receipt', **first)['body'], 'private')
        letter = self.call(self.a, 'send', dict(scope, version=2, body='inside'))
        message = dict(event_id=letter['event_id'])
        self.assertEqual(self.read(self.b, 'receipt', **message)['body'], 'inside')
        item = self.read(self.b, 'receipt', **delivery)
        self.assertEqual(item['promise_id'], signed['promise_id'])
        source = item['delivery']['source']
        stream = invoke(self.path, self.b, 'receipt', delivery, source=source)
        self.assertEqual(b''.join(stream.chunks(self.path)), body.encode())
        self.call(self.b, 'leave-space', dict(scope, version=2))
        self.reject('not_found', self.b, 'receipt', message, '')
        self.reject('not_found', self.b, 'receipt', dict(event_id=signed['event_id']), '')
        self.reject('not_found', self.b, 'receipt', first, '')
        self.reject('not_found', self.b, 'receipt', delivery, '')
        with self.assertRaisesRegex(Problem, 'not_found'):
            invoke(self.path, self.b, 'receipt', delivery, source=source)

    def test_invitations_budgets_and_transfers_are_not_write_replays(self):
        issued, = self.read(self.a, 'invites')['items']
        self.invitation()
        invite = dict(entry_id=issued['invite_id'])
        self.assertEqual(self.read(self.a, 'receipt', **invite)['items'], [issued])
        self.reject('not_found', self.b, 'receipt', invite, '')
        opened = self.call(self.a, 'create-fund', dict(amount_g=1))
        entry = dict(entry_id=opened['object_id'])
        self.assertEqual(self.read(self.b, 'receipt', **entry)['items'][0]['available_g'], 1)
        ref = dict(event_id=opened['event_id'])
        self.reject('not_found', self.b, 'receipt', ref, '')
        self.assertEqual(self.read(self.a, 'receipt', **ref), self.read(self.a, 'history', **ref) | dict(view='history'))
        self.call(self.c, 'join', self.invitation())
        self.reject('not_found', self.c, 'receipt', ref, '')

    def test_allegation_and_reason_keep_their_separate_audiences(self):
        self.call(self.c, 'join', self.invitation())
        self.appoint_appeals()
        reported = self.call(self.c, 'report', dict(member_id=self.read(self.b, 'me')['member_id'], body='allegation'))
        ruled = self.call(self.a, 'restrict', dict(report_id=reported['report_id'], scope='social', duration_seconds=60, body='reason'))
        report, ruling = dict(entry_id=reported['report_id']), dict(entry_id=ruled['ruling_id'])
        self.reject('not_found', self.b, 'receipt', report, '')
        self.reject('not_found', self.c, 'receipt', ruling, '')
        for actor, address, view in [(self.c, report, 'reports'), (self.b, ruling, 'restrictions'), (self.a, report, 'reports')]:
            self.assertEqual(self.read(actor, 'receipt', **address), self.read(actor, view) | dict(view=view))
