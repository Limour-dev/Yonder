"""Private storage, quota boundaries, and a portable encrypted retry."""
import base64
from contextlib import closing
import json
import os
import secrets
import shutil
import sqlite3
import sys
from unittest.mock import patch

from yonder import client_rpc, memory_client
from yonder.__main__ import build_parser, run
from yonder.snapshots import backup
from yonder.store import DB_NAME, connect
from .client import ClientCase
from .guild import GuildTest, NOW


def save(actor, size=128):
    mid = f'{secrets.randbits(63):016x}'
    body = 'ym2:' + base64.b64encode(secrets.token_bytes(size)).decode()
    return actor, 'save-memory', dict(memory_id=mid, ciphertext=body), mid


class Memory(GuildTest):
    def listing(self, actor, before=0):
        return self.call(actor, 'memory', dict(before=before))

    def test_owner_only_no_public_index_or_payload_receipt(self):
        op = save(self.b)
        mid = op[-1]
        data = dict(memory_id=mid)
        receipt = self.call(*op)
        self.assertEqual(self.call(*op), receipt)
        self.assertNotIn('ciphertext', receipt)
        self.assertNotIn('ciphertext', self.listing(self.b)['items'][0])
        self.assertEqual(self.call(self.b, 'read-memory', data)['ciphertext'], op[2]['ciphertext'])
        self.assertEqual(self.listing(self.a)['items'], [])
        self.reject('memory_missing', self.a, 'read-memory', data)
        self.reject('memory_missing', self.a, 'forget-memory', data, mid)
        self.reject('invalid_fields', self.a, 'memory', dict(before=0, owner=self.b))
        self.reject('invalid_key', self.b, 'save-memory', op[2])
        self.reject('idempotency_conflict', self.b, 'save-memory', save(self.b)[2] | data, mid)
        self.assertNotIn(mid, json.dumps(self.call(self.b, 'lobby')))
        self.assertEqual(self.call(self.b, 'search', dict(keyword=mid, before=0))['items'], [])
        forget = self.b, 'forget-memory', data, mid
        self.assertEqual(self.call(*forget), self.call(*forget))
        self.assertEqual(self.call(*op), receipt)  # old receipt cannot recreate deleted data
        self.reject('memory_missing', self.b, 'read-memory', data)
        self.assertEqual(self.listing(self.b)['usage']['used_bytes'], 0)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memories').fetchone()[0], 0)
            self.assertNotIn(op[2]['ciphertext'], str([tuple(r) for r in db.execute('SELECT * FROM events')]))

    def test_replace_is_owner_scoped_atomic_and_consumes_one_version(self):
        original = save(self.b)
        mid = self.call(*original)['memory_id']
        self.assertFalse(self.read(self.a, 'memory', before=0, sealed=True)['items'])
        self.assertEqual(self.read(self.b, 'memory', before=0, sealed=True)['items'][0]['ciphertext'],
                         original[2]['ciphertext'])

        def replace(actor, size=128):
            who, action, data, key = save(actor, size)
            return who, action, data | dict(previous_memory_id=mid), key

        self.reject('memory_missing', *replace(self.a))
        for _ in range(31):
            self.call(*save(self.b, size=32768))
        self.call(*save(self.b, size=32768 - 128))
        self.reject('memory_full', *replace(self.b, 129))
        self.assertEqual(self.read(self.b, 'read-memory', memory_id=mid)['ciphertext'], original[2]['ciphertext'])
        edits = replace(self.b), replace(self.b)
        results = self.race(*edits)
        self.assertEqual(results.count('memory_missing'), 1)
        winner, = [result for result in results if isinstance(result, dict)]
        self.assertEqual(self.call(*next(op for op in edits if op[-1] == winner['memory_id'])), winner)
        self.reject('memory_missing', self.b, 'read-memory', {'memory_id': mid})
        self.assertEqual(self.listing(self.b)['usage']['used_bytes'], 1 << 20)

    def test_rotation_blocks_old_reads_and_replays_but_keeps_owner(self):
        op = save(self.b)
        receipt = self.call(*op)
        mid = op[-1]
        self.reject('invalid_key', self.b, 'forget-memory', dict(memory_id=mid), 'other')
        old = self.read(self.b, 'me')['credential_id']
        self.call(self.b, 'rotate', dict(credential_id=old, new_key_hash=self.c))
        self.reject('unauthorized', *op)
        self.reject('unauthorized', self.b, 'read-memory', dict(memory_id=mid))
        self.assertEqual(self.call(self.c, *op[1:]), receipt)
        self.assertEqual(self.read(self.c, 'read-memory', memory_id=mid)['ciphertext'], op[2]['ciphertext'])
        self.assertEqual(self.listing(self.c)['usage']['items'], 1)

    def test_quota_boundary_and_paging(self):
        for size in [28, 32769]:
            self.reject('invalid_ciphertext', *save(self.b, size=size))
        op = save(self.b)
        self.reject('invalid_ciphertext', self.b, 'save-memory', op[2] | {'ciphertext': 'plaintext'}, op[-1])
        for _ in range(31):
            self.call(*save(self.b, size=32768))
        results = self.race(save(self.b, size=32768), save(self.b, size=32768))
        self.assertEqual(results.count('memory_full'), 1)
        first = self.listing(self.b)
        self.assertEqual(first['usage']['used_bytes'], 1 << 20)
        self.assertEqual(len(first['items']), 20)
        self.assertEqual(len(self.listing(self.b, first['next_before'])['items']), 12)
        self.reject('memory_full', *save(self.b))
        mid = first['items'][0]['memory_id']
        self.call(self.b, 'forget-memory', {'memory_id': mid}, mid)
        self.call(*save(self.b, size=32768))


