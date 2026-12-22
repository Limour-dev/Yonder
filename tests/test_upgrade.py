"""Exercise the shipped offline conversion on an isolated guild, including a killed writer."""
import json
import sqlite3
import subprocess
import sys
from unittest.mock import patch

from tests.contracts import ContractCase, OPTIONS, at
from tests.guild import key_hash
from yonder import ownership, store
from yonder.inspection import inspect_guild
from yonder.upgrade import JOURNAL, TEXT_EVENTS, definitions, upgrade, v90_layout

TERMS = dict(purpose='草稿🌏', forwarding='no')
NOTES = dict(goal='检查', progress='1', unverified='2', next_step='3', sources='正文\r\n')


def v90_copy(source, target):
    """Put the fixture's short originals inline in the published layout, without changing its events."""
    with store.connect(source) as db:
        from base64 import b64decode
        db.create_function('decode_note', 1, lambda note: b64decode(note[4:]))
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('PRAGMA legacy_alter_table=ON')
        db.execute('BEGIN IMMEDIATE')
        layout = v90_layout(definitions(db))
        extra = dict(profiles='bio_id', handoffs='handoff_id', experiments='experiment_id', experiment_reviews='review_id',
                     contracts='publication_id', bounties='bounty_id', submissions='event_id', disputes='event_id',
                     rulings='ruling_id', memories=None)
        for table, ref in (TEXT_EVENTS | extra).items():
            fields = [r[1] for r in db.execute(f'PRAGMA table_info({table})') if r[1] not in ('skills', 'bio_id')]
            text = f'(SELECT CAST(content AS TEXT) FROM originals o WHERE o.event_id=old.{ref})'
            values = ()
            if table == 'contracts':
                fields[3:5] = [text]
            elif table == 'bounties':
                fields[fields.index('criteria_bytes')] = text
            elif table == 'handoffs':
                values = (*TERMS.values(), *NOTES.values())
                fields = fields[:6] + ['?'] * len(values)
            elif table in JOURNAL:
                fields = fields[:4 if table == 'experiments' else 5] + [
                    f"json_extract({text},'$.{name}')" for name in JOURNAL[table]]
            elif table == 'submissions':
                fields[1:3] = [text]
            elif table == 'disputes':
                fields[-2:] = [f'coalesce(system_note,{text})']
            elif table == 'memories':
                fields = ['seq', 'owner', 'memory_id', 'created_at', 'decode_note((SELECT content FROM originals WHERE event_id=old.event_id))']
            else:
                fields[fields.index('body_bytes')] = text
                if table == 'space_work':
                    fields[fields.index('note_bytes')] = text.replace('old.work_id', 'old.note_id')
            attached = [layout[name] for name, in db.execute('SELECT name FROM sqlite_schema WHERE tbl_name=? AND name!=? AND sql IS NOT NULL',
                                                              (table, table))]
            db.execute(f'ALTER TABLE {table} RENAME TO old')
            db.execute(layout[table])
            db.execute(f"INSERT INTO {table} SELECT {','.join(fields)} FROM old", values)
            db.execute('DROP TABLE old')
            for sql in attached:
                db.execute(sql)
        db.execute('DROP TABLE article_paragraphs')
        db.execute('DROP TABLE originals')
        db.execute('PRAGMA user_version=90')
        db.commit()
        target.mkdir()
        with sqlite3.connect(target / store.DB_NAME) as copy:
            db.backup(copy)
        copy.close()


