"""Follow a manuscript both ways, without inheriting any of its readers."""
from .guild import GuildTest
from yonder import guest_library, originals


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

    def test_pair_links_only_through_live_endpoints(self):
        peer = self.read(self.a, 'me')['member_id']
        base = self.write(self.a, self.first, 'first', share_with_guild=True)
        link = dict(draft_id=base, paragraph=1)
        follow = self.write(self.b, self.second, 'next', parent_draft_id=base, citations=[link])
        book = dict(title='same', body='text', share_with_guild=True)
        old = self.call(self.a, 'publish-article', book)['article_id']
        new = self.call(self.b, 'publish-article', dict(book, draft_sources=[link], citations=[dict(cite_id=old)]))['article_id']
        options = dict(member_id=peer, page_size=1)
        page = self.read(self.b, 'work-links', **options)
        self.assertEqual(page['items'][0]['source_article_id'], old)
        more = self.read(self.b, 'work-links', before=page['next_before'], **options)
        self.assertEqual(more['items'][0]['source_draft_id'], base)
        row, = self.read(self.b, 'work-links', before=more['next_before'], **options)['items']
        self.assertEqual((row['draft_id'], row['relations']), (follow, ['citation', 'continuation']))
        self.assertNotIn(follow, str(self.read(self.a, 'work-links', member_id=self.read(self.b, 'me')['member_id'])))
        self.call(self.a, 'draft-access', dict(draft_id=base, space_only=True))
        self.assertFalse(self.read(self.b, 'work-links', before=page['next_before'], **options)['items'])
        self.assertIsNone(self.read(self.b, 'work-links', **options)['next_before'])
        self.call(self.a, 'withdraw-article', dict(article_id=old))
        empty = self.read(self.b, 'work-links', **options)
        self.assertFalse(empty['items'])
        self.assertNotIn(new, str(empty))

    def test_find_a_line_only_in_readable_versions(self):
        hidden = self.write(self.a, self.first, '灯油 private')
        # The first byte of the compass ends one block, the rest starts the next.
        prefix = '潮汐' * 12000
        prefix += 'x' * (2 * originals.BLOCK - len(prefix.encode()) - 5) + '\r\n\r\n'
        line = '🧭灯油 %_AbC'
        ref = self.write(self.a, self.first, prefix + line + '\n\n' + line, parent_draft_id=hidden)
        query = dict(keyword='🧭灯油 %_aBc')
        self.reject('invalid_fields', self.c, 'drafts', dict(query, keyword=' '))
        self.assertFalse(self.read(self.c, 'drafts', keyword='灯油')['items'])
        self.call(self.a, 'draft-access', dict(draft_id=ref, read_member_id=self.reader))
        hit, = self.read(self.c, 'drafts', shared=True, **query)['items']
        self.assertEqual((hit['draft_id'], hit['matched_paragraph']), (ref, 2))
        self.assertIn(line, hit['excerpt'])
        self.assertNotIn(hidden, str(hit))
        self.assertFalse(hit['can_continue'])
        self.assertEqual(self.read(self.c, 'draft', draft_id=ref, paragraph=2)['body'], line)
        across, = self.read(self.c, 'drafts', keyword='AbC\n\n🧭')['items']
        self.assertIsNone(across['matched_paragraph'])
        self.call(self.a, 'draft-access', dict(draft_id=ref, revoke_member_id=self.reader), 'stop')
        self.assertEqual(self.read(self.c, 'drafts', **query)['items'], [])
        self.assertFalse(self.read(self.c, 'drafts', keyword='灯油')['items'])
        self.reject('not_found', self.c, 'draft', dict(draft_id=ref, paragraph=2))

    def test_filter_before_paging_without_cursors_for_hidden_matches(self):
        base = self.write(self.a, self.first, 'original', share_with_guild=True)
        opts = dict(parent_draft_id=base, citations=[dict(draft_id=base, paragraph=1)])
        visible = [self.write(self.a, self.first, 'log', share_with_guild=True, **opts) for _ in range(21)]
        self.write(self.a, self.first, 'log', **opts)
        self.write(self.a, self.first, 'log', share_with_guild=True)
        self.write(self.a, self.first, 'other', share_with_guild=True, **opts)
        query = dict(keyword='log', parent_draft_id=base, cited_draft_id=base)
        page = self.read(self.c, 'drafts', **query)
        self.assertEqual([r['draft_id'] for r in page['items']], visible[:0:-1])
        last = self.read(self.c, 'drafts', before=page['next_before'], **query)
        self.assertEqual([r['draft_id'] for r in last['items']], visible[:1])
        self.assertIsNone(last['next_before'])
        self.call(self.a, 'draft-access', dict(draft_id=visible[0], space_only=True))
        self.assertIsNone(self.read(self.c, 'drafts', **query)['next_before'])
        self.assertEqual(self.read(self.c, 'drafts', before=page['next_before'], **query)['items'], [])

    def test_common_source_needs_two_unbroken_readable_paths(self):
        root = self.write(self.a, self.first, 'early', share_with_guild=True)
        base = self.write(self.a, self.first, 'blank', parent_draft_id=root, share_with_guild=True)
        bridge = self.write(self.a, self.first, 'private notes', parent_draft_id=base)
        left = self.write(self.a, self.first, 'roster', parent_draft_id=bridge, share_with_guild=True,
                          citations=[dict(draft_id=base, paragraph=1)])
        right = self.write(self.b, self.second, 'log', parent_draft_id=base, share_with_guild=True)
        pair = dict(draft_id=left, compare_draft_id=right)
        self.reject('not_found', self.c, 'draft', dict(pair, compare_draft_id=bridge))
        self.reject('not_found', self.c, 'draft', dict(pair, draft_id=bridge))
        missing = self.read(self.c, 'draft', **pair)
        self.assertIsNone(missing['common_draft_id'])  # A shared citation is not shared ancestry.
        self.assertNotIn(bridge, str(missing))
        self.assertNotIn('path_draft_ids', missing)
        self.call(self.a, 'draft-access', dict(draft_id=bridge, read_member_id=self.reader), 'read')
        found = self.read(self.c, 'draft', **pair)
        self.assertEqual(found['common_draft_id'], base)
        self.assertEqual(found['path_draft_ids'], [base, bridge, left])
        self.assertEqual(found['compare_path_draft_ids'], [base, right])
        for hidden in (self.first, self.second, 'private notes', root):
            self.assertNotIn(hidden, str(found))
        same = self.read(self.c, 'draft', draft_id=bridge, compare_draft_id=bridge)
        self.assertEqual(same['path_draft_ids'], [bridge])
        ancestor = self.read(self.c, 'draft', draft_id=base, compare_draft_id=left)
        self.assertEqual(ancestor['path_draft_ids'], [base])
        self.assertEqual(ancestor['compare_path_draft_ids'], [base, bridge, left])
        self.call(self.a, 'draft-access', dict(draft_id=bridge, revoke_member_id=self.reader), 'stop')
        self.assertEqual(self.read(self.c, 'draft', **pair), missing)

    def test_private_sources_are_not_public_footnotes(self):
        first = self.write(self.a, self.first, 'private log\n\nmissing signature')
        other = self.write(self.b, self.second, 'other record')
        author = self.read(self.b, 'me')['member_id']
        target = dict(draft_id=first)
        links = [dict(draft_id=other), dict(target, paragraph=2)]
        book = dict(title='Watch', body='Who was there?', share_with_guild=True)
        old = self.call(self.a, 'publish-article', book)['article_id']
        essay = dict(book, title='The blank', draft_sources=links, citations=[dict(cite_id=old)])
        publish = self.b, 'publish-article', essay, 'blank'
        self.reject('not_found', *publish)
        self.call(self.a, 'draft-access', dict(target, read_member_id=author), 'read')
        self.reject('forbidden', *publish)
        self.assertFalse(self.read(self.b, 'draft', draft_id=other)['has_articles'])
        self.call(self.a, 'draft-access', dict(target, continue_member_id=author), 'allow')
        for code, bad in [('invalid_fields', dict(target, relation='revision')),
                          ('invalid_paragraph', dict(target, paragraph=3))]:
            self.reject(code, self.b, 'publish-article', dict(essay, draft_sources=[bad]))
        receipt = self.call(*publish)
        ref = dict(article_id=receipt['article_id'])
        self.assertNotIn(first, str(receipt))
        self.assertEqual(self.read(self.b, 'article', **ref)['draft_sources'], [dict(links[0], paragraph=None), links[1]])
        for action, options in [('article', {}), ('article-relations', {})]:
            partial = self.read(self.a, action, **ref, **options)
            self.assertEqual(partial['draft_sources'], links[1:])
            self.assertNotIn(other, str(partial))
            hidden = self.read(self.c, action, **ref, **options)
            self.assertEqual(hidden['draft_sources'], [])
            self.assertEqual(hidden['citations'][0]['number'], 1)
            self.assertNotIn(first, str(hidden))
        self.reject('not_found', self.c, 'search', dict(target))
        self.call(self.b, 'article-access', dict(ref, share_with_guests=True))
        guest = guest_library.article(self.path, ref['article_id'])
        self.assertEqual(guest.read(self.path, 0), essay['body'].encode())
        self.assertEqual(self.read(self.c, 'search', keyword='signature')['items'], [])

        self.call(self.a, 'draft-access', dict(target, revoke_member_id=author), 'stop')
        self.assertEqual(self.call(*publish), receipt)
        self.reject('idempotency_conflict', self.b, 'publish-article', dict(essay, draft_sources=links[:1]), 'blank')
        self.assertNotIn(first, str(self.read(self.b, 'article', **ref)))
        self.reject('not_found', self.b, 'search', dict(target))
        self.assertTrue(self.read(self.a, 'draft', **target)['has_articles'])
        self.call(self.b, 'withdraw-article', ref)
        self.assertFalse(self.read(self.a, 'draft', **target)['has_articles'])
        self.assertEqual(self.read(self.a, 'search', **target)['items'], [])
        self.assertIsNone(guest_library.article(self.path, ref['article_id']))
        self.assert_ledger(3000)

    def test_read_only_backlinks_page_by_work_not_passage_or_edition(self):
        draft = self.write(self.a, self.first, 'first\n\nsecond')
        target = dict(draft_id=draft)
        self.call(self.a, 'draft-access', dict(target, read_member_id=self.reader))
        later = self.write(self.a, self.first, 'replacement', parent_draft_id=draft)
        works = []
        for n in range(21):
            data = dict(title='Witness', body=str(n), share_with_guild=True,
                        draft_sources=[dict(target, paragraph=1), dict(target, paragraph=2)])
            works.append(self.call(self.a, 'publish-article', data, str(n))['article_id'])
        self.assertFalse(self.read(self.a, 'draft', draft_id=later)['has_articles'])
        self.assertEqual(self.read(self.c, 'search', **target, mine=True)['items'], [])
        query = dict(target, keyword='witness')
        page = self.read(self.c, 'search', **query)
        self.assertEqual([r['article_id'] for r in page['items']], works[:0:-1])
        self.assertTrue(all(r['cite_status'] == 'none' for r in page['items']))
        last = dict(query, before=page['next_before'])
        self.assertEqual([r['article_id'] for r in self.read(self.c, 'search', **last)['items']], works[:1])
        # A visible citation can lead to a book even without a parent link.
        cited = self.write(self.a, self.first, 'margin', citations=[dict(target, paragraph=1)])
        book = dict(title='Commentary', body='note', share_with_guild=True,
                    draft_sources=[dict(draft_id=cited)])
        ref = self.call(self.a, 'publish-article', book, 'commentary')['article_id']
        self.assertNotIn(ref, [r['article_id'] for r in self.read(self.c, 'search', **target)['items']])
        self.call(self.a, 'draft-access', dict(draft_id=cited, read_member_id=self.reader), 'reveal')
        self.assertEqual(self.read(self.c, 'search', **target)['items'][0]['article_id'], ref)
        self.call(self.a, 'draft-access', dict(target, revoke_member_id=self.reader), 'stop')
        self.reject('not_found', self.c, 'search', last)

    def test_join_for_discussion_then_read_and_continue_just_one_version(self):
        hidden = self.write(self.a, self.first, 'notes', space_access='none')
        ref = self.write(self.a, self.first, 'first\n\nold ending', space_access='read', parent_draft_id=hidden)
        target = dict(draft_id=ref)
        links = dict(parent_draft_id=ref, citations=[dict(target, paragraph=2)])
        self.write(self.a, self.first, 'private ending', space_access='none', **links)
        self.join(1)
        page = self.read(self.c, 'drafts', space_id=self.first)
        item, = page['items']
        self.assertEqual((item['draft_id'], item['space_access']), (ref, 'read'))
        self.assertNotIn(hidden, str(page))
        self.assertFalse(item['continued'] or item['cited'] or item['can_continue'])
        self.reject('not_found', self.c, 'draft', dict(draft_id=hidden))
        self.reject('forbidden', self.c, 'draft-access', dict(target, space_access='continue'))
        write = dict(space_id=self.first, body='new', share_with_future=True)
        for name, value in links.items():
            self.reject('forbidden', self.c, 'write-draft', write | {name: value})
        self.assertEqual(self.read(self.c, 'draft', **target, paragraph=2)['body'], 'old ending')
        allow = self.a, 'draft-access', dict(target, space_access='continue'), 'allow'
        receipt = self.call(*allow)
        child = self.write(self.c, self.first, 'another ending', **links)
        self.call(self.c, 'leave-space', dict(space_id=self.first, version=2))
        self.call(self.a, 'draft-access', dict(target, space_access='none'), 'close')
        self.assertEqual(self.call(*allow), receipt)
        self.join(3)
        self.reject('not_found', self.c, 'draft', dict(target, paragraph=2))
        page = self.read(self.c, 'draft', draft_id=child)
        self.assertIsNone(page['parent_draft_id'])
        self.assertEqual(page['citations'], [])
        self.call(self.a, 'draft-access', dict(target, space_access='read'), 'restore')
        self.assertEqual(self.read(self.c, 'draft', draft_id=child)['citations'], links['citations'])
        self.assertEqual(self.read(self.c, 'draft', **target)['body'], 'first\n\nold ending')

    def test_author_can_withdraw_space_access_without_revoking_other_grants(self):
        self.join(1)
        ref = self.write(self.c, self.first, 'mine')
        target = dict(draft_id=ref)
        owner = self.read(self.a, 'me')['member_id']
        self.call(self.c, 'draft-access', dict(target, read_member_id=owner), 'trial')
        self.call(self.c, 'leave-space', dict(space_id=self.first, version=2))
        self.call(self.c, 'draft-access', dict(target, space_access='none'), 'close')
        self.assertEqual(self.read(self.c, 'draft-grants', **target)['space_access'], 'none')
        self.reject('not_found', self.c, 'draft', target)
        self.reject('forbidden', self.c, 'draft-access', dict(target, space_access='read'), 'again')
        self.assertFalse(self.read(self.a, 'draft', **target)['can_continue'])
        self.join(3)
        self.assertTrue(self.read(self.c, 'draft', **target)['can_continue'])
        self.call(self.c, 'draft-access', dict(target, share_with_guild=True), 'publish')
        self.assertTrue(self.read(self.a, 'draft', **target)['can_continue'])
        self.assertIsNone(self.read(self.b, 'draft', **target)['space_access'])
        self.call(self.c, 'draft-access', dict(target, space_only=True), 'withdraw')
        self.reject('not_found', self.a, 'draft', target)  # Even the maintainer.
        self.reject('not_found', self.b, 'draft', target)

    def test_one_version_without_a_seat_or_other_readers(self):
        base = self.write(self.a, self.first, 'private')
        ref = self.write(self.a, self.first, 'start\n\nsecond', parent_draft_id=base,
                         citations=[dict(draft_id=base, paragraph=1)])
        self.write(self.a, self.first, 'hidden ending', parent_draft_id=ref)
        target = dict(draft_id=ref)
        trial = self.a, 'draft-access', dict(target, read_member_id=self.reader), 'trial'
        receipt = self.call(*trial)
        self.reject('not_found', self.b, 'draft', target)
        self.reject('not_found', self.b, 'draft-grants', dict(target))
        self.reject('forbidden', self.c, 'draft-grants', dict(target))
        self.reject('forbidden', self.c, 'draft-access', dict(target, share_with_guild=True))
        self.reject('not_found', self.c, 'space', dict(space_id=self.first))
        self.reject('not_found', self.c, 'drafts', dict(space_id=self.first))
        self.assertEqual(self.read(self.c, 'space-offers')['items'], [])
        for filters in ({'shared': True}, {}):
            items = self.read(self.c, 'drafts', **filters)['items']
            self.assertEqual([item['draft_id'] for item in items], [ref])
        page = self.read(self.c, 'draft', **target)
        self.assertIsNone(page['space_id'])
        self.assertIsNone(page['parent_draft_id'])
        self.assertEqual(page['citations'], [])
        self.assertFalse(page['continued'] or page['can_continue'])
        self.assertEqual(self.read(self.c, 'draft', **target, paragraph=2)['body'], 'second')
        self.call(self.a, 'leave-space', dict(space_id=self.first, version=1))
        self.reject('not_found', self.a, 'draft', target)
        self.reject('forbidden', self.a, 'draft-access', dict(target, continue_member_id=self.reader), 'upgrade')
        roster = self.read(self.a, 'draft-grants', **target)
        self.assertFalse(roster['in_space'])
        self.assertEqual(roster['items'], [dict(member_id=self.reader, permission='read')])
        self.call(self.a, 'draft-access', dict(target, revoke_member_id=self.reader), 'stop')
        self.assertEqual(self.call(*trial), receipt)
        self.reject('not_found', self.c, 'draft', dict(target, paragraph=2))
        self.assertEqual(self.read(self.c, 'drafts')['items'], [])

    def test_read_write_and_restore_without_inheriting_permissions(self):
        ref = self.write(self.a, self.first, 'version one')
        recipient = self.read(self.b, 'me')['member_id']
        target = dict(draft_id=ref)
        self.call(self.a, 'draft-access', dict(target, read_member_id=self.reader), 'other')
        self.call(self.a, 'draft-access', dict(target, continue_member_id=recipient), 'write')
        self.assertNotIn(self.reader, str(self.read(self.b, 'draft', **target)))
        links = dict(parent_draft_id=ref, citations=[dict(target, paragraph=1)])
        child = self.write(self.b, self.second, 'revision', **links)
        self.reject('not_found', self.a, 'draft', dict(draft_id=child))
        self.reject('not_found', self.c, 'draft', dict(draft_id=child))
        self.assertFalse(self.read(self.c, 'draft', **target)['cited'])
        self.call(self.a, 'draft-access', dict(target, read_member_id=recipient), 'demote')
        write = dict(space_id=self.second, body='another', share_with_future=True)
        for key, value in links.items():
            self.reject('forbidden', self.b, 'write-draft', write | {key: value})
        self.reject('not_found', self.b, 'write-draft', dict(write, space_id=self.first))
        self.call(self.a, 'draft-access', dict(target, revoke_member_id=recipient), 'stop')
        page = self.read(self.b, 'draft', draft_id=child)
        self.assertEqual(page['body'], 'revision')
        self.assertIsNone(page['parent_draft_id'])
        self.assertEqual(page['citations'], [])
        self.assertEqual(self.read(self.c, 'draft', **target)['personal_grant'], 'read')
        self.call(self.a, 'draft-access', dict(target, continue_member_id=recipient), 'again')
        original = self.read(self.b, 'draft', **target)['body']
        restored = self.write(self.b, self.second, original, parent_draft_id=ref)
        self.assertEqual(self.read(self.b, 'draft', draft_id=restored)['body'], 'version one')
        self.assertEqual(self.read(self.b, 'draft', draft_id=child)['citations'], links['citations'])
        self.assert_ledger(3000)

    def test_roster_public_and_personal_access_are_additive(self):
        ref = self.write(self.a, self.first, 'version')
        target = dict(draft_id=ref)
        read = dict(target, read_member_id=self.reader)
        cancel = dict(target, revoke_member_id=self.reader)
        for conflict in (dict(share_with_guild=True), cancel, dict(space_only=True)):
            self.reject('invalid_fields', self.a, 'draft-access', read | conflict)
        for bad in (self.read(self.a, 'me')['member_id'], self.first):
            self.reject('invalid_members', self.a, 'draft-access', dict(target, read_member_id=bad))
        self.call(self.a, 'draft-access', read, 'trial')
        self.join(1)
        self.assertTrue(self.read(self.c, 'draft', **target)['can_continue'])
        self.call(self.c, 'leave-space', dict(space_id=self.first, version=2), 'leave')
        self.assertFalse(self.read(self.c, 'draft', **target)['can_continue'])
        self.call(self.a, 'draft-access', cancel, 'stop')
        self.reject('not_found', self.c, 'draft', target)
        self.join(3)
        self.assertIsNone(self.read(self.c, 'draft', **target)['personal_grant'])
        self.call(self.c, 'leave-space', dict(space_id=self.first, version=4), 'leave-again')
        self.reject('not_found', self.c, 'draft', target)
        self.call(self.a, 'draft-access', dict(target, share_with_guild=True), 'publish')
        self.call(self.a, 'draft-access', read, 'again')
        self.call(self.a, 'draft-access', cancel, 'stop-again')
        self.assertTrue(self.read(self.c, 'draft', **target)['can_continue'])
        self.assertEqual(self.read(self.c, 'drafts', shared=True)['items'], [])
        self.call(self.a, 'draft-access', read, 'last')
        self.call(self.a, 'draft-access', dict(target, space_only=True), 'private')
        self.reject('not_found', self.c, 'draft', target)
        self.assertEqual(self.read(self.a, 'draft-grants', **target)['items'], [])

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
        self.reject('not_found', self.c, 'draft', dict(draft_id=left, paragraph=2))
        self.reject('not_found', self.c, 'drafts', dict(cited_draft_id=left))
        self.reject('not_found', self.c, 'drafts', dict(parent_draft_id=left))
        self.reject('not_found', self.c, 'write-draft', dict(space_id=home, body='new', share_with_future=True,
                                                             citations=sources))
        visible = self.read(self.c, 'drafts')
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
        for invalid in ({}, dict(share_with_guild=1), dict(space_only=False), dict(space_access='write'),
                        dict(space_only=True, space_access='continue'), dict(space_only=True, share_with_guild=True)):
            self.reject('invalid_fields', self.b, 'draft-access', target | invalid)
        self.call(self.b, 'draft-access', target | dict(share_with_guild=True), 'share')
        self.call(self.b, 'draft-access', target | dict(read_member_id=self.reader), 'personal')
        self.appoint_appeals()
        report = self.call(self.c, 'report', dict(member_id=self.read(self.b, 'me')['member_id'], body='report'))
        self.call(self.a, 'restrict', dict(report_id=report['report_id'], scope='social', duration_seconds=60, body='reason'))
        self.reject('restricted', self.b, 'draft-access', target | dict(continue_member_id=self.reader), 'allow')
        self.call(self.b, 'draft-access', target | dict(revoke_member_id=self.reader), 'revoke')
        self.call(self.b, 'draft-access', dict(target, space_access='none'), 'close')
        self.reject('restricted', self.b, 'draft-access', dict(target, space_access='read'), 'reopen')
        self.call(self.b, 'draft-access', target | dict(space_only=True), 'stop')
        self.reject('restricted', self.b, 'draft-access', target | dict(share_with_guild=True), 'again')
        self.reject('not_found', self.c, 'draft', target)

    def test_stop_sharing_cuts_off_links_and_original_not_the_other_work(self):
        ref = self.write(self.a, self.first, 'secret\n\nold')
        self.write(self.a, self.first, 'latest', parent_draft_id=ref, share_with_guild=True)
        share = self.a, 'draft-access', dict(draft_id=ref, share_with_guild=True), 'open'
        receipt = self.call(*share)
        query = dict(draft_id=ref, paragraph=2)
        work = self.write(self.b, self.second, 'essay', citations=[query], share_with_guild=True)
        self.assertEqual(self.read(self.c, 'draft', **query)['body'], 'old')
        self.assertTrue(self.read(self.c, 'draft', draft_id=ref)['cited'])
        self.call(self.a, 'leave-space', dict(space_id=self.first, version=1))
        self.reject('forbidden', self.a, 'draft-access', share[2], 'after')
        self.call(self.a, 'draft-access', dict(draft_id=ref, space_only=True), 'stop')
        self.assertEqual(receipt, self.call(*share))
        self.reject('not_found', self.c, 'draft', query)
        self.assertEqual(self.read(self.c, 'draft', draft_id=work)['citations'], [])
        self.assertNotIn(ref, str(self.read(self.c, 'drafts')))

    def test_visibility_before_backlinks_pagination_and_bad_citation_is_atomic(self):
        ref = self.write(self.a, self.first, 'start', share_with_guild=True)
        link = dict(draft_id=ref, paragraph=1)
        args = dict(parent_draft_id=ref, citations=[link])
        self.write(self.b, self.second, 'hidden', **args)
        source = self.read(self.c, 'draft', draft_id=ref)
        self.assertFalse(source['continued'] or source['cited'])
        for bad, error in ((dict(link, paragraph=2), 'invalid_paragraph'), (dict(link, paragraph=True), 'invalid_fields'),
                           (dict(link, quote='secret'), 'invalid_fields')):
            self.reject(error, self.b, 'write-draft', dict(space_id=self.second, body='story', share_with_future=True,
                                                           citations=[link, bad]))
        self.assertEqual(len(self.read(self.b, 'drafts', space_id=self.second)['items']), 1)
        public = []
        for i in range(41):
            options = dict(share_with_guild=True) if i % 2 == 0 else {}
            draft = self.write(self.b, self.second, str(i), **args, **options)
            if options:
                public.append(draft)
        for selector in ('parent_draft_id', 'cited_draft_id'):
            page = self.read(self.c, 'drafts', **{selector: ref})
            self.assertIsInstance(page['next_before'], str)
            self.assertNotEqual(page['next_before'], public[1])
            self.assertEqual([d['draft_id'] for d in page['items']], public[:0:-1])
            last = self.read(self.c, 'drafts', before=page['next_before'], **{selector: ref})
            self.assertEqual([d['draft_id'] for d in last['items']], public[:1])
            self.assertIsNone(last['next_before'])