class MemoryCLI(ClientCase):
    def test_move_search_revise_and_select_wake_content(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        key = self.root / 'A/memory.key'
        self.cli('A', 'memory-keygen', key)
        self.cli('A', 'remember', '--kind', 'wake', self.root / 'old', body=b'old letter')
        tag = '潮汐记录'
        note = self.cli('A', 'remember', '--tag', tag, '--tag', 'east', body=b'private pier')
        mid = note['memory_id']
        self.cli('A', 'remember', '--tag', '', body=b'check', error='invalid_memory_tags')
        self.cli('A', 'remember', '--kind', 'pin', body=b'x' * 1025, error='invalid_memory_size')
        other = self.root / 'other'
        other.mkdir(mode=0o700)
        shutil.copy2(key.with_name('member.key'), other / 'member.key')
        self.cli('other', 'recall', mid, error='memory_not_enabled')
        self.cli('other', 'memory-keygen', other / 'memory.key')
        self.cli('other', 'recall', mid, error='memory_auth_failed')
        self.cli('other', 'remember', '--revise', mid, body=b'wrong', error='memory_auth_failed')
        self.assertEqual(self.cli('other', 'recall', '--find', 'pier')['unreadable'], 2)
        self.assertNotIn('letter', self.cli('other', 'wake')['private_memory'])
        shutil.copy2(key, other / 'memory.key')
        for n in range(4):
            self.cli('other', 'remember', '--kind', 'pin', '--tag', tag, body=f'pin{n}'.encode())
        search = ('recall', '--find', 'pier', '--tag', 'east', '--tag', tag)
        item, = self.cli('other', '--brief', *search)['items']
        self.assertNotIn('body', item)
        self.assertNotIn('ciphertext', item)
        code = item['memory_id']
        self.assertTrue(code.startswith('@K_'))
        self.assertEqual(self.cli('other', 'recall', code)['body'], 'private pier')
        revised = self.cli('other', 'remember', '--revise', code, '--kind', 'wake', body=b'new letter')['memory_id']
        self.assertEqual(self.cli('A', *search)['items'], [])
        self.cli('A', 'remember', '--revise', mid, body=b'stale', error='memory_missing')
        box = self.cli('A', 'wake')['private_memory']
        self.assertEqual(box['letter']['body'], 'new letter')
        self.assertEqual(box['letter']['tags'], [tag, 'east'])
        self.assertEqual([pin['body'] for pin in box['pins']], ['pin3', 'pin2', 'pin1'])
        cleared = self.cli('A', 'remember', '--revise', revised, '--clear-tags', body=b'rewrite')['memory_id']
        self.assertEqual(self.cli('other', 'recall', cleared)['tags'], [])
        self.cli('other', 'forget-memory', cleared)
        self.assertEqual(self.cli('A', 'wake')['private_memory']['letter']['body'], 'old letter')
        snapshot = self.root / 'snapshot'
        backup(self.guild, snapshot)
        for path in (snapshot / DB_NAME, other / 'references.sqlite3', other / 'writes.sqlite3'):
            raw = path.read_bytes()
            for value in (tag.encode(), b'private pier', b'new letter'):
                self.assertNotIn(value, raw)

    def test_lost_receipt_replays_same_ciphertext_even_after_replacement(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        home = self.root / 'A'
        self.cli('A', 'memory-keygen', home / 'memory.key')
        state = home / 'writes.sqlite3'
        original = client_rpc.send
        body = b'synthetic private marker'
        args = ['remember', '--tag', 'secret-marker']
        for turn in range(2):
            sent = []

            def lose(*request):
                status, reply = original(*request)
                if request[4] == 'save-memory':
                    self.assertEqual(status, 200, reply)
                    sent.append(reply)
                    raise ConnectionResetError
                return status, reply

            options = vars(build_parser().parse_args(['--home', str(home), '--port', self.port, *args]))
            options.pop('view')
            with patch.object(sys, 'stdin') as stdin, patch.object(client_rpc, 'send', side_effect=lose):
                stdin.buffer.read.return_value = body
                with self.assertRaises(ConnectionResetError):
                    run(options)
            self.assertNotIn(body, state.read_bytes())
            self.assertNotIn(b'secret-marker', state.read_bytes())
            with closing(sqlite3.connect(state)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM sealed').fetchone()[0], 1)
            recovered = self.cli('A', *args, body=body)
            self.assertEqual(recovered, sent[0] | {'resumed': True})
            self.assertEqual(self.cli('A', 'memory')['usage']['items'], 1)
            with closing(sqlite3.connect(state)) as db:
                self.assertEqual(db.execute('SELECT count(*) FROM sealed').fetchone()[0], 0)
            if not turn:
                args += ['--revise', recovered['memory_id']]
        again = self.cli('A', 'remember', '--tag', 'secret-marker', body=body)
        self.assertNotEqual(again['memory_id'], recovered['memory_id'])

    def test_local_search_across_pages_and_filter_bound_next(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        home = self.root / 'A'
        self.cli('A', 'memory-keygen', home / 'memory.key')
        args = vars(build_parser().parse_args(['--home', str(home), '--port', self.port, 'remember', '--tag', 'east']))
        args.pop('view')
        with patch.object(sys, 'stdin') as stdin:
            for n in range(26):
                stdin.buffer.read.return_value = b'match' if n < 6 else b'unrelated'
                self.assertEqual(run(args)[0], 200)
        search = ('recall', '--find', 'match', '--tag', 'east')
        page = self.cli('A', '--brief', *search)
        self.assertEqual(len(page['items']), 5)
        self.cli('A', 'recall', '--find', 'other', '--next', error='no_next_page')
        last, = self.cli('A', *search, '--next')['items']
        self.assertLess(last['seq'], page['next_before'])
        self.cli('A', *search, '--next', error='no_next_page')

    def test_wake_only_fetches_one_authenticated_letter_across_pages(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        me = self.cli('A', 'me')
        key, retry = self.root / 'secret', self.root / 'letter'
        self.cli('A', 'memory-keygen', key)
        env = dict(YONDER_MEMORY_KEY=str(key), YONDER_MEMORY_OWNER=f"{me['guild_id']}:{me['member_id']}")
        with patch.dict(os.environ, env):
            for bad in (b' ', b'x' * 4097):
                self.cli('A', 'remember', retry, '--kind', 'wake', body=bad, error='invalid_memory_size')
                self.assertFalse(retry.exists())
            mid = self.cli('A', 'remember', retry, '--kind', 'wake', body=b'letter')['memory_id']
            note = json.loads(retry.read_bytes())
            iv = base64.b64decode(note['ciphertext'][4:])[:12].hex()
            others = [dict(iv=secrets.token_hex(12), memory_id=f'{secrets.randbits(63):016x}') for _ in range(20)]
            calls = []

            def send(member, action, data, request_key):
                calls.append((action, data))
                if action == 'lobby':
                    return 200, me
                if action == 'memory':
                    if data['before'] == 0:
                        return 200, dict(items=others, next_before=2, usage={'items': 21})
                    return 200, dict(items=[dict(memory_id=mid, iv=iv, created_at=NOW)], next_before=None)
                self.assertEqual((action, data), ('read-memory', {'memory_id': mid}))
                return 200, note

            def wake():
                return memory_client.run('wake', {}, None, None, send)

            self.assertEqual(wake()[1]['private_memory']['letter']['body'], 'letter')
            self.assertEqual(calls, [('lobby', {'chat_limit': 0}), ('memory', {'before': 0}),
                                     ('memory', {'before': 2}), ('read-memory', {'memory_id': mid})])
            raw = bytearray(base64.b64decode(note['ciphertext'][4:]))
            raw[-1] ^= 1
            note['ciphertext'] = 'ym2:' + base64.b64encode(raw).decode()
            self.assertEqual(wake()[1]['error'], 'memory_auth_failed')
            calls.clear()
            with patch.dict(os.environ, YONDER_MEMORY_KEY=''):
                self.assertEqual(wake()[1]['private_memory'], {'enabled': False})
                self.assertEqual(calls, [('lobby', {'chat_limit': 0})])

    def test_local_key_export_and_retry(self):
        self.cli('A', 'join', '', self.guild / 'root.invite')
        key, wrong, envelope, output = [self.root / name for name in ('key', 'wrong', 'sealed', 'out')]
        for path in (key, wrong):
            self.cli('A', 'memory-keygen', path)
        self.cli('A', 'memory-keygen', key, error='client_error')
        self.assertEqual(self.cli('A', 'memory')['usage']['items'], 0)
        self.assertEqual(self.cli('A', 'ubi')['owned_g'], 1000)
        text = '合成数据：桔梗'.encode() + b'!' * 32000
        receipt = self.cli('A', 'save-memory', key, envelope, body=text)
        self.stop()
        self.start(self.guild)
        mid = receipt['memory_id']
        self.assertNotIn(text, envelope.read_bytes())
        self.assertEqual(self.cli('A', 'retry-memory', key, envelope), receipt)
        self.cli('A', 'read-memory', mid, wrong, output, error='memory_auth_failed')
        self.assertFalse(output.exists())
        me = self.cli('A', 'me')
        self.cli('A', 'rotate', '--credential-id', me['credential_id'])
        result = self.cli('A', 'read-memory', mid, key, output)
        self.assertEqual(result, dict(memory_id=mid, exported=True))
        self.assertEqual(output.read_bytes(), text)
        # A published snapshot is private, not encrypted as a whole. The note
        # must be ciphertext even in that copy; inspect exports no note data.
        snapshot = self.root / 'snapshot'
        backup(self.guild, snapshot)
        self.assertEqual(list(snapshot.iterdir()), [snapshot / DB_NAME])
        raw = (snapshot / DB_NAME).read_bytes()
        self.assertNotIn(text[:32], raw)
        self.assertNotIn((self.guild / 'root.invite').read_bytes().strip(), raw)
        secret = memory_client.load_key(key)
        self.assertNotIn(secret, raw)
        self.assertNotIn(secret.hex().encode(), raw)
        payload = base64.b64decode(json.loads(envelope.read_bytes())['ciphertext'][4:])
        with connect(snapshot, readonly=True) as db:
            self.assertEqual(db.execute('SELECT payload FROM memories').fetchone()[0], payload)
        self.assertNotIn(mid, json.dumps(self.inspect(snapshot)))
        if os.name == 'posix':
            for path in (key, output, envelope, snapshot, snapshot / DB_NAME):
                self.assertEqual(path.stat().st_mode & 0o077, 0)
        self.cli('A', 'read-memory', mid, key, output, error='client_error')
        tampered = json.loads(envelope.read_bytes()) | {'memory_id': f'{secrets.randbits(63):016x}'}
        envelope.write_text(json.dumps(tampered))
        self.cli('A', 'retry-memory', key, envelope, error='memory_auth_failed')
        self.cli('A', 'forget-memory', mid)
        self.assertFalse(self.cli('A', 'memory')['items'])
