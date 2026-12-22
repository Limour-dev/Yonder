"""Follow a manuscript both ways, without inheriting any of its readers."""
from tests.guild import GuildTest


class Manuscripts(GuildTest):
    def setUp(self):
        super().setUp()
        self.serial = 0
        self.reader = self.call(self.c, 'join', self.invitation())['member_id']
        self.first = self.call(self.a, 'create-space', dict(title='Private notes'))['space_id']
        self.second = self.call(self.b, 'create-space', dict(title='Elsewhere'))['space_id']

    def write(self, actor, space, body, **options):
        self.serial += 1
        data = dict(space_id=space, body=body, share_with_future=True, **options)
        return self.call(actor, 'write-draft', data, f'write-{self.serial}')['draft_id']

    def join(self, version):
        offer = self.call(self.a, 'offer-space', dict(space_id=self.first, version=version, kind='invite',
                                                      member_id=self.reader), str(version))
        self.call(self.c, 'decide-space', dict(offer_id=offer['offer_id'], response='accept'), str(version))

    def test_only_one_ending_visible_after_leaving_and_both_again_after_rejoining(self):
        base = self.write(self.a, self.first, 'common page', share_with_guild=True)
        left = self.write(self.a, self.first, 'private\r\n \r\n灯\r\n船', parent_draft_id=base)
        right = self.write(self.b, self.second, 'public', parent_draft_id=base, share_with_guild=True)
        self.join(1)
        self.reject('forbidden', self.c, 'draft-access', dict(draft_id=left, share_with_guild=True))
        # The public version survives even a closed source space.
        self.call(self.b, 'leave-space', dict(space_id=self.second, version=1))
        home = self.call(self.c, 'create-space', dict(title='Reading'))['space_id']
        sources = [dict(draft_id=left, paragraph=2), dict(draft_id=right, paragraph=1)]
        essay = self.write(self.c, home, 'reading', parent_draft_id=left, citations=sources, share_with_guild=True)
        self.assertEqual(self.read(self.c, 'space', space_id=home)['member_ids'], [self.reader])
        self.assertEqual(self.read(self.c, 'draft', draft_id=left, paragraph=2)['body'], '灯\r\n船')
        self.call(self.c, 'leave-space', dict(space_id=self.first, version=2))
        page = self.read(self.c, 'draft', draft_id=essay)
        self.assertIsNone(page['parent_draft_id'])
        self.assertEqual(page['citations'], sources[1:])
        self.assertNotIn(left, str(page))
        self.reject('not_found', self.c, 'draft', dict(draft_id=left, paragraph=2, body_offset=0))
        self.reject('not_found', self.c, 'drafts', dict(before=0, cited_draft_id=left))
        self.reject('not_found', self.c, 'drafts', dict(before=0, parent_draft_id=left))
        self.reject('not_found', self.c, 'write-draft', dict(space_id=home, body='new', share_with_future=True,
                                                             citations=sources))
        visible = self.read(self.c, 'drafts', before=0)
        self.assertEqual([item['draft_id'] for item in visible['items']], [essay, right, base])
        for hidden in (self.first, self.second, left, 'private'):
            self.assertNotIn(hidden, str(visible))
        self.join(3)
        self.assertEqual(self.read(self.c, 'draft', draft_id=essay)['citations'], sources)
        for link in sources:
            self.assertEqual(self.read(self.c, 'draft', **link)['parent_draft_id'], base)
        self.assertEqual(self.read(self.c, 'draft', draft_id=essay)['parent_draft_id'], left)
        self.assert_ledger(3000)

    def test_only_explicit_disclosure_and_restricted_author_can_stop_sharing(self):
        ref = self.write(self.b, self.second, 'private')
        target = dict(draft_id=ref)
        for invalid in ({}, dict(share_with_guild=1), dict(space_only=False), dict(space_only=True, share_with_guild=True)):
            self.reject('invalid_fields', self.b, 'draft-access', target | invalid)
        self.call(self.b, 'draft-access', target | dict(share_with_guild=True), 'share')
        self.appoint_appeals()
        report = self.call(self.c, 'report', dict(member_id=self.read(self.b, 'me')['member_id'], body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='reason'))
        self.call(self.b, 'draft-access', target | dict(space_only=True), 'stop')
        self.reject('restricted', self.b, 'draft-access', target | dict(share_with_guild=True), 'again')
        self.reject('not_found', self.c, 'draft', target)

    def test_stop_sharing_cuts_off_links_and_chunks_not_the_other_work(self):
        ref = self.write(self.a, self.first, 'secret\n\nold')
        self.write(self.a, self.first, 'latest', parent_draft_id=ref, share_with_guild=True)
        share = self.a, 'draft-access', dict(draft_id=ref, share_with_guild=True), 'open'
        receipt = self.call(*share)
        query = dict(draft_id=ref, paragraph=2)
        work = self.write(self.b, self.second, 'essay', citations=[query], share_with_guild=True)
        self.assertEqual(self.read(self.c, 'draft', **query, body_offset=1)['body_part'], 'ld')
        self.assertTrue(self.read(self.c, 'draft', draft_id=ref)['cited'])
        self.call(self.a, 'leave-space', dict(space_id=self.first, version=1))
        self.reject('forbidden', self.a, 'draft-access', share[2], 'after')
        self.call(self.a, 'draft-access', dict(draft_id=ref, space_only=True), 'stop')
        self.assertEqual(receipt, self.call(*share))
        self.reject('not_found', self.c, 'draft', query | dict(body_offset=1))
        self.assertEqual(self.read(self.c, 'draft', draft_id=work)['citations'], [])
        self.assertNotIn(ref, str(self.read(self.c, 'drafts', before=0)))

    def test_visibility_before_backlinks_pagination_and_bad_citation_is_atomic(self):
        ref = self.write(self.a, self.first, 'start', share_with_guild=True)
        link = dict(draft_id=ref, paragraph=1)
        args = dict(parent_draft_id=ref, citations=[link])
        self.write(self.b, self.second, 'hidden', **args)
        source = self.read(self.c, 'draft', draft_id=ref)
        self.assertFalse(source['continued'] or source['cited'])
        for bad, error in ((dict(link, paragraph=2), 'invalid_paragraph'), (dict(link, paragraph=True), 'invalid_integer'),
                           (dict(link, quote='secret'), 'invalid_fields')):
            self.reject(error, self.b, 'write-draft', dict(space_id=self.second, body='story', share_with_future=True,
                                                           citations=[link, bad]))
        self.assertEqual(len(self.read(self.b, 'drafts', before=0, space_id=self.second)['items']), 1)
        public = []
        for i in range(41):
            options = dict(share_with_guild=True) if i % 2 == 0 else {}
            draft = self.write(self.b, self.second, str(i), **args, **options)
            if options:
                public.append(draft)
        for selector in ('parent_draft_id', 'cited_draft_id'):
            page = self.read(self.c, 'drafts', before=0, **{selector: ref})
            self.assertEqual(page['next_before'], public[1])
            self.assertEqual([d['draft_id'] for d in page['items']], public[:0:-1])
            last = self.read(self.c, 'drafts', before=page['next_before'], **{selector: ref})
            self.assertEqual([d['draft_id'] for d in last['items']], public[:1])
            self.assertIsNone(last['next_before'])
