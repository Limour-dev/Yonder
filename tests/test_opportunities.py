"""Personal alerts follow live contract eligibility, not the public board cursor."""

from unittest.mock import patch

from tests.contracts import at
from tests.guild import GuildTest, POST
from yonder import board, opportunities, service, snapshots, store
from yonder.common import epoch_ms


class Opportunities(GuildTest):
    def setUp(self):
        super().setUp()
        member = self.call(self.b, 'me')
        self.bid = member['member_id']
        self.credential = int(member['credential_id'], 16)
        self.cid = self.call(self.c, 'join', self.invitation())['member_id']

    def alerts(self, actor, before=0, **filters):
        return self.call(actor, 'opportunities', dict(before=before, **filters))

    def post(self, key, **fields):
        job = self.call(self.a, 'post', POST | {'reward_g': 5} | fields, key)
        return {'task_id': job['task_id'], 'version': 1}

    def test_index_and_full_scan_agree_in_one_snapshot(self):
        both = dict(tags=['渡口', 'Straße'], language='zh-Hans')
        filters = dict(tags=['STRASSE', '渡口'], all_tags=True, language='ZH-HANS', excluded_tags=['草稿'])
        for i in range(22):
            self.post(str(i), **both)
        self.post('partial', tags=['渡口'], language='zh-Hans')
        self.post('excluded', **both, excluded_member_ids=[self.bid])
        self.post('wrong-language', tags=both['tags'], language='zh')
        self.post('priority', **both, target_member_id=self.cid, priority_seconds=10)
        self.post('direct', target_member_id=self.bid, tags=['草稿'])
        self.post('keyword', criteria='100%_')
        saved = self.post('saved', language='ja')
        self.call(self.b, 'set-preferences', dict(language='JA', ack_storage=True))
        self.call(self.b, 'bookmark', saved)
        self.call(self.b, 'set-preferences', filters | dict(ack_storage=True), 'both')

        def compare(now):
            now = epoch_ms(now)
            with store.connect(self.path, readonly=True) as db:
                db.execute('BEGIN')
                for action, data in [('list', filters | dict(sort='reward', before=0)),
                                     ('opportunities', dict(before=0)), ('opportunities', dict(before=0, saved=True)),
                                     ('lobby', dict(skip_tasks=True))]:
                    while True:
                        args = db, int(self.bid, 16), action, data, now
                        page = service.query(*args, credential=self.credential)
                        # Bypass all candidate pruning, including the keyword fast rejection.
                        with patch.object(opportunities, 'candidate_seqs', return_value=('SELECT seq FROM tasks', ())):
                            self.assertEqual(page, service.query(*args, credential=self.credential))
                        if not page.get('next_before'):
                            break
                        data = data | dict(before=page['next_before'])

        compare(self.now)
        self.call(self.b, 'subscribe', dict(keyword='%_'))
        compare(at(10))
        self.assertIsNone(self.alerts(self.b, saved=True)['items'][0]['reason'])

    def test_keyword_context_only_for_live_keyword_rows_on_the_requested_page(self):
        for i, word in enumerate(['STRASSE', '港']):
            self.call(self.b, 'subscribe', dict(keyword=word), str(i))
        criteria = 'ß' * 200 + '北港 Straße' + '🌊' * 200
        job = self.post('original', criteria=criteria)
        self.post('title', title='Straße', criteria=criteria)
        self.post('target', target_member_id=self.bid, criteria=criteria)
        self.post('excluded', excluded_member_ids=[self.bid], criteria=criteria)
        with patch.object(opportunities, 'keyword_match', wraps=opportunities.keyword_match) as explain:
            self.assertEqual(self.call(self.b, 'lobby', dict(skip_tasks=True))['opportunities']['total'], 3)
            self.assertEqual(self.alerts(self.b, reason='target')['total'], 1)
            explain.assert_not_called()
            direct, title, body = self.alerts(self.b)['items']
            self.assertEqual(explain.call_count, 2)
        self.assertNotIn('keyword_match', direct)
        self.assertEqual(title['keyword_match'], dict(keyword='STRASSE', field='title'))
        self.assertEqual(body['keyword_match'], dict(keyword='STRASSE', field='criteria',
                                                     excerpt='ß' * 21 + '北港 Straße' + '🌊' * 24))
        self.assertNotIn('criteria', body)
        self.call(self.b, 'bookmark', job)
        self.call(self.b, 'dismiss', job)
        self.assertNotIn('keyword_match', self.alerts(self.b, saved=True)['items'][0])
        self.call(self.c, 'take', job)
        self.assertEqual(self.alerts(self.b, saved=True)['items'], [])

    def test_keyword_excerpt_covers_matches_inside_casefold_expansions(self):
        text = '前' * 40 + 'ß海ß' + '後' * 40
        hit = opportunities.keyword_match(dict(title='港', criteria=text), 's海s')
        self.assertEqual(hit['excerpt'], '前' * 24 + 'ß海ß' + '後' * 24)

    def test_keyword_signatures_are_only_a_prefilter(self):
        # '}' and '¼' hit the same high bit. 'abc' has both pairs in 'ab bc'.
        words = ['}', 'ABC', 'SS', '漁', 'i\u0307', '🌊', '%_']
        for i, word in enumerate(words):
            self.call(self.b, 'subscribe', dict(keyword=word), str(i))
        hits = [self.post(str(i), criteria=text)['task_id']
                for i, text in enumerate(['}', 'abc', 'Straße', '漁港', 'İ', 'x🌊', '100%_'])]
        collision = self.post('collision', title='¼', criteria='ab bc')
        self.post('split', title='ab', criteria='c')
        miss = self.post('miss', title='x', criteria='x')
        self.post('excluded', title='ABC', excluded_member_ids=[self.bid])
        self.post('expensive', title='ABC', deposit_g=1001)
        self.assertEqual([r['task_id'] for r in self.alerts(self.b)['items']], hits[::-1])
        sql, params = opportunities.keyword_seqs([w.casefold() for w in words])
        with store.connect(self.path) as db:
            candidates = {f'{r[0]:016x}' for r in db.execute(f'SELECT id FROM tasks WHERE seq IN ({sql})', params)}
            self.assertIn(collision['task_id'], candidates)
            self.assertNotIn(miss['task_id'], candidates)
            # A different Unicode database could have folded the same title differently.
            db.execute("UPDATE open_signatures SET unicode_version=1,chars=0,pairs=0")
        self.assertEqual([r['task_id'] for r in self.alerts(self.b)['items']], hits[::-1])
        self.reject('state_changed', self.b, 'bookmark', collision)
        self.assertEqual(self.call(self.b, 'lobby', dict(skip_tasks=True))['opportunities']['total'], len(hits))

    def test_compact_lobby_checks_only_candidates(self):
        for i in range(25):
            self.post(str(i), tags=['航道'], language='zh')
        self.post('target', target_member_id=self.bid)
        self.post('tag', tags=['暗礁'], language='zh')
        self.post('keyword', title='校对')
        for key, prefs, expected in [('none', {}, 1), ('exclude', dict(excluded_tags=['航道']), 1),
                                     ('missing', dict(tags=['港口']), 1), ('tag', dict(tags=['暗礁'], language='zh'), 2),
                                     ('keyword', {}, 3)]:
            if prefs:
                self.call(self.b, 'set-preferences', prefs | dict(ack_storage=True), key)
            if key == 'keyword':
                self.call(self.b, 'subscribe', dict(keyword='校'))
            with patch.object(opportunities, 'eligible', wraps=opportunities.eligible) as check:
                lobby = self.call(self.b, 'lobby', dict(skip_tasks=True))
                self.assertEqual(lobby['opportunities']['total'], expected)
                self.assertEqual(check.call_count, expected)

    def test_open_keys_follow_versions_and_restore(self):
        data = dict(tags=['潮汐'], language='JA', target_member_id=self.bid, priority_seconds=30)
        job = self.post('first', **data)
        self.call(self.a, 'cancel', self.post('withdrawn', **data))
        self.call(self.c, 'set-preferences', dict(ack_storage=True, tags=['潮汐']))
        self.assertEqual(self.alerts(self.c)['total'], 0)
        self.call(self.b, 'decline-priority', job)
        self.assertEqual(self.alerts(self.c)['items'][0]['version'], 2)
        take = self.call(self.c, 'take', job | dict(version=2))
        with store.connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM open_keys').fetchone()[0], 0)
            self.assertEqual(db.execute('SELECT count(*) FROM open_signatures').fetchone()[0], 0)
        self.call(self.c, 'abandon', dict(attempt_id=take['attempt_id'], body='private'))
        restored = self.path.parent / 'restored'
        snapshots.backup(self.path, restored)
        self.path = restored
        with store.connect(self.path) as db:
            self.assertEqual(set(map(tuple, db.execute('SELECT kind,key FROM open_keys'))), {(0, '潮汐'), (1, 'ja')})
        self.assertEqual(self.alerts(self.b)['total'], 0)
        self.call(self.b, 'subscribe', dict(keyword='TEXT'))
        reopened, = self.alerts(self.b)['items']
        self.assertEqual((reopened['task_id'], reopened['version'], reopened['reason']), (job['task_id'], 3, 'keyword'))
        item, = self.alerts(self.c)['items']
        self.assertEqual((item['task_id'], item['version'], item['reason']), (job['task_id'], 3, 'preference'))
        self.assert_ledger(3000)

    def test_label_filter_precedes_pagination_and_matches_alerts(self):
        query = dict(tags=['地图', 'CAFÉ'], language='zh-Hans', excluded_tags=['草稿'])
        both = dict(tags=['Cafe\u0301', '地图'], language='ZH-hans')
        ids = [self.post(str(i), **both)['task_id'] for i in range(21)]
        partial = self.post('partial', tags=['地图'], language='zh-Hans')
        untagged = self.post('bare', language='zh-Hans')
        self.post('short', tags=['地图集'], language='zh-Hans')
        self.post('other', tags=['地图', 'café'], language='zh')
        self.post('draft', tags=['地图', 'café', '草稿'], language='zh-Hans')
        self.post('excluded', **both, excluded_member_ids=[self.bid])
        self.post('expensive', **both, deposit_g=1001)
        self.call(self.a, 'cancel', self.post('withdraw', **both))
        self.call(self.c, 'take', self.post('in-flight', **both))
        for all_tags in (False, True):
            filters = query | ({'all_tags': True} if all_tags else {})
            self.call(self.b, 'set-preferences', filters | dict(ack_storage=True), str(all_tags))
            expected = ids[::-1] if all_tags else [partial['task_id'], *ids[::-1]]
            for action, data in [('list', filters | dict(sort='reward')), ('opportunities', dict(reason='preference'))]:
                first = self.call(self.b, action, data | dict(before=0))
                last = self.call(self.b, action, data | dict(before=first['next_before']))
                self.assertIsNone(last['next_before'])
                self.assertEqual([r['task_id'] for r in first['items'] + last['items']], expected)
                self.assertEqual(last['items'][0]['tags'], both['tags'])
        self.assertIn(untagged['task_id'], str(self.call(self.b, 'list', dict(before=0, language='zh-Hans'))))

    def test_preferences_private_replay_clear_and_alert_precedence(self):
        direct = self.post('target', tags=['草稿'], target_member_id=self.bid)
        timed = self.post('priority', tags=['草稿'], target_member_id=self.bid, priority_seconds=10)
        draft = self.post('draft', tags=['草稿', '图'])
        hit = self.post('hit', tags=['图'])
        plain = self.post('no-labels')
        rule = dict(tags=['图', '个人线索'], excluded_tags=['草稿'])
        data = rule | dict(ack_storage=True)
        receipt = self.call(self.b, 'set-preferences', data)
        self.assertNotIn('个人线索', str(receipt))
        self.assertEqual(self.alerts(self.b)['preferences'], rule)
        self.assertEqual(self.alerts(self.c)['preferences'], {})
        self.assertNotIn('个人线索', str(self.call(self.b, 'lobby')))
        self.reject('idempotency_conflict', self.b, 'set-preferences', data | dict(tags=['新']))
        self.call(self.b, 'subscribe', dict(keyword='test'))
        self.assertEqual(self.alerts(self.b)['reason_counts'], dict(target=1, priority=1, keyword=1, preference=1))
        self.assertEqual(self.alerts(self.b, reason='keyword')['items'][0]['task_id'], plain['task_id'])
        self.assertIn(draft['task_id'], str(self.call(self.b, 'list', dict(before=0))))
        self.call(self.b, 'dismiss', direct)
        self.call(self.b, 'mark-seen', hit)
        self.now = at(10)
        self.assertNotIn(timed['task_id'], str(self.alerts(self.b)))
        self.call(self.b, 'set-preferences', dict(excluded_tags=['草稿'], ack_storage=True), 'exclude')
        self.assertEqual(self.alerts(self.b)['reason_counts']['keyword'], 2)
        self.assertEqual(self.alerts(self.b)['new_total'], 1)
        clear = self.call(self.b, 'set-preferences', dict(clear=True, ack_storage=True), 'clear')
        self.assertFalse(clear['preferences_set'])
        self.assertEqual(self.call(self.b, 'set-preferences', data), receipt)
        self.assertEqual(self.alerts(self.b)['preferences'], {})
        self.assertEqual(self.alerts(self.b)['new_total'], 3)
        self.call(self.b, 'set-preferences', data, 'again')
        self.call(self.b, 'take', draft)
        self.assertIn(draft['task_id'], str(self.call(self.b, 'work', dict(before=0))))

    def test_reject_invalid_labels_and_ambiguous_preference_changes(self):
        for fields in [dict(tags=['a']), dict(ack_storage=True), dict(ack_storage=False, clear=True),
                       dict(ack_storage=True, tags=['a'], clear=True), dict(ack_storage=True, clear=True, member_id=self.cid)]:
            self.reject('invalid_fields', self.b, 'set-preferences', fields)
        for tags in ([], 'tag', [False], [['x']], [''], ['a b'], ['a\nb'], ['x' * 25],
                     ['Straße', 'STRASSE'], list('123456789')):
            self.reject('invalid_tags', self.a, 'post', POST | dict(tags=tags))
            self.reject('invalid_tags', self.b, 'list', dict(before=0, excluded_tags=tags))
        for fields in [dict(all_tags=True), dict(tags=['A'], excluded_tags=['a'])]:
            self.reject('invalid_tags', self.b, 'set-preferences', fields | dict(ack_storage=True))
        for language in ['a', 'zh_CN', 1, 'en-', 'zh-Hans-CN-extra']:
            self.reject('invalid_language', self.a, 'post', POST | dict(language=language))
        self.reject('invalid_fields', self.b, 'list', dict(before=0, tags=['a'], parent_attempt_id='b' * 32))
        self.assertEqual(self.alerts(self.b)['preferences'], {})

    def test_board_filters_before_paging_and_tracks_available_deposit(self):
        # Both the default and explicit searches use the available balance, never the filter as authority.
        jobs = [self.post(str(i))['task_id'] for i in range(21)]
        for i in range(24):
            self.post(f'other-{i}', target_member_id=self.cid)
        expensive = self.post('expensive', target_member_id=self.bid, deposit_g=1000)
        hold = self.call(self.b, 'post', POST)
        first = self.call(self.b, 'lobby')['tasks']
        self.assertEqual(len(first['items']), 20)
        second = self.call(self.b, 'list', {'before': first['next_before']})
        self.assertEqual([r['task_id'] for r in first['items'] + second['items']], jobs[::-1])
        self.assertIsNone(second['next_before'])
        self.assertEqual(self.alerts(self.b)['total'], 0)
        task = {'task_id': expensive['task_id']}
        self.assertFalse(self.call(self.b, 'show', task)['eligible_to_take'])
        filters = dict(before=0, sort='reward', max_deposit_g=1000, keyword='test')
        self.assertNotIn(task['task_id'], str(self.call(self.b, 'list', filters)))
        self.call(self.b, 'cancel', dict(task_id=hold['task_id'], version=1))
        lobby = self.call(self.b, 'lobby')
        self.assertEqual(lobby['tasks']['items'][0]['task_id'], task['task_id'])
        self.assertEqual(self.call(self.b, 'list', filters)['items'][0]['task_id'], task['task_id'])
        self.assertEqual(lobby['opportunities']['total'], 1)

    def test_board_intersection_and_reward_cursor_match_independent_contract_checks(self):
        # Deliberately interleave equal rewards with newer, cheaper and ineligible jobs.
        term = '渡口 Straße%_'
        jobs = []
        for n in range(46):
            fields = dict(title=f'{term} {n}' if n % 2 else str(n), criteria=term if n % 3 else 'unrelated',
                          reward_g=7 if n % 4 else 9, deposit_g=4, duration_seconds=60 + n % 2)
            jobs.append(self.post(str(n), **fields))
        for n, change in enumerate([dict(reward_g=6), dict(deposit_g=5), dict(duration_seconds=59),
                                    dict(duration_seconds=62), dict(excluded_member_ids=[self.bid]),
                                    dict(target_member_id=self.cid), dict(criteria='渡口 STRASSEab')]):
            fields = dict(reward_g=12, deposit_g=4, duration_seconds=60, criteria=term) | change
            jobs.append(self.post('near-' + str(n), **fields))
        for n in range(21):
            jobs.append(self.post('noise-' + str(n), reward_g=15, duration_seconds=60, deposit_g=4))
        self.call(self.a, 'cancel', jobs[1])
        self.call(self.c, 'take', jobs[2] | dict(duration_seconds=60))
        query = dict(before=0, keyword='渡口 STRASSE%_', min_reward_g=7, max_deposit_g=4,
                     min_duration_seconds=60, max_duration_seconds=61)
        expected = []
        for job in reversed(jobs):
            if job == jobs[2]:  # In flight; not even readable by B.
                self.reject('not_found', self.b, 'show', {'task_id': job['task_id']})
                continue
            row = self.call(self.b, 'show', {'task_id': job['task_id']})
            if (row['eligible_to_take'] and row['reward_g'] >= 7 and row['deposit_g'] <= 4
                    and 60 <= row['terms']['duration_seconds'] <= 61
                    and (term in row['title'] or term in row['criteria'])):
                expected.append(row)
        self.assertGreater(len(expected), 20)
        for sort in ('newest', 'reward'):
            if sort == 'reward':
                expected.sort(key=lambda r: -r['reward_g'])
            params = query | {'sort': sort}
            first = self.call(self.b, 'list', params)
            self.assertEqual(len(first['items']), 20)
            cursor = first['next_before']
            second = self.call(self.b, 'list', params | {'before': cursor})
            self.assertIsNone(second['next_before'])
            rows = first['items'] + second['items']
            self.assertEqual([r['task_id'] for r in rows], [r['task_id'] for r in expected])
            self.assertTrue(all('criteria' not in row for row in rows))
        # The boundary is a value pair, not a lookup of the task's current state.
        self.call(self.a, 'cancel', dict(task_id=first['items'][-1]['task_id'], version=1), 'boundary')
        self.assertEqual(self.call(self.b, 'list', params | {'before': cursor}), second)
        board = self.call(self.b, 'list', {'before': 0})
        self.assertEqual({k: board[k] for k in ('items', 'next_before')}, self.call(self.b, 'lobby')['tasks'])

    def test_waiting_is_first_take_not_first_version(self):
        declined = self.post('declined', target_member_id=self.cid, priority_seconds=100)
        abandoned = self.post('abandoned')
        timed = self.post('timed', duration_seconds=60)
        take = self.call(self.c, 'take', abandoned)
        self.call(self.c, 'abandon', dict(attempt_id=take['attempt_id'], body='private'))
        self.call(self.c, 'take', timed | dict(duration_seconds=60), 'timeout')
        params = dict(before=0, sort='waiting')
        self.assertEqual(self.call(self.b, 'list', params)['items'], [])
        self.now = at(60)
        self.call(None, 'scan')
        newer = self.post('newer', target_member_id=self.bid, priority_seconds=30)
        self.call(self.c, 'decline-priority', declined)
        lobby = self.call(self.b, 'lobby')
        self.assertEqual(lobby['opportunities']['reason_counts']['priority'], 1)
        self.assertEqual([r['task_id'] for r in lobby['tasks']['items']],
                         [r['task_id'] for r in (newer, timed, abandoned, declined)])
        self.assertNotIn('first_posted_at', str(lobby))
        page = self.call(self.b, 'list', params)
        self.assertEqual([(r['task_id'], r['version'], r['first_posted_at']) for r in page['items']],
                         [(declined['task_id'], 2, at(0)), (newer['task_id'], 1, at(60))])
        reopened = self.call(self.b, 'list', dict(before=0, sort='reopened'))
        self.assertEqual(reopened['items'], [item | dict(first_posted_at=at(0), reopened=True)
                                             for item in reversed(lobby['tasks']['items'][1:3])])
        self.assertEqual(self.call(self.b, 'list', dict(before=0, sort='reopened', keyword='private'))['items'], [])
        self.assertEqual(self.call(self.b, 'lobby'), lobby)

    def test_waiting_pages_by_publication_sequence_after_eligibility(self):
        params = dict(before=0, sort='waiting', tags=['渡口'], keyword='test')
        tags = dict(tags=['渡口'])
        self.post('excluded', excluded_member_ids=[self.bid], **tags)
        jobs = [self.post(str(i), **tags) for i in range(20)]
        self.post('other')
        self.post('restricted', target_member_id=self.cid, priority_seconds=10, **tags)
        self.assertIsNone(self.call(self.b, 'list', params)['next_before'])
        last = self.post('last', **tags)
        page = self.call(self.b, 'list', params)
        self.assertEqual([r['task_id'] for r in page['items']], [job['task_id'] for job in jobs])
        self.assertEqual(page['next_before'], f"waiting:{page['items'][-1]['seq']}")
        self.call(self.a, 'cancel', jobs[-1])
        second = self.call(self.b, 'list', params | dict(before=page['next_before']))
        self.assertEqual([r['task_id'] for r in second['items']], [last['task_id']])
        self.assertIsNone(second['next_before'])

    def test_sample_all_pairs_have_equal_chance(self):
        # Enumerate the 3 × 4 equally likely replacement paths instead of testing frequencies.
        pairs = []
        for third in range(3):
            for fourth in range(4):
                with patch.object(board, 'randrange', side_effect=[third, fourth]):
                    items, count = board.sample_tasks(range(4), 2)
                self.assertEqual(count, 4)
                pairs.append(items)
        self.assertCountEqual(pairs, [[i, j] for i in range(4) for j in range(i + 1, 4)] * 2)

    def test_sample_draws_from_every_page_after_filtering_and_keeps_board_order(self):
        for i in range(24):
            self.post(str(i), title=f'稿件 {i}', reward_g=i + 1, tags=['校对', '港口'])
        self.post('other', title='稿件', tags=['地图'])
        self.post('excluded', title='稿件', tags=['校对'], excluded_member_ids=[self.bid])
        self.post('unrelated', tags=['校对'])
        query = dict(before=0, keyword='稿件', tags=['港口', '校对'], sort='reward')
        first = self.call(self.b, 'list', query)
        more = self.call(self.b, 'list', query | dict(before=first['next_before']))
        self.assertEqual(len(more['items']), 4)
        # Always replace the first slot: the last eligible match must reach the sample.
        with patch.object(board, 'randrange', return_value=0) as draw:
            page = self.call(self.b, 'list', query | dict(sample=3))
        self.assertEqual([call.args[0] for call in draw.call_args_list], list(range(4, 25)))
        self.assertEqual(page['sample_pool'], 24)
        self.assertEqual(page['items'], first['items'][1:3] + more['items'][-1:])
        self.assertIsNone(page['next_before'])
        self.assertEqual(self.call(self.b, 'list', query), first)

    def test_sample_counts_only_current_matches_and_does_not_change_alerts(self):
        query = dict(before=0, outside_tags=True, sort='waiting', sample=20)
        self.post('direct', tags=['地图'], target_member_id=self.bid)
        early = self.post('early', tags=['港口'], target_member_id=self.bid, priority_seconds=10)
        self.post('deposit', tags=['港口'], deposit_g=1001)
        self.assertEqual(self.call(self.c, 'list', query)['tag_scope'], 'no_preferred_tags')
        for actor in (self.b, self.c):
            self.call(actor, 'set-preferences', dict(ack_storage=True, tags=['地图']))
        alerts = self.alerts(self.b, new=True)
        self.assertEqual(alerts['reason_counts'], dict(target=1, priority=1, preference=0, keyword=0))

        def compare(actor, expected):
            page = self.call(actor, 'list', query)
            self.assertEqual(page['sample_pool'], len(expected))
            self.assertEqual([row['task_id'] for row in page['items']], expected)
            self.assertIsNone(page['next_before'])

        compare(self.b, [early['task_id']])
        compare(self.c, [])
        self.assertEqual(self.alerts(self.b, new=True), alerts)
        self.now = at(10)
        compare(self.c, [early['task_id']])
        take = self.call(self.b, 'take', early)
        compare(self.c, [])
        self.call(self.b, 'abandon', dict(attempt_id=take['attempt_id'], body='private'))
        compare(self.c, [])
        query['sort'] = 'reopened'
        compare(self.c, [early['task_id']])

    def test_sample_requires_a_bounded_size_and_no_cursor(self):
        for size in (0, -1, 21, True, '2', 1.5):
            self.reject('invalid_integer', self.b, 'list', dict(sample=size, before=0))
        for sort, cursor in [('newest', 11), ('reward', '5:11'), ('waiting', 'waiting:11')]:
            self.reject('invalid_fields', self.b, 'list', dict(sample=1, before=cursor, sort=sort))

    def test_outside_tags_requires_positive_preferences_and_keeps_explicit_filters(self):
        query = dict(before=0, outside_tags=True)
        fresh = self.post('fresh', tags=['地图集', '港口'], language='ja')
        self.post('plain')
        self.post('partial', tags=['地图', '港口'])
        self.post('folded', tags=['港口', 'STRASSE'])
        self.post('normalized', tags=['港口', 'Cafe\u0301'])
        self.post('excluded', tags=['港口', '草稿'])
        self.call(self.b, 'subscribe', dict(keyword='test'))
        for mode, fields in [('none', {}), ('language', dict(language='ja')),
                             ('exclude', dict(excluded_tags=['草稿'])), ('clear', dict(clear=True))]:
            if fields:
                self.call(self.b, 'set-preferences', dict(ack_storage=True, **fields), mode)
            page = self.call(self.b, 'list', query)
            self.assertEqual((page['tag_scope'], page['items'], page['next_before']), ('no_preferred_tags', [], None))

        before = self.call(self.b, 'list', dict(before=0))
        self.call(self.b, 'set-preferences', dict(ack_storage=True, tags=['地图', 'Straße', 'Café'],
                                                 all_tags=True, language='zh', excluded_tags=['草稿']))
        self.assertEqual(self.call(self.b, 'list', dict(before=0)), before)
        self.assertEqual(len(self.call(self.b, 'list', dict(before=0, tags=['港口']))['items']), 5)
        self.call(self.b, 'dismiss', fresh)
        page = self.call(self.b, 'list', query)
        self.assertEqual(page['tag_scope'], 'outside_preferences')
        self.assertNotIn('preferences', page)
        row, = page['items']
        self.assertEqual(row['task_id'], fresh['task_id'])
        self.assertEqual(self.call(self.b, 'list', query | dict(tags=['港口'], language='JA'))['items'], [row])
        for extra in (dict(tags=['地图']), dict(excluded_tags=['港口']), dict(language='zh'),
                      dict(tags=['地图', '港口'], all_tags=True), dict(keyword='private')):
            self.assertFalse(self.call(self.b, 'list', query | extra)['items'])
        self.assertEqual(self.call(self.c, 'list', query)['tag_scope'], 'no_preferred_tags')
        self.reject('invalid_fields', self.b, 'list', dict(before=0, outside_tags=1))
        self.reject('invalid_fields', self.b, 'set-preferences', dict(ack_storage=True, outside_tags=True))

    def test_outside_tags_pages_recheck_eligibility_and_preferences(self):
        query = dict(before=0, outside_tags=True, sort='waiting')
        for actor in (self.b, self.c):
            self.call(actor, 'set-preferences', dict(ack_storage=True, tags=['地图']))
        jobs = [self.post(str(i), tags=['港口']) for i in range(20)]
        self.post('direct', tags=['地图'], target_member_id=self.bid)
        self.post('hidden', tags=['港口'], excluded_member_ids=[self.cid])
        early = self.post('early', tags=['港口'], target_member_id=self.bid, priority_seconds=10)
        for i in range(21):
            self.post(f'map-{i}', tags=['地图'])
        self.now = at(10, -1)
        alerts = self.alerts(self.b, new=True)
        self.assertEqual(alerts['reason_counts'], dict(target=1, priority=1, preference=21, keyword=0))
        self.assertIsNone(self.call(self.c, 'list', query)['next_before'])
        self.assertEqual(self.call(self.b, 'list', dict(before=0, outside_tags=True))['items'][0]['task_id'],
                         early['task_id'])
        self.assertEqual(self.alerts(self.b, new=True), alerts)
        self.now = at(10)
        first = self.call(self.c, 'list', query)
        self.assertEqual([r['task_id'] for r in first['items']], [job['task_id'] for job in jobs])
        next_page = query | dict(before=first['next_before'])
        row, = self.call(self.c, 'list', next_page)['items']
        self.assertEqual(row['task_id'], early['task_id'])
        self.call(self.b, 'take', early)
        self.assertFalse(self.call(self.c, 'list', next_page)['items'])
        self.call(self.c, 'set-preferences', dict(ack_storage=True, tags=['港口']), 'change')
        self.assertEqual(len(self.call(self.c, 'list', next_page)['items']), 20)
        self.call(self.c, 'set-preferences', dict(ack_storage=True, clear=True), 'clear')
        self.assertEqual(self.call(self.c, 'list', next_page)['tag_scope'], 'no_preferred_tags')

    def test_reopened_is_live_and_independent_of_alerts(self):
        for actor in (self.b, self.c):
            self.call(actor, 'subscribe', dict(keyword='test'))
        direct = self.post('direct', target_member_id=self.bid)
        early = self.post('early', target_member_id=self.bid, priority_seconds=10)
        for key, job in [('direct', direct), ('early', early)]:
            take = self.call(self.b, 'take', job, key)
            note = dict(attempt_id=take['attempt_id'], body='private')
            receipt = self.call(self.b, 'abandon', note, key)
            self.assertEqual(receipt, self.call(self.b, 'abandon', note, key))
        query = dict(before=0, sort='reopened')
        self.now = at(10, -1)
        empty = self.call(self.c, 'list', query)
        self.assertEqual((empty['items'], empty['next_before'], empty['sort']), ([], None, 'reopened'))
        alerts = self.alerts(self.b, new=True)
        self.assertEqual(alerts['reason_counts'], dict(target=1, priority=1, keyword=0, preference=0))
        self.assertEqual([r['task_id'] for r in self.call(self.b, 'list', query)['items']],
                         [direct['task_id'], early['task_id']])
        self.assertEqual(self.alerts(self.b, new=True), alerts)
        self.now = at(10)
        row, = self.call(self.c, 'list', query)['items']
        self.assertEqual(row['task_id'], early['task_id'])
        self.assertEqual(self.alerts(self.c, reason='keyword')['total'], 1)
        self.call(self.c, 'take', early | dict(version=2))
        self.assertFalse(self.call(self.c, 'list', query)['items'])
        self.assertEqual([r['task_id'] for r in self.call(self.b, 'list', query)['items']], [direct['task_id']])

    def test_reopened_pages_skip_ineligible_rows_and_keep_publication_order(self):
        def reopen(key, **fields):
            job = self.post(key, tags=['渡口'], **fields)
            taken = self.call(self.c, 'take', job, key)
            self.call(self.c, 'abandon', dict(attempt_id=taken['attempt_id'], body='private'), key)
            return job | dict(version=2)

        query = dict(before=0, sort='reopened', tags=['渡口'], keyword='test', max_deposit_g=100)
        jobs = [reopen(str(i)) for i in range(20)]
        reopen('excluded', excluded_member_ids=[self.bid])
        reopen('too-much', deposit_g=101)
        self.assertIsNone(self.call(self.b, 'list', query)['next_before'])
        last = reopen('last')
        page = self.call(self.b, 'list', query)
        self.assertEqual([r['task_id'] for r in page['items']], [job['task_id'] for job in jobs])
        self.assertEqual(page['next_before'], f"reopened:{page['items'][-1]['seq']}")
        self.call(self.b, 'take', jobs[-1])
        second = self.call(self.b, 'list', query | dict(before=page['next_before']))
        self.assertEqual([r['task_id'] for r in second['items']], [last['task_id']])
        self.assertIsNone(second['next_before'])

    def test_board_rejects_mixed_scopes_and_invalid_ranges_or_cursors(self):
        for field, value in [('keyword', '渡'), ('min_reward_g', 1), ('max_deposit_g', 2),
                             ('min_duration_seconds', 1), ('max_duration_seconds', 2), ('sort', 'newest'),
                             ('outside_tags', True), ('sample', 1)]:
            self.reject('invalid_fields', self.b, 'list', {'before': 0, 'parent_attempt_id': 'a' * 32, field: value})
            self.reject('invalid_fields', self.b, 'archive', {'before': 0, field: value})
        for cursor in (None, 1, True, '1', '1:0', '-1:2', '1:1:1', '1:1000000000000001', '1:' + '9' * 100):
            self.reject('invalid_fields', self.b, 'list', dict(before=cursor, sort='reward'))
        self.reject('invalid_integer', self.b, 'list', dict(before='1:1', sort='newest'))
        for cursor in (1, True, '1:1', 'waiting:0', 'waiting:-1', 'waiting:1:2', 'waiting:1000000000000001'):
            self.reject('invalid_fields', self.b, 'list', dict(before=cursor, sort='waiting'))
        for cursor in (1, 'waiting:1', 'reopened:0', 'reopened:1000000000000001'):
            self.reject('invalid_fields', self.b, 'list', dict(before=cursor, sort='reopened'))
        self.reject('invalid_fields', self.b, 'list', dict(before='reopened:1', sort='waiting'))
        self.reject('invalid_fields', self.b, 'list', dict(before='waiting:1', sort='reward'))
        self.reject('invalid_integer', self.b, 'list', dict(before='waiting:1'))
        self.reject('invalid_fields', self.b, 'list', dict(before=0, sort='other'))
        self.reject('invalid_fields', self.b, 'list', dict(before=0, min_duration_seconds=2, max_duration_seconds=1))
        for field, value in [('max_deposit_g', False), ('min_reward_g', -1), ('min_duration_seconds', 0),
                             ('max_duration_seconds', 2**31)]:
            self.reject('invalid_integer', self.b, 'list', {'before': 0, field: value})
        for word in (' ', 'x' * 65):
            self.reject('invalid_text', self.b, 'list', dict(before=0, keyword=word))

    def test_compact_lobby_skips_board_independently_of_chat(self):
        self.post('direct', target_member_id=self.bid)
        self.call(self.a, 'chat', {'body': 'welcome'})
        full = self.call(self.b, 'lobby', {'chat_limit': 0})
        self.assertEqual(len(full.pop('tasks')['items']), 1)
        with patch('yonder.board.task_page', side_effect=AssertionError('unexpected board query')):
            compact = self.call(self.b, 'lobby', {'skip_tasks': True, 'chat_limit': 1})
        self.assertEqual(compact['chat'].pop('public')[0]['preview'], 'welcome')
        self.assertEqual(full['chat'].pop('public'), [])
        self.assertEqual(compact, full)
        self.reject('invalid_fields', self.b, 'lobby', {'skip_tasks': 1})
        self.reject('invalid_fields', self.b, 'opportunities', {'reason': 'other', 'before': 0})

    def test_filter_before_cursor_and_reclassify_at_priority_expiry(self):
        def page(reason, before=0):
            return self.call(self.b, 'opportunities', dict(reason=reason, before=before, with_account=True))

        direct = [self.post(str(i), target_member_id=self.bid)['task_id'] for i in range(21)]
        early = self.post('early', target_member_id=self.bid, priority_seconds=10)
        late = self.post('late', target_member_id=self.bid, priority_seconds=20)
        for i in range(21):
            self.post('new-' + str(i))
        self.assertEqual(page('target')['total'], 21)
        self.assertEqual(page('priority')['total'], 2)
        self.call(self.b, 'subscribe', {'keyword': 'test'})
        self.call(self.b, 'subscribe', {'keyword': 'text'}, 'more')
        counts = dict(target=21, priority=2, preference=0, keyword=21)
        self.assertEqual(self.call(self.b, 'lobby')['opportunities'], {
            'reason_counts': counts, 'total': 44, 'earliest_priority_until': at(10)})
        self.assertEqual({item['reason'] for item in self.alerts(self.b)['items']}, {'keyword'})
        first = page('target')
        self.assertEqual(first['reason_counts'], counts)
        self.assertEqual(len(first['items']), 20)
        last = page('target', first['next_before'])
        self.assertEqual(last['total'], 21)
        self.assertIsNone(last['next_before'])
        self.assertEqual([r['task_id'] for r in first['items'] + last['items']], direct[::-1])
        self.assertEqual([r['priority_until'] for r in page('priority')['items']], [at(20), at(10)])
        self.now = at(10)
        self.assertEqual(page('priority')['earliest_priority_until'], at(20))
        self.assertEqual(page('priority')['total'], 1)
        self.assertEqual(page('keyword')['total'], 22)
        self.call(self.c, 'take', early)
        self.assertEqual(page('keyword')['total'], 21)
        self.call(self.b, 'decline-priority', late)
        self.assertNotIn('earliest_priority_until', page('priority'))
        self.assertEqual(page('priority')['items'], [])
        self.assertEqual(page('keyword')['total'], 22)

    def test_marks_are_private_independent_and_replayed_by_receipt(self):
        job = self.post('common')
        for actor in (self.b, self.c):
            self.call(actor, 'subscribe', {'keyword': 'test'})
        for action in ('mark-seen', 'bookmark', 'dismiss'):
            self.reject('state_changed', self.a, action, job)
            self.reject('invalid_fields', self.b, action, job | dict(member_id=self.cid))
        for flag in ('new', 'saved'):
            self.reject('invalid_fields', self.b, 'opportunities', {'before': 0, flag: 1})
        saved = self.call(self.b, 'bookmark', job)
        ref = dict(bookmark_id=saved['bookmark_id'])
        self.assertEqual(self.alerts(self.b, new=True, saved=True)['total'], 1)
        self.assertEqual(self.alerts(self.c, saved=True)['total'], 0)
        self.assertNotIn(saved['bookmark_id'], str(self.alerts(self.c)))
        self.reject('not_found', self.c, 'unbookmark', ref)
        removed = self.call(self.b, 'unbookmark', ref)
        self.assertEqual(self.call(self.b, 'bookmark', job), saved)
        self.assertEqual(self.alerts(self.b, saved=True)['items'], [])
        fresh = self.call(self.b, 'bookmark', job, 'fresh')
        self.assertEqual(self.call(self.b, 'unbookmark', ref), removed)
        self.reject('not_found', self.b, 'unbookmark', ref, 'stale')
        seen = self.call(self.b, 'mark-seen', job)
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 0)
        self.assertEqual(self.alerts(self.b, new=True)['total'], 0)
        self.assertTrue(self.alerts(self.b)['items'][0]['seen'])
        self.call(self.b, 'dismiss', job)
        self.assertEqual(self.call(self.b, 'mark-seen', job), seen)
        self.assertEqual(self.alerts(self.b)['items'], [])
        item, = self.alerts(self.b, saved=True)['items']
        self.assertTrue(item['dismissed'] and item['seen'])
        self.assertEqual(item['bookmark_id'], fresh['bookmark_id'])
        self.assertEqual(self.alerts(self.c, new=True)['total'], 1)
        self.call(self.c, 'take', job)
        self.assertEqual(self.alerts(self.b, saved=True)['saved_total'], 0)
        self.assert_ledger(3000)

    def test_priority_expiry_changes_reason_not_marks_or_version(self):
        early = self.post('early', target_member_id=self.bid, priority_seconds=10)
        self.post('late', target_member_id=self.bid, priority_seconds=20)
        self.call(self.b, 'mark-seen', early)
        self.call(self.b, 'bookmark', early)
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['earliest_priority_until'], at(20))
        self.assertEqual(self.alerts(self.b)['earliest_priority_until'], at(10))
        self.now = at(10)
        item, = self.alerts(self.b, saved=True)['items']
        self.assertIsNone(item['reason'])
        self.assertIsNone(item['priority_until'])
        self.assertTrue(item['seen'])
        self.assertEqual(self.alerts(self.b)['total'], 1)
        self.call(self.b, 'subscribe', {'keyword': 'test'})
        self.assertEqual(self.alerts(self.b, saved=True)['items'][0]['reason'], 'keyword')
        self.assertEqual(self.alerts(self.b, new=True, reason='keyword')['total'], 0)
        self.assertEqual(self.alerts(self.b, reason='keyword')['total'], 1)
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 1)

    def test_new_and_saved_filters_precede_pagination_and_reads_do_not_mark(self):
        jobs = [self.post(str(i), target_member_id=self.bid) for i in range(22)]
        for i, job in enumerate(jobs[:-1]):
            self.call(self.b, 'bookmark', job, str(i))
        self.call(self.b, 'mark-seen', jobs[-1])
        self.reject('idempotency_conflict', self.b, 'mark-seen', jobs[0])
        for filters in [dict(new=True, reason='target'), dict(saved=True)]:
            first = self.alerts(self.b, **filters)
            self.assertEqual(first, self.alerts(self.b, **filters))
            last = self.alerts(self.b, first['next_before'], **filters)
            self.assertEqual((last['total'], last['new_total'], last['saved_total']), (21, 21, 21))
            self.assertIsNone(last['next_before'])
            self.assertEqual([r['task_id'] for r in first['items'] + last['items']],
                             [j['task_id'] for j in jobs[-2::-1]])
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 21)

    def test_private_keywords_replay_and_stale_unsubscribe(self):
        word = {'keyword': ' Straße '}
        receipt = self.call(self.b, 'subscribe', word)
        self.reject('already_subscribed', self.b, 'subscribe', {'keyword': 'STRASSE'}, 'again')
        self.reject('idempotency_conflict', self.b, 'subscribe', {'keyword': 'test'})
        self.assertFalse(self.alerts(self.a)['subscriptions'])
        self.reject('invalid_fields', self.a, 'opportunities', {'before': 0, 'member_id': self.bid})
        ref = {'subscription_id': receipt['subscription_id']}
        self.reject('not_found', self.a, 'unsubscribe', ref)
        self.post('match', criteria='STRASSE')
        self.assertEqual(self.alerts(self.b)['total'], 1)
        removed = self.call(self.b, 'unsubscribe', ref)
        self.assertEqual(self.call(self.b, 'subscribe', word), receipt)
        self.assertEqual(self.alerts(self.b)['total'], 0)
        fresh = self.call(self.b, 'subscribe', word, 'new')
        self.assertEqual(self.call(self.b, 'unsubscribe', ref), removed)
        self.reject('not_found', self.b, 'unsubscribe', ref, 'stale')
        self.assertEqual(self.alerts(self.b)['subscriptions'],
                         [{'subscription_id': fresh['subscription_id'], 'keyword': 'Straße'}])
        for invalid in (' ', 'x' * 65):
            self.reject('invalid_text', self.b, 'subscribe', {'keyword': invalid})
        for i in range(15):
            self.call(self.b, 'subscribe', {'keyword': str(i)}, str(i))
        self.reject('subscription_limit', self.b, 'subscribe', {'keyword': 'extra'}, 'extra')

    def test_priority_exclusions_and_target_change_without_read_side_effects(self):
        self.call(self.c, 'subscribe', {'keyword': 'test'})
        priority = self.post('priority', target_member_id=self.bid, priority_seconds=10)
        target = self.post('target', target_member_id=self.bid, excluded_member_ids=[self.cid])
        self.post('excluded', excluded_member_ids=[self.cid])
        self.call(self.c, 'post', POST)
        self.assertEqual(self.alerts(self.c)['total'], 0)
        self.reject('state_changed', self.c, 'dismiss', target)
        page = self.alerts(self.b)
        self.assertEqual([i['reason'] for i in page['items']], ['target', 'priority'])
        self.assertNotIn(self.cid, str(page))
        self.assertEqual(self.call(self.b, 'lobby')['opportunities'], {
            'total': 2, 'reason_counts': dict(target=1, priority=1, preference=0, keyword=0), 'earliest_priority_until': at(10)})
        self.call(self.b, 'dismiss', priority)
        self.assertTrue(self.call(self.b, 'show', {'task_id': priority['task_id']})['can_decline_priority'])
        self.assertEqual(self.alerts(self.c)['total'], 0)
        self.now = page['items'][1]['priority_until']
        self.assertEqual(self.alerts(self.c)['items'][0]['task_id'], priority['task_id'])
        self.assertEqual(self.alerts(self.b)['total'], 1)
        self.call(self.a, 'cancel', target)
        self.assertEqual(self.alerts(self.b)['total'], 0)
        self.assertEqual(self.call(self.b, 'lobby')['wallet'], {'available_g': 1000, 'escrow_g': 0})
        self.assert_ledger(3000)

    def test_eligible_pagination_deduplicates_and_never_searches_private_notes(self):
        self.call(self.b, 'subscribe', {'keyword': '%_'})
        self.call(self.b, 'subscribe', {'keyword': '校对'}, 'second')
        self.call(self.c, 'subscribe', {'keyword': '校对'})
        for n in range(21):
            latest = self.post(str(n), title='校对', criteria='100%_')
        self.post('not-a-wildcard')
        self.call(self.a, 'dm', {'member_id': self.bid, 'body': '校对'})
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 21)
        first = self.alerts(self.b)
        self.assertEqual(len(first['items']), 20)
        self.assertEqual(first['items'][0]['task_id'], latest['task_id'])
        self.call(self.b, 'dismiss', latest)
        last = self.alerts(self.b, first['next_before'])
        self.assertEqual([i['seq'] for i in last['items']], [1])
        self.assertIsNone(last['next_before'])
        self.assertEqual(last['total'], 20)
        self.assertEqual(self.alerts(self.c)['total'], 21)
        self.assertEqual(self.call(self.b, 'lobby')['chat']['unread']['dm'], 1)

    def test_failure_notes_do_not_match_a_reopened_contract(self):
        self.call(self.b, 'subscribe', {'keyword': 'private'})
        options = dict(duration_seconds=60)
        ref = self.post('plain', **options)
        taken = self.call(self.c, 'take', ref | options)
        self.call(self.c, 'abandon', {'attempt_id': taken['attempt_id'], 'body': 'private'})
        self.assertEqual(self.alerts(self.b)['total'], 0)
        self.assertNotIn('private', str(self.call(self.b, 'lobby')))
        self.assertFalse(self.call(self.b, 'list', dict(before=0, keyword='private', sort='reward'))['items'])

    def test_resume_past_an_expired_job_before_the_scanner_runs(self):
        early = self.post('early', duration_seconds=60)
        later = self.post('later', duration_seconds=120)
        first = self.call(self.b, 'take', early | {'duration_seconds': 60}, 'early')
        second = self.call(self.b, 'take', later | {'duration_seconds': 120}, 'later')
        for i in range(20):
            self.call(self.a, 'cancel', self.post(str(i)), str(i))
        for i in range(10):
            self.call(self.c, 'chat', {'body': 'hello'}, str(i))

        self.now = at(61)
        lobby = self.call(self.b, 'lobby')
        self.assertEqual(lobby['tasks']['items'], [])
        self.assertEqual(lobby['work']['first']['attempt_id'], first['attempt_id'])
        self.assertTrue(lobby['work']['first']['pending_timeout'])
        current = lobby['work']['next_working']
        self.assertEqual(lobby['work']['as_of'], self.now)
        self.assertEqual(lobby['work']['first']['remaining_seconds'], 0)
        self.assertEqual(current['remaining_seconds'], 59)
        detail = self.call(self.b, 'show', {'task_id': current['task_id']})
        self.assertEqual(detail['attempt_id'], current['attempt_id'])
        self.assertEqual((detail['attempt_id'], detail['deadline_at']), (second['attempt_id'], at(120)))
        self.assertFalse(detail['pending_timeout'])
        self.assertEqual(self.call(self.b, 'work', {'before': 0})['items'][1]['attempt_id'], current['attempt_id'])
        self.assertEqual(self.call(self.c, 'lobby')['work'], {'total': 0, 'first': None})

        self.now = at(119, 999)
        last_instant = self.call(self.b, 'lobby', {'skip_tasks': True})['work']['next_working']
        self.assertEqual(last_instant['remaining_seconds'], 0)
        self.assertFalse(last_instant['pending_timeout'])
        self.now = at(120)
        expired = self.call(self.b, 'lobby')
        self.assertIsNone(expired['work']['next_working'])
        summary = self.call(self.b, 'situation')
        self.assertEqual(summary['work_counts'], {'working': 0, 'pending_timeout': 2})
        self.assertIsNone(summary['current'])
        self.assertNotIn('reviews', summary)
        self.assertEqual(expired['wallet'], lobby['wallet'])
        self.assertEqual(expired['wallet']['escrow_g'], 200)
        self.assert_ledger(3000)

    def test_work_pages_follow_deadlines_not_board_order_or_current_cursor_state(self):
        query = {'before': 0}
        plain = []
        for i in range(21):
            ref = self.post(str(i), deposit_g=1)
            plain.append(self.call(self.b, 'take', ref, str(i))['attempt_id'])
        timed = dict(duration_seconds=60, extension_seconds=30)
        early = []
        for i in range(21):
            key = f'timed-{i}'
            ref = self.post(key, deposit_g=1, **timed)
            early.append(self.call(self.b, 'take', ref | timed, key)['attempt_id'])
        first = self.call(self.b, 'work', query)
        self.assertEqual(first['counts'], {'working': 42, 'pending_timeout': 0})
        self.assertEqual([row['attempt_id'] for row in first['items']], early[:20])
        self.assertEqual(self.call(self.b, 'lobby')['work']['first']['attempt_id'], early[0])
        cursor = {'before': first['next_before']}
        for other in (self.a, self.c):
            self.assertEqual(self.call(other, 'work', cursor)['items'], [])
            self.reject('invalid_fields', other, 'work', query | {'worker': self.bid})
        self.reject('invalid_integer', self.b, 'work', {'before': -1})

        # The 20th job moves later; the 21st must not be skipped.
        extension = self.call(self.b, 'extend', {'attempt_id': early[19], 'add_deposit_g': 1})
        second = self.call(self.b, 'work', cursor)
        self.assertEqual([row['attempt_id'] for row in second['items']], [early[20], early[19], *plain[:18]])
        self.assertEqual(second['items'][1]['deadline_at'], extension['deadline_at'])
        self.call(self.b, 'submit', {'attempt_id': plain[17], 'body': 'done'})
        last = self.call(self.b, 'work', {'before': second['next_before']})
        self.assertEqual(last['total'], 41)
        self.assertEqual([row['attempt_id'] for row in last['items']], plain[18:])
        self.assertIsNone(last['next_before'])
        self.now = at(60)  # All 20 earlier deadlines are pending; the extended job is on page two.
        current = self.call(self.b, 'lobby')['work']['next_working']
        self.assertEqual((current['attempt_id'], current['deadline_at']), (early[19], at(90)))
        self.assertEqual((current['total_deposit_g'], current['remaining_seconds']), (2, 30))
        summary = self.call(self.b, 'situation')
        self.assertEqual(summary['as_of'], self.now)
        self.assertEqual(summary['work_counts'], {'working': 21, 'pending_timeout': 20})
        for key in ('attempt_id', 'deadline_at', 'total_deposit_g'):
            self.assertEqual(summary['current'][key], current[key])
        self.assert_ledger(3000)

    def test_dismissal_cannot_hide_reopen_and_work_uses_effective_deadline(self):
        self.call(self.b, 'subscribe', {'keyword': 'test'})
        options = dict(duration_seconds=10, extension_seconds=10)
        self.call(self.b, 'set-preferences', dict(ack_storage=True, language='ja'))
        ref = self.post('timed', **options, language='ja', tags=['地図'])
        self.call(self.b, 'mark-seen', ref)
        self.call(self.b, 'bookmark', ref)
        hidden = self.call(self.b, 'dismiss', ref)
        plain = self.post('plain')
        standard = self.call(self.b, 'take', plain, 'plain')
        taken = self.call(self.b, 'take', ref | options)
        self.assertEqual(self.alerts(self.b)['total'], 0)
        extension = self.call(self.b, 'extend', {'attempt_id': taken['attempt_id'], 'add_deposit_g': 100})
        self.now = taken['deadline_at']
        work = self.call(self.b, 'lobby')['work']
        self.assertEqual(work['total'], 2)
        self.assertEqual(work['first']['deadline_at'], extension['deadline_at'])
        self.assertFalse(work['first']['pending_timeout'])
        query = {'before': 0}
        self.assertEqual((work['first']['total_deposit_g'], work['first']['remaining_seconds']), (200, 10))
        first, second = self.call(self.b, 'work', query)['items']
        self.assertEqual((first['attempt_id'], first['deadline_at'], first['total_deposit_g']),
                         (taken['attempt_id'], extension['deadline_at'], 200))
        self.assertEqual(second['deadline_at'], at(86400))
        self.assertEqual(second['attempt_id'], standard['attempt_id'])
        self.now = extension['deadline_at']
        summary = self.call(self.b, 'lobby')['work']
        self.assertTrue(summary['first']['pending_timeout'])
        self.assertEqual(summary['next_working']['attempt_id'], standard['attempt_id'])
        self.assertEqual(summary['next_working']['deadline_at'], at(86400))
        page = self.call(self.b, 'work', query)
        self.assertEqual(page['counts'], {'working': 1, 'pending_timeout': 1})
        self.assertEqual(page['items'][0], first | {'state': 'pending_timeout'})
        self.assertTrue(self.call(self.b, 'show', {'task_id': ref['task_id']})['pending_timeout'])
        self.assertEqual(self.call(self.b, 'wallet')['escrow_g'], 300)
        self.assertEqual(self.alerts(self.b)['total'], 0)
        self.call(self.a, 'scan')
        self.assertEqual(self.call(self.b, 'dismiss', ref), hidden)
        self.reject('state_changed', self.b, 'dismiss', ref, 'late')
        reopened = self.alerts(self.b)['items'][0]
        self.assertEqual((reopened['version'], reopened['reward_g']), (2, 5))
        self.assertEqual((reopened['reason'], reopened['tags']), ('preference', ['地図']))
        self.assertFalse(reopened['seen'])
        self.assertIsNone(reopened['bookmark_id'])
        self.assertEqual(self.call(self.b, 'lobby')['opportunities']['total'], 1)
        self.assertEqual(self.call(self.b, 'lobby')['work']['first']['attempt_id'], standard['attempt_id'])
        self.call(self.b, 'submit', {'attempt_id': standard['attempt_id'], 'body': 'done'})
        self.assertEqual(self.call(self.b, 'lobby')['work'], {'total': 0, 'first': None})
        self.assertEqual(self.call(self.b, 'work', query)['items'], [])
        self.assert_ledger(3000)