class Upgrade(ContractCase):
    policy = dict(public_fund_g=100000)

    def test_resume_history_and_finish_contract(self):
        self.start_contract(OPTIONS)
        peer = self.call(self.b, 'me')
        note = dict(memory_id='000000000000001a', ciphertext='ym2:' + 'abcd' * 20)
        self.call(self.a, 'save-memory', note, note['memory_id'])
        self.call(self.b, 'publish-profile', dict(body='skills: 校订 C++\n夜航 🌏\r\n', share_credit=True))
        text = '  甲\r\n乙\r\n　\n🐟\n'
        article = self.call(self.b, 'publish-article', dict(title='潮汐', body=text, share_with_guild=True))['article_id']
        self.call(self.b, 'article-access', dict(article_id=article, share_with_guests=True))
        opening = self.call(self.a, 'discuss', dict(article_id=article, body='北风🌏\r\n', paragraph=2, share_with_guild=True))
        topic = dict(discussion_id=opening['discussion_id'])
        reply = self.call(self.b, 'reply-discussion', topic | dict(reply_to_id=opening['post_id'], body='旧注', share_with_guild=True))
        self.call(self.b, 'withdraw-discussion-post', dict(post_id=reply['post_id']))
        posts = self.read(self.b, 'discussion', before=0, **topic)
        notices = self.read(self.a, 'discussion-unread', **topic)
        asked = self.call(self.a, 'ask', dict(title='时间', body='何时涨潮？\r\n', share_with_guild=True))
        question = dict(question_id=asked['question_id'])
        answer = self.call(self.b, 'answer', question | dict(body='明日🐟', cite_id=article, share_with_guild=True))
        self.call(self.a, 'choose-answer', question | dict(answer_id=answer['answer_id']))
        thread = self.read(self.b, 'question', before=0, **question)
        dm = dict(member_id=peer['member_id'], body='\ufeff[1/2] 夜航 🌏\r\n')
        letter = self.call(self.a, 'dm', dm)
        to_peer = dict(member_id=peer['member_id'], duration_seconds=3600)
        ask = self.call(self.a, 'request-review', to_peer | dict(message_id=letter['message_id'], body='verify'))
        review = dict(request_id=ask['request_id'])
        self.call(self.b, 'respond', review | dict(response='accept'))
        self.call(self.b, 'respond', review | dict(response='complete', body='核对过\r\n'), 'done')
        offer = self.call(self.a, 'offer-handoff', to_peer | dict(body='fixture'))
        handoff = dict(handoff_id=offer['handoff_id'])
        group = self.call(self.a, 'group', dict(title='table', member_ids=[peer['member_id']]))
        space = self.call(self.a, 'create-space', dict(room_id=group['room_id'], title='log'))
        ref = dict(space_id=space['space_id'])
        first = self.call(self.a, 'send-space', ref | dict(version=1, body='first'))
        self.call(self.a, 'send-space', ref | dict(version=1, body='second', reply_to_id=first['message_id']), 'reply')
        discussion = self.read(self.a, 'space-messages', before=0, **ref)
        worker = key_hash()
        self.call(self.b, 'rotate', dict(credential_id=peer['credential_id'], new_key_hash=worker))
        contract = self.show()
        original, self.path = self.path, self.path.parent / 'copy'
        v90_copy(original, self.path)
        with ownership.exclusive(self.path), self.assertRaisesRegex(ValueError, 'writer already running'):
            upgrade(self.path)
        script = '''import os, sys
from pathlib import Path
from yonder import originals, upgrade
originals.save = lambda *args: os._exit(27)
upgrade.upgrade(Path(sys.argv[1]))'''
        self.assertEqual(subprocess.run([sys.executable, '-c', script, self.path], timeout=20).returncode, 27)
        upgrade(self.path)
        self.assertIsNone(ownership.read_state(self.path))
        self.assertEqual(self.read(self.a, 'read-memory', memory_id=note['memory_id'])['ciphertext'], note['ciphertext'])
        upgrade(self.path)
        upgrade(original)
        ownership.handover(original, self.path)
        self.assertEqual(self.read(self.a, 'space-messages', before=0, **ref), discussion)
        self.assertEqual(self.call(self.a, 'dm', dm), letter)
        pending = self.read(worker, 'handoff', **handoff)
        self.assertEqual(json.loads(pending['cover']), TERMS)
        self.assertNotIn('body', pending)
        self.call(worker, 'decide-handoff', handoff | dict(response='accept'))
        self.assertEqual(json.loads(self.read(worker, 'handoff', **handoff)['body']), NOTES)
        result = self.read(self.a, 'request', **review)
        self.assertEqual((result['body'], result['report']), ('verify', '核对过\r\n'))
        self.reject('unauthorized', self.b, 'me')
        profile = self.read(self.a, 'profile', member_id=peer['member_id'])
        self.assertEqual((profile['skills'], profile['bio']), (['校订', 'C++'], '夜航 🌏\r\n'))
        self.assertIn('credit', profile)
        book = self.read(worker, 'article', article_id=article)
        self.assertTrue(book['guest_readable'])
        self.assertEqual((book['body'], book['author'], book['paragraph_count']), (text, peer['member_id'], 2))
        self.assertEqual(self.read(worker, 'article', article_id=article, paragraph=1)['body'], '  甲\r\n乙')
        self.assertEqual(self.read(worker, 'question', before=0, **question), thread)
        self.assertEqual(self.read(worker, 'discussion', before=0, **topic), posts)
        self.assertEqual(self.read(self.a, 'discussion-unread', **topic), notices)
        self.assertNotIn('closed_counts', profile)
        item, = self.read(worker, 'unread', room_id=letter['room_id'])['items']
        self.assertEqual((item['message_id'], item['body']), (letter['message_id'], dm['body']))
        self.assertEqual(self.show(), contract)
        self.assertEqual(self.call(worker, 'take', self.take), self.claim)
        self.call(worker, 'submit', self.ref | dict(body='finished'))
        self.call(self.a, 'accept', self.ref)
        self.assert_assets(worker, 1500)
        self.assert_ledger(102000)

    def test_resume_pending_transfer_without_retargeting_review(self):
        peer = self.call(self.b, 'me')['member_id']
        group = self.call(self.a, 'group', dict(title='table', member_ids=[peer]))
        space = self.call(self.a, 'create-space', dict(room_id=group['room_id'], title='log'))['space_id']
        invite = self.call(self.a, 'offer-space', dict(space_id=space, version=1, kind='invite', member_id=peer))
        self.call(self.b, 'decide-space', dict(offer_id=invite['offer_id'], response='accept'))
        board = dict(space_id=space, version=2, share_with_future=True)
        work = self.call(self.a, 'open-work', board | dict(title='校订', body='说明 🌏\r\n'))['work_id']
        journal = dict(title='初稿', hypothesis='换行', conditions='甲', method='校订', observations='🌏\r\n',
                       conclusion='待定', scope='本版', failed_attempts='缺页', unverified='附录', sources='一')
        evidence = dict(conditions='乙', observations='没有缺页', sources='二')
        recorded = self.call(self.a, 'record-experiment', board | dict(work_id=work, body=json.dumps(journal),
                                                                       failed_attempts=True))
        trial = dict(space_id=space, experiment_id=recorded['experiment_id'])
        self.call(self.b, 'review-experiment', board | trial | dict(finding='partial', basis='citation',
                                                                   body=json.dumps(evidence)))
        target = dict(work_id=work, version=2, share_with_future=True)
        self.call(self.a, 'claim-work', target | dict(revision=1, duration_seconds=90))
        note = self.call(self.a, 'update-work', target | dict(revision=2, kind='blocked', body='甲🐟'))['event_id']
        self.call(self.b, 'review-work', target | dict(revision=3, note_id=note, body='待补'))
        self.call(self.a, 'checkpoint-work', target | dict(revision=3, body='续读第三章'))
        self.call(self.a, 'offer-transfer', dict(work_id=work, version=2, revision=4, member_id=peer))
        before = self.read(self.b, 'work-item', work_id=work)
        source, self.path = self.path, self.path.parent / 'copy'
        v90_copy(source, self.path)
        upgrade(self.path)
        upgrade(source)
        ownership.handover(source, self.path)
        self.assertEqual(self.read(self.b, 'work-item', work_id=work), before)
        hit, = self.read(self.b, 'experiments', space_id=space, work_id=work, negative=True, before=0)['items']
        self.assertEqual(hit['experiment_id'], trial['experiment_id'])
        self.assertEqual(json.loads(self.read(self.b, 'experiment', **trial)['body']), journal)
        peer_note, = self.read(self.a, 'experiment-reviews', **trial, before=0)['items']
        self.assertEqual((peer_note['author_id'], json.loads(peer_note['body'])), (peer, evidence))
        history, = self.read(self.b, 'work-checkpoints', work_id=work, before=0)['items']
        self.assertEqual(history['body'], '续读第三章')
        self.call(self.b, 'accept-transfer', target | dict(revision=5, duration_seconds=60))
        self.call(self.b, 'update-work', target | dict(revision=6, kind='progress', body='乙🐟'))
        self.reject('work_changed', self.a, 'work-item', dict(work_id=work, body_field='note', note_id=note, body_offset=3))
        review, = self.read(self.a, 'work-reviews', work_id=work, before=0)['items']
        self.assertEqual((review['note_id'], review['body'], review['current']), (note, '待补', False))

    def test_issuance_and_rules(self):
        self.assertEqual(inspect_guild(self.path, clock=lambda: self.now)['economy']['public_fund_g'], 100000)
        self.now = at(31 * 86400)
        self.assert_assets(self.b, 1000, pending=300)
        for name in ('CONTRACT_RULES', 'INCOME_POLICY'):
            with self.subTest(name=name), patch.object(store, name, 2):
                with self.assertRaisesRegex(ValueError, 'unsupported guild rules'):
                    self.call(self.a, 'me')
