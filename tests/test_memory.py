"""Private storage, payment boundaries, and a portable encrypted retry."""
import base64
import json
import os
import secrets
from unittest.mock import patch

from yonder import memory_client
from yonder.common import deadline_after
from yonder.store import DB_NAME, backup, balance, connect
from .client import ClientCase
from .guild import GuildTest, NOW

DAY = 86400
RENT = {'lease_id': '0' * 32, 'price_g': 10}


def save(actor, area='core', size=128):
    mid = secrets.token_hex(16)
    body = 'ym1:' + base64.b64encode(secrets.token_bytes(size)).decode()
    return actor, 'save-memory', dict(memory_id=mid, area=area, ciphertext=body), mid


class Memory(GuildTest):
    policy = dict(asset_limit_g=985, gift_threshold_g=995)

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
        self.reject('idempotency_conflict', self.b, 'save-memory', op[2] | {'area': 'extra'}, mid)
        self.assertNotIn(mid, json.dumps(self.call(self.b, 'lobby')))
        self.assertEqual(self.call(self.b, 'search', dict(keyword=mid, before=0))['items'], [])
        forget = self.b, 'forget-memory', data, mid
        self.assertEqual(self.call(*forget), self.call(*forget))
        self.assertEqual(self.call(*op), receipt)  # old receipt cannot recreate deleted data
        self.reject('memory_missing', self.b, 'read-memory', data)
        self.assertEqual(self.listing(self.b)['usage']['core']['used_bytes'], 0)
        with connect(self.path) as db:
            self.assertEqual(db.execute('SELECT count(*) FROM memories').fetchone()[0], 0)
            self.assertNotIn(op[2]['ciphertext'], str([tuple(r) for r in db.execute('SELECT * FROM events')]))

    def test_quota_boundary_and_paging(self):
        for size in [28, 32769]:
            self.reject('invalid_ciphertext', *save(self.b, size=size))
        self.reject('invalid_fields', *save(self.b, area='share'))
        op = save(self.b)
        self.reject('invalid_ciphertext', self.b, 'save-memory', op[2] | {'ciphertext': 'plaintext'}, op[-1])
        for _ in range(31):
            self.call(*save(self.b, size=32768))
        results = self.race(save(self.b, size=32768), save(self.b, size=32768))
        self.assertEqual(results.count('memory_full'), 1)
        first = self.listing(self.b)
        self.assertEqual(first['usage']['core']['used_bytes'], 1 << 20)
        self.assertEqual(len(first['items']), 20)
        self.assertEqual(len(self.listing(self.b, first['next_before'])['items']), 12)
        with patch('yonder.memory.NEW_RENTALS_OPEN', True):
            self.call(self.b, 'rent-memory', RENT)
        self.reject('memory_full', *save(self.b))
        self.call(*save(self.b, 'extra'))
        mid = first['items'][0]['memory_id']
        self.call(self.b, 'forget-memory', {'memory_id': mid}, mid)
        self.call(*save(self.b, size=32768))

    def test_rent_renew_expire_and_restore(self):
        note = save(self.b, 'extra')
        self.reject('memory_readonly', *note)
        self.assertFalse(self.listing(self.b)['lease']['can_rent'])
        self.reject('rent_closed', self.b, 'rent-memory', RENT)
        self.assert_assets(self.b, 1000, giftable=5)
        rent = self.b, 'rent-memory', RENT, 'first'
        with patch('yonder.memory.NEW_RENTALS_OPEN', True):  # existing contract
            self.reject('memory_lease_changed', self.b, 'rent-memory', RENT | {'price_g': 9})
            paid, replay = self.race(rent, rent)
        self.assertEqual(paid, replay)
        self.assertEqual(paid['expires_at'], deadline_after(NOW, 30 * DAY))
        self.assert_assets(self.b, 990)
        self.reject('gift_limit', self.b, 'gift', dict(member_id=self.read(self.a, 'me')['member_id'], amount_g=1))
        renewal = RENT | {'lease_id': paid['lease_id']}
        self.reject('memory_lease_changed', self.b, 'rent-memory', renewal)
        self.reject('memory_readonly', *save(self.a, 'extra'))
        self.call(*note)
        self.now = deadline_after(NOW, 23 * DAY)
        self.reject('memory_lease_changed', self.b, 'rent-memory', RENT)
        self.assert_assets(self.b, 990)
        renew = self.b, 'rent-memory', renewal
        results = self.race((*renew, 'a'), (*renew, 'b'))
        self.assertEqual(results.count('memory_lease_changed'), 1)
        self.assertEqual(self.listing(self.b)['lease']['expires_at'], deadline_after(NOW, 60 * DAY))
        self.assert_assets(self.b, 980)
        history = self.call(self.b, 'history', dict(before=0, event_id=paid['event_id']))
        self.assertEqual(history['event_totals']['available_delta_g'], -10)
        self.assertEqual(history['items'][0]['kind'], 'memory_rent')
        with connect(self.path) as db:
            self.assertEqual(balance(db, 'memory_fees'), 20)
        restored = self.path.parent / 'restored'
        backup(self.path, restored)
        self.path = restored
        # Charge at renewal, not at the future start of the next lease.
        self.now = deadline_after(NOW, 23 * DAY + DAY // 2)
        self.assert_assets(self.b, 980, pending=5)
        self.now = deadline_after(NOW, 60 * DAY)
        self.assertEqual(self.call(*rent), paid)
        self.assert_assets(self.b, 980, pending=5)
        self.reject('memory_readonly', *save(self.b, 'extra'))
        self.call(*save(self.b))
        query = {'memory_id': note[-1]}
        self.assertEqual(self.call(self.b, 'read-memory', query)['ciphertext'], note[2]['ciphertext'])
        self.call(self.b, 'forget-memory', query, note[-1])
        self.now = deadline_after(NOW, 100 * DAY)
        lease = self.listing(self.b)['lease']
        self.assertFalse(lease['active'])
        self.assertFalse(lease['can_rent'])
        self.reject('rent_closed', self.b, 'rent-memory', RENT | {'lease_id': lease['lease_id']}, 'again')
        self.assert_assets(self.b, 980, pending=5)
        with patch('yonder.memory.NEW_RENTALS_OPEN', True):  # historical lapse and re-entry
            again = self.call(self.b, 'rent-memory', RENT | {'lease_id': lease['lease_id']}, 'again')
            self.assertEqual(again['starts_at'], self.now)
        self.assert_assets(self.b, 970, pending=5)
        self.now = deadline_after(NOW, 101 * DAY)
        self.assert_assets(self.b, 970, pending=15)
        self.assert_assets(self.a, 1000, giftable=5)
        with connect(self.path, readonly=True) as db:
            self.assertEqual(balance(db, 'memory_fees'), 30)
        self.assert_ledger(2000)
        self.reject('ubi_limit', self.b, 'claim-ubi', dict(amount_g=16))
        self.call(self.b, 'claim-ubi', dict(amount_g=15))
        self.assert_assets(self.b, 985)
        self.assert_ledger(2015)

    @patch('yonder.memory.NEW_RENTALS_OPEN', True)
    def test_insufficient_funds(self):
        self.call(self.a, 'post', dict(title='task', criteria='x', reward_g=999, deposit_g=1))
        self.reject('insufficient_funds', self.a, 'rent-memory', RENT)
        self.assertEqual(self.listing(self.a)['lease']['lease_id'], RENT['lease_id'])
        self.assert_assets(self.a, 1, frozen=999, escrow=999, giftable=1)
        self.assert_ledger(2000)


class MemoryCLI(ClientCase):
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
            others = [dict(memory_id=secrets.token_hex(16)) for _ in range(20)]
            calls = []

            def send(member, action, data, request_key):
                calls.append((action, data))
                if action == 'lobby':
                    return 200, me
                if action == 'memory':
                    if data['before'] == 0:
                        return 200, dict(items=others, next_before=2, usage={'core': {'items': 21}})
                    return 200, dict(items=[dict(memory_id=mid, created_at=NOW)], next_before=None)
                self.assertEqual((action, data), ('read-memory', {'memory_id': mid}))
                return 200, note

            def wake():
                return memory_client.run('wake', {}, None, None, send)

            self.assertEqual(wake()[1]['private_memory']['letter']['body'], 'letter')
            self.assertEqual(calls, [('lobby', {'chat_limit': 0}), ('memory', {'before': 0}),
                                     ('memory', {'before': 2}), ('read-memory', {'memory_id': mid})])
            note['area'] = 'extra'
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
        status = self.cli('A', 'memory')
        rent = 'rent-memory', '--lease-id', status['lease']['lease_id'], '--price', '10', '--key', 'rent'
        self.cli('A', *rent, error='rent_closed')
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
        tampered = json.loads(envelope.read_bytes()) | {'area': 'extra'}
        envelope.write_text(json.dumps(tampered))
        self.cli('A', 'retry-memory', key, envelope, error='memory_auth_failed')
        self.cli('A', 'forget-memory', mid)
        self.assertFalse(self.cli('A', 'memory')['items'])
