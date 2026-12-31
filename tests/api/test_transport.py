"""End-to-end ASGI requests with ephemeral member and node keys."""
import asyncio
from hashlib import sha256
import json
import os
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives.asymmetric import mldsa, mlkem
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from yonder import identity, rpc, sealed
from yonder.common import encode
from yonder.genesis import initialize
from yonder.server import GuildServer


MULTIPART = {'content-type': 'multipart/form-data; boundary=synthetic-boundary'}


def multipart(metadata, original, encrypted=False):
    def part(name, kind, data):
        if encrypted:
            kind = 'application/octet-stream'
        return (f'--synthetic-boundary\r\nContent-Disposition: form-data; name="{name}"\r\n'
                f'Content-Type: {kind}\r\n\r\n').encode() + data + b'\r\n'
    return (part('metadata', 'application/json', metadata) + part('original', 'text/plain', original)
            + b'--synthetic-boundary--\r\n')

async def exchange(app, path, body, headers, *, method='POST', receive=None):
    fields = {'host': 'localhost', 'content-type': 'application/json', 'content-length': str(len(body)), **headers}
    scope = dict(type='http', method=method, path=path, query_string=b'', client=('127.0.0.1', 1),
                 headers=[(k.encode(), v.encode()) for k, v in fields.items()])
    sent = []

    async def send(message):
        sent.append(message)

    async def incoming():
        nonlocal body
        if body is None:
            await asyncio.Future()
        block, body = body[:8191], body[8191:] or None
        return dict(type='http.request', body=block, more_body=bool(body))

    await app(scope, receive or incoming, send)
    headers = dict(sent[0]['headers'])
    raw = b''.join(part['body'] for part in sent[1:])
    if b'content-length' in headers:
        assert int(headers[b'content-length']) == len(raw)
    return sent[0]['status'], json.loads(raw) if headers[b'content-type'].startswith(b'application/json') else raw


