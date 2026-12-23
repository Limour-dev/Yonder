"""Typed references, continuation and per-slot recovery against isolated guilds."""
import json
from pathlib import Path
import subprocess
import sys
from unittest.mock import patch

from skills.yonder.scripts.yonder import client_rpc
from skills.yonder.scripts.yonder.__main__ import run
from skills.yonder.scripts.yonder.transport import TransportError
from .client import ClientCase


class Objects(ClientCase):
    def boot(self):
        self.server_command('init', self.guild, '--grant', '1000', '--ubi-limit', '700', '--gift-threshold', '800')
        self.start(self.guild)
        self.cli('A', 'join', 'A', self.guild / 'root.invite')
        self.cli('A', 'invite', self.root / 'invite')
        self.b = self.cli('B', 'join', 'B', self.root / 'invite')['member_id']
        self.home = self.root / 'A'

    def test_typed_read_originals_and_cross_site(self):
        article = self.cli('A', '--brief', 'publish-article', 'text', body=b'abc' * 500)['article_id']
        task = self.cli('B', 'post', 'task', '--reward', '20', '--deposit', '1', '--criteria', 'test')['task_id']
        code = self.cli('A', '--brief', 'list')['items'][0]['task_id']
        self.assertTrue(article.startswith('@D_'))
        self.assertTrue(code.startswith('@T_'))
        self.cli('A', 'gift', article, '--amount', '3', error='wrong_reference_type')
        link = self.cli('A', 'resolve', article)['refs'][0]
        self.cli('A', 'show', link, error='wrong_reference_type')
        self.assertEqual(self.cli('B', 'article', link)['body'], 'abc' * 500)
        self.cli('A', '--port', '1', 'article', link, error='unknown_reference')
        status, data = run(dict(home=self.home, port=int(self.port), action='read', refs=[article, task, code]))
        self.assertEqual((status, data['failed']), (207, 1))
        book, error, job = [row['result'] for row in data['items']]
        self.assertEqual(book['ref'], link)
        self.assertEqual(book['body'], 'abc' * 500)
        self.assertEqual(error['error'], 'ambiguous_reference')
        self.assertEqual(job['task_id'], task)
        self.assertNotIn('preview', job)
        self.assertNotIn('preview', self.cli('A', '--brief', 'read', code)['items'][0]['result'])
        self.assertEqual(self.cli('A', 'take', code)['version'], job['version'])
        (self.home / 'references.sqlite3').unlink()
        again = self.cli('A', 'read', link)['items'][0]['result']
        self.assertEqual((again['ref'], again['body']), (link, book['body']))
        self.cli('A', 'withdraw-article', link)
        self.cli('B', 'article', link, error='not_found')

    def test_continuation_uses_displayed_boundary_and_exact_filters(self):
        for n in range(7):
            self.cli('A', 'publish-article', f'needle{n}', body=b'notes')
        first = self.cli('A', '--brief', 'search', 'needle')
        self.assertEqual(len(first['items']), 5)
        self.cli('A', 'search', 'needle', '--mine', '--next', error='no_next_page')
        self.cli('A', 'search', 'other', '--next', error='no_next_page')
        self.cli('B', 'search', 'needle', '--next', error='no_next_page')
        self.cli('A', '--port', '1', 'search', 'needle', '--next', error='no_next_page')
        last = self.cli('A', 'search', 'needle', '--next')
        self.assertEqual([x['title'] for x in last['items']], ['needle1', 'needle0'])
        self.cli('A', 'search', 'needle', '--next', error='no_next_page')
        self.assertNotIn(b'needle', (self.home / 'references.sqlite3').read_bytes())

    def test_resume_skips_confirmed_slots_after_middle_commit(self):
        gift = dict(action='gift', member_id=self.b, amount_g=7)
        body = json.dumps([gift, gift, dict(action='dm', member_id=self.b, body='private batch text')]).encode()
        original = client_rpc.send
        keys = []

        def lose(*args):
            keys.append(args[-1])
            reply = original(*args)
            if len(keys) == 2:
                raise TransportError('direct', ConnectionResetError())
            return reply

        with patch.object(sys, 'stdin') as stdin, patch.object(client_rpc, 'send', side_effect=lose):
            stdin.buffer.read.side_effect = [body, b'']
            status, partial = run(dict(home=self.home, action='batch', port=int(self.port)))
            self.assertEqual((status, partial['failed']), (207, 1))
            self.assertEqual([row['status'] for row in partial['items']], [200, 1, 200])
        self.assertNotIn(b'private batch text', (self.home / 'writes.sqlite3').read_bytes())
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1014)
        rows = self.cli('A', 'batch', body=body)['items']
        self.assertEqual([r['result'].get('skipped', False) for r in rows], [True, False, True])
        self.assertEqual(len({r['result']['event_id'] for r in rows}), 3)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1014)
        self.cli('A', 'batch', body=body)
        self.assertEqual(self.cli('B', 'wallet')['available_g'], 1028)

    def test_skill_partial_json_and_strict_batch(self):
        script = Path(__file__).resolve().parents[1] / 'skills/yonder/scripts/run.py'
        data = [dict(action='publish-article', title='draft', body='text'), dict(action='read', ref='@unknown')]
        for skipped in (False, True):
            reply = subprocess.run([sys.executable, '-I', '-B', script, '--home', self.home, 'batch'],
                                   input=json.dumps(data).encode(), capture_output=True, cwd=self.root, timeout=10)
            self.assertEqual((reply.returncode, reply.stderr), (1, b''))
            first, second = json.loads(reply.stdout)['items']
            self.assertEqual(first['result'].get('skipped', False), skipped)
            self.assertEqual(second['result']['error'], 'unknown_reference')
        self.assertEqual(len(self.cli('A', 'search')['items']), 1)
        for bad in (b'[]', b'[{"action":"chat","body":"a","body":"b"}]', b'[{"action":"batch"}]',
                    b'[{"action":"chat","body":"send nothing"},{"action":"read","ref":"@a","home":"x"}]',
                    b' ' * 131073):
            self.cli('A', 'batch', body=bad, error='invalid_batch')
        self.assertFalse(self.cli('B', 'messages')['items'])