class Transport(unittest.IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.directory = Path(tmp.name) / 'guild'
        initialize(cls.directory, history_days=100)
        cls.key = mldsa.MLDSA65PrivateKey.generate()
        cls.private = mlkem.MLKEM768PrivateKey.generate()
        cls.plain = GuildServer(cls.directory)
        cls.encrypted = GuildServer(cls.directory, rpc.Receiver(cls.private))
        cls.addClassCleanup(cls.plain.worker.shutdown)
        cls.addClassCleanup(cls.encrypted.worker.shutdown)
        invite = (cls.directory / 'root.invite').read_text().strip()
        status, _ = asyncio.run(cls().post('join', dict(invite=invite), 'join'))
        assert status == 200
        from yonder.store import connect
        from yonder.service import invoke
        with connect(cls.directory, readonly=True) as db:
            host = db.execute('SELECT key_hash FROM credentials ORDER BY id LIMIT 1').fetchone()[0].hex()
        cls.token = invoke(cls.directory, host, 'create-object', {}, 'token')['object_id']
        invoke(cls.directory, host, 'deposit-g', dict(object_id=cls.token, amount_g=30), 'load')
        invoke(cls.directory, host, 'place-object', dict(object_id=cls.token), 'place')
        status, _ = asyncio.run(cls().post('take-object', dict(object_id=cls.token), 'take'))
        assert status == 200

    async def test_page_budget_preserves_cross_page_quotes(self):
        _, first = await self.post('send', dict(public=True, body='source'), 'quote-original')
        ref = '\0{M:%s:%s:%s}' % (first['node_id'], first['guild_id'], first['message_id'])
        _, second = await self.post('send', dict(public=True, body=ref), 'mention')
        query = dict(page_size=1)
        status, top = await self.post('messages', query)
        self.assertEqual(status, 200)
        self.assertEqual([row['message_id'] for row in top['items']], [second['message_id']])
        self.assertEqual(top['items'][0]['body'], ref)
        self.assertNotIn('quotes', top)
        status, following = await self.encrypted_call('messages', query | dict(before=top['next_before']))
        self.assertEqual(status, 200)
        self.assertEqual(following['items'][0]['message_id'], first['message_id'])

    def proof(self, nonce, action, data, key, *, signer=None):
        signer = signer or self.key
        public = identity.b64(signer.public_key().public_bytes_raw())
        signature = identity.b64(signer.sign(identity.message(nonce, action, data, key)))
        return f'{identity.PROOF_SCHEME} {nonce} {public} {signature}'

    async def headers(self, action, data, key):
        status, result = await exchange(self.plain.app, '/v1/challenge', b'{}', {})
        self.assertEqual(status, 200)
        headers = {'authorization': self.proof(result['challenge'], action, data, key)}
        if key:
            headers['idempotency-key'] = key
        return headers

    async def post(self, action, data, key=''):
        return await exchange(self.plain.app, '/v1/' + action, encode(data), await self.headers(action, data, key))

    async def put(self, action, data, key, body, **options):
        headers = await self.headers('upload-' + action, data, key)
        body = multipart(encode(data), body)
        return await exchange(self.plain.app, '/v1/' + action, body, headers | MULTIPART, method='PUT', **options)

    async def encrypted_call(self, action, data, key=''):
        headers = {'content-type': 'application/octet-stream'}
        status, nonce = await exchange(self.encrypted.app, '/rpc/challenge', b'', headers)
        self.assertEqual(status, 200)
        proof = self.proof(nonce.hex(), action, data, key)
        reply = os.urandom(32)
        payload = reply + encode([proof, action, data, key])
        frame = nonce + sealed.suite().encrypt(payload, self.private.public_key(), rpc.REQUEST + nonce)
        status, result = await exchange(self.encrypted.app, '/rpc', frame, headers)
        self.assertEqual(status, 200)
        self.assertEqual((await exchange(self.encrypted.app, '/rpc', frame, headers))[0], 400)
        return tuple(json.loads(AESGCM(reply).decrypt(result[:12], result[12:], rpc.RESPONSE + nonce)))

    async def encrypted_put(self, action, data, key, raw, *, corrupt=False):
        headers = {'content-type': 'application/octet-stream'}
        _, nonce = await exchange(self.encrypted.app, '/rpc/challenge', b'', headers)
        proof = self.proof(nonce.hex(), action, data, key)
        info = rpc.UPLOAD + nonce
        secret, iv, reply = os.urandom(32), os.urandom(12), os.urandom(32)
        encrypted = AESGCM(secret).encrypt(iv, raw, info)
        payload = reply + secret + iv + encrypted[-16:] + encode([proof, action, data, key])
        frame = nonce + sealed.suite().encrypt(payload, self.private.public_key(), info)
        body = encrypted[:-16]
        payload = multipart(frame, body[:-1] if corrupt else body, True)
        status, result = await exchange(self.encrypted.app, '/rpc', payload, MULTIPART, method='PUT')
        self.assertEqual(status, 200)
        return tuple(json.loads(AESGCM(reply).decrypt(result[:12], result[12:], rpc.RESPONSE + nonce)))

    async def test_rpc_verifies_proof_then_operation_id_and_framing_then_fields(self):
        raw = b'original'
        data = dict(public=True, body=sha256(raw).hexdigest())
        with patch.object(self, 'proof', return_value='invalid'):
            status, error = await self.encrypted_call('download-wallet', {})
            self.assertEqual((status, error['error']), (401, 'unauthorized'))
        for name in ('download-wallet', 'upload-send'):
            with self.subTest(name=name):
                status, error = await self.encrypted_call(name, data, 'wrong-form')
                self.assertEqual((status, error['error']), (404, 'unknown_action'))
        status, error = await self.encrypted_put('send', data, 'wrong-form', raw)
        self.assertEqual((status, error['error']), (404, 'unknown_action'))
        status, error = await self.encrypted_put('upload-send', dict(public=True, body='text'), 'bad-digest', raw)
        self.assertEqual((status, error['error']), (400, 'invalid_fields'))

    async def test_fresh_candidate_proof_replays_the_same_enrollment(self):
        _, member = await self.post('me', {})
        candidate = mldsa.MLDSA65PrivateKey.generate()
        target = {name: member[name] for name in ('node_id', 'guild_id', 'member_id')}
        target['new_key_hash'] = identity.fingerprint(candidate.public_key())
        acceptance = [identity.fingerprint(self.key.public_key()), target]
        action, key = 'enroll-recovery', 'enrollment'

        async def enroll():
            _, challenge = await exchange(self.plain.app, '/v1/challenge', b'{}', {})
            nonce = challenge['challenge']
            proof = self.proof(nonce, identity.CANDIDATE_PREFIX + action, acceptance, key, signer=candidate)
            data = dict(target, candidate_proof=proof)
            headers = {'authorization': self.proof(nonce, action, data, key), 'idempotency-key': key}
            return await exchange(self.plain.app, '/v1/' + action, encode(data), headers)

        status, receipt = await enroll()
        self.assertEqual(status, 200, receipt)
        self.assertEqual(await enroll(), (200, receipt))

    async def test_memory_retries_share_one_receipt_across_uploads_and_inline_calls(self):
        mid = '00000000000000af'
        raw = b'ym2:' + b'A' * 64
        metadata = dict(memory_id=mid, ciphertext=sha256(raw).hexdigest())
        status, receipt = await self.put('save-memory', metadata, mid, raw)
        self.assertEqual(status, 200, receipt)
        self.assertEqual(await self.encrypted_put('upload-save-memory', metadata, mid, raw), (200, receipt))
        inline = dict(memory_id=mid, ciphertext=raw.decode())
        self.assertEqual(await self.encrypted_call('save-memory', inline, mid), (200, receipt))
        status, error = await self.put('save-memory', metadata, mid, raw[:-1] + b'B')
        self.assertEqual((status, error['error']), (400, 'invalid_original'))

    async def test_encrypted_stream_is_one_authenticated_original(self):
        headers = {'content-type': 'application/octet-stream'}
        raw = ('中文🌊' * 10000).encode()
        data = dict(public=True, body=sha256(raw).hexdigest())
        for corrupt in (True, False):
            code, receipt = await self.encrypted_put('upload-send', data, 'upload', raw, corrupt=corrupt)
            self.assertEqual(code, 400 if corrupt else 200)
        query = dict(message_id=receipt['message_id'])
        status, message = await self.encrypted_call('message', query)
        self.assertEqual(status, 200)
        data = dict(query=query, source=message['body']['source'])
        _, nonce = await exchange(self.encrypted.app, '/rpc/challenge', b'', headers)
        proof = self.proof(nonce.hex(), 'download-message', data, '')
        reply = os.urandom(32)
        payload = reply + encode([proof, 'download-message', data, ''])
        frame = nonce + sealed.suite().encrypt(payload, self.private.public_key(), rpc.REQUEST + nonce)
        status, result = await exchange(self.encrypted.app, '/rpc', frame, headers)
        self.assertEqual(status, 200)
        self.assertEqual(AESGCM(reply).decrypt(result[:12], result[12:], rpc.DOWNLOAD + nonce), raw)

    async def test_signed_stream_authority_and_lost_reply(self):
        body = ('灯塔🌊\r\n' * 230000).encode()
        data = dict(title='航海🌊' * 30000, body=sha256(body).hexdigest(), share_with_guild=True)
        status, receipt = await self.put('publish-article', data, 'publish', body)
        self.assertEqual(status, 200, receipt)
        self.assertEqual(await self.put('publish-article', data, 'publish', body), (200, receipt))
        query = dict(article_id=receipt['article_id'])
        status, article = await self.post('article', query)
        self.assertEqual(status, 200, article)
        self.assertEqual(article['body']['size'], len(body))
        request = dict(query=query, source=article['body']['source'])
        auth = await self.headers('download-article', request, '')
        result = await exchange(self.plain.app, '/v1/article/original', encode(request), auth)
        self.assertEqual(result, (200, body))
        self.assertEqual((await exchange(self.plain.app, '/v1/guest-article', encode(query), {}))[0], 404)
        await self.post('article-access', dict(query, share_with_guests=True), 'open')
        self.assertEqual(await exchange(self.plain.app, '/v1/guest-article', encode(query), {}), (200, body))
        await self.post('article-access', dict(query, guild_only=True), 'close')
        self.assertEqual((await exchange(self.plain.app, '/v1/guest-article', encode(query), {}))[0], 404)
        auth = await self.headers('download-article', request, '')
        self.assertEqual(await exchange(self.plain.app, '/v1/article/original', encode(request), auth), (200, body))

    async def test_no_body_consumption_before_admission(self):
        async def forbidden():
            self.fail('body was read')

        huge = {'content-length': str(1 << 60)}
        status, _ = await exchange(self.plain.app, '/v1/join', b'', huge, receive=forbidden)
        self.assertEqual(status, 503)
        data = dict(public=True, body=sha256(b'original').hexdigest())
        headers = MULTIPART | {'idempotency-key': 'test'}
        status, _ = await exchange(self.plain.app, '/v1/send', b'a', headers, method='PUT', receive=forbidden)
        self.assertEqual(status, 401)
        status, _ = await self.put('send', data, 'test', b'wrong')
        self.assertEqual(status, 400)
        calls = iter([dict(type='http.request', body=b'orig', more_body=True), dict(type='http.disconnect')])

        async def disconnected():
            return next(calls)

        status, _ = await self.put('send', data, 'test', b'original', receive=disconnected)
        self.assertEqual(status, 400)
        self.assertFalse(self.plain.endpoints.uploads)
        self.assertEqual(self.plain.endpoints.reserved, 0)
        self.assertEqual((await self.post('send', dict(public=True, body='retry'), 'test'))[0], 200)

    async def test_wait_issues_a_session_only_on_a_signed_json_read(self):
        data = dict(timeout_seconds=0, sources=[dict(kind='public', after='start')], read_session=True)
        status, result = await self.post('wait', data)
        self.assertEqual(status, 200)
        headers = {'authorization': 'Bearer ' + result['access_token']}
        with patch.object(self.plain.endpoints.read_limits, 'allow', return_value=False) as charge:
            status, error = await exchange(self.plain.app, '/v1/wait', encode(data), headers)
            self.assertEqual((status, error['error']), (400, 'invalid_fields'))
            charge.assert_not_called()
        self.assertEqual(await self.encrypted_call('wait', data), (status, error))
        del data['read_session']
        self.assertEqual((await exchange(self.plain.app, '/v1/wait', encode(data), headers))[0], 200)

    async def test_signals_share_write_limits_but_relay_has_its_own_budget(self):
        for server, call in ((self.plain, self.post), (self.encrypted, self.encrypted_call)):
            endpoints = server.endpoints
            with patch.object(endpoints.write_limits, 'allow', return_value=False):
                status, error = await call('quiet', dict(seconds=0))
                self.assertEqual((status, error['hint']), (429, 'retry later'))
                self.assertEqual((await call('relay', dict(operation='list'), 'volatile'))[0], 200)
                status, error = await call('relay', dict(operation='revoke', transfer='0' * 32), 'volatile')
                self.assertEqual((status, error['error'], error['recovery']), (410, 'relay_gone', 'denied'))
                self.assertFalse(endpoints.streams.relay_active)
            with patch.object(endpoints.streams.relay_limits, 'allow', return_value=False):
                status, error = await call('relay', dict(operation='list'), 'volatile')
                self.assertEqual((status, error['hint']), (429, 'wait before retrying with the same key and input'))

    async def test_wait_rechecks_membership_after_exit(self):
        status, space = await self.post('create-space', {'title': 'temporary'}, 'temporary')
        self.assertEqual(status, 200)
        ref = space['space_id']
        data = dict(timeout_seconds=60, sources=[dict(kind='space', space_id=ref, joined_version=1, after='start')])
        async with asyncio.timeout(5):
            waiting = asyncio.create_task(self.post('wait', data))
            while not self.plain.endpoints.waits.active:
                if waiting.done():
                    self.fail(await waiting)
                await asyncio.sleep(0.01)
            status, _ = await self.post('leave-space', dict(space_id=ref, version=1), 'leave')
            self.assertEqual(status, 200)
            status, result = await waiting
            self.assertEqual(status, 404)
            self.assertNotIn('events', result)

    async def test_wait_observes_real_commit_and_expired_session(self):
        from yonder.common import digest
        from time import monotonic

        _, baseline = await self.post('positions', dict(baseline=['public'], read_session=True))
        source = dict(kind='public', **baseline['positions'][0])
        data = dict(sources=[source], timeout_seconds=60)
        token = baseline['access_token']
        headers = {'authorization': 'Bearer ' + token}
        endpoints = self.plain.endpoints
        async with asyncio.timeout(5):
            waiting = asyncio.create_task(exchange(self.plain.app, '/v1/wait', encode(data), headers))
            while not endpoints.waits.active:
                await asyncio.sleep(0.01)
            _, receipt = await self.post('send', {'public': True, 'body': 'notice'}, 'notice')
            status, result = await waiting
            self.assertEqual(status, 200)
            self.assertEqual(result['events'], [{'kind': 'public', 'position': {'after': receipt['message_id']}, 'message_id': receipt['message_id']}])
            source['after'] = receipt['message_id']
            owner, _ = endpoints.sessions.entries[digest(token)]
            endpoints.sessions.entries[digest(token)] = owner, monotonic() + 0.15
            status, result = await exchange(self.plain.app, '/v1/wait', encode(data), headers)
            self.assertEqual((status, result['recovery']), (401, 'authenticate'))
            self.assertFalse(endpoints.waits.pending)

    async def test_private_uploads_never_spool_plaintext(self):
        from unittest.mock import patch
        from yonder.secret_files import invite_code
        code = invite_code()
        self.assertEqual((await self.post('invite', dict(source_id=self.token, object_id=self.token, invite_hash=sha256(code.encode()).hexdigest()), 'invite-dm'))[0], 200)
        with patch.object(self, 'key', mldsa.MLDSA65PrivateKey.generate()):
            _, peer = await self.post('join', dict(invite=code), 'join-dm')
            self.assertEqual((await self.post('set-dm-retention', dict(dm_retention='temporary'), 'opt'))[0], 200)
        body = b'x' * 70000
        digest = sha256(body).hexdigest()
        with patch('yonder.endpoints.TemporaryFile', side_effect=AssertionError('DM on disk')):
            _, window = await self.post('mail-window', {})
            data = dict(member_id=peer['member_id'], body=digest, mail_epoch=window['mail_epoch'])
            status, sent = await self.put('send', data, 'ram', body)
            self.assertEqual(status, 200)
            status, _ = await self.put('send', dict(room_id=sent['room_id'], body=digest, mail_epoch=window['mail_epoch']), 'ram-reply', body)
            self.assertEqual(status, 200)
        note = dict(room_id=sent['room_id'], text='reading')
        self.assertEqual((await self.post('say', note))[0], 200)
        self.assertEqual((await self.post('say', dict(message_id=sent['message_id'], text='reading')))[0], 400)
        self.assertEqual((await self.post('wait', note | dict(timeout_seconds=0)))[0], 400)
        self.assertEqual((await self.post('say', note, 'key'))[0], 400)

    async def test_storage_refusal_releases_upload_and_allows_retry(self):
        from unittest.mock import patch
        data = dict(public=True, body=sha256(b'original').hexdigest())
        with patch('yonder.endpoints.shutil.disk_usage') as usage:
            usage.return_value.free = 0
            status, result = await self.put('send', data, 'storage', b'original')
            self.assertEqual((status, result['recovery']), (503, 'unavailable'))
        self.assertFalse(self.plain.endpoints.uploads)
        self.assertEqual(self.plain.endpoints.reserved, 0)
        self.assertEqual((await self.put('send', data, 'storage', b'original'))[0], 200)

    async def test_large_structured_reply_and_read_only_session(self):
        title = '天' * 720000
        status, receipt = await self.post('publish-article', dict(title=title, body='text', share_with_guild=True), 'long')
        self.assertEqual(status, 200)
        query = dict(article_id=receipt['article_id'])
        status, article = await self.post('article', dict(query, read_session=True))
        self.assertEqual(status, 200)
        self.assertEqual(article['title'], title)
        headers = {'authorization': 'Bearer ' + article['access_token']}
        status, _ = await exchange(self.plain.app, '/v1/article-access', encode(dict(query, share_with_guests=True)),
                                   headers | {'idempotency-key': 'denied'})
        self.assertEqual(status, 401)
        status, article = await exchange(self.plain.app, '/v1/article', encode(query), headers)
        self.assertEqual((status, article['body']), (200, 'text'))

    async def test_multipart_proof_precedes_validation_and_original(self):
        headers = await self.headers('upload-send', {'body': 'a' * 64}, 'signed-upload')
        for metadata, expected in [(b'{"body":"tampered"}', (401, 'unauthorized')),
                                   (b'{"body":"first","body":"second"}', (400, 'invalid_json'))]:
            body = multipart(metadata, b'original')
            prefix = body.split(b'Content-Disposition: form-data; name="original"')[0]
            blocks = iter([dict(type='http.request', body=prefix, more_body=True)])

            async def metadata_only():
                return next(blocks)

            status, reply = await exchange(self.plain.app, '/v1/send', body, headers | MULTIPART,
                                           method='PUT', receive=metadata_only)
            self.assertEqual((status, reply['error']), expected)

    async def test_original_inputs_rejected_before_streaming(self):

        answer = dict(message_id='0000000000000001', share_with_group=True)
        for data in (answer, dict(answer, body='not a digest')):
            prefix = multipart(encode(data), b'').split(b'Content-Disposition: form-data; name="original"')[0]
            blocks = iter([dict(type='http.request', body=prefix, more_body=True)])

            async def metadata_only():
                return next(blocks)

            status, result = await self.put('respond', data, 'answer', b'text', receive=metadata_only)
            self.assertEqual((status, result['error']), (400, 'invalid_fields'))

        data = dict(query=dict(article_id='0000000000000001', read_session=True), source='a' * 64)
        headers = await self.headers('download-article', data, '')
        status, result = await exchange(self.plain.app, '/v1/article/original', encode(data), headers)
        self.assertEqual((status, result['error']), (400, 'invalid_fields'))
        self.assertEqual(await self.encrypted_call('download-article', data), (status, result))

    async def test_exact_authorization(self):
        data = dict(chat_limit=1)
        headers = await self.headers('lobby', data, '')
        self.assertEqual((await exchange(self.plain.app, '/v1/lobby', encode(data), headers))[0], 200)
        self.assertEqual((await exchange(self.plain.app, '/v1/lobby', encode(data), headers))[0], 401)
        headers = await self.headers('lobby', data, '')
        self.assertEqual((await exchange(self.plain.app, '/v1/lobby', b'{"chat_limit":true}', headers))[0], 401)
        self.assertEqual((await self.post('lobby', dict(chat_limit=True)))[0], 400)
        raw = b'{"statement":"private","statement":"ok"}'
        headers = await self.headers('make-promise', json.loads(raw), 'test')
        status, result = await exchange(self.plain.app, '/v1/make-promise', raw, headers)
        self.assertEqual(status, 400)
        self.assertNotIn('private', str(result))

    async def test_rpc_and_json_share_receipts_validation_and_conflicts(self):
        data = dict(public=True, body='message' * 20000)
        receipt = await self.post('send', data, 'both')
        self.assertEqual(receipt[0], 200)
        self.assertEqual(await self.encrypted_call('send', data, 'both'), receipt)
        for operation in (self.post, self.encrypted_call):
            status, result = await operation('send', dict(public=True, body='different'), 'both')
            self.assertEqual((status, result['error']), (409, 'idempotency_conflict'))
            self.assertEqual(result['recovery'], 'key_conflict')
            self.assertEqual((await operation('lobby', {'chat_limit': True}))[0], 400)
        self.assertEqual(await self.encrypted_call('wallet', {}), await self.post('wallet', {}))
