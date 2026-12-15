"""Only temporary guilds, generated identities and synthetic requests."""

import hashlib
import json
import os
import shutil
import subprocess
import sys
from unittest.mock import patch

from tests.client import ClientCase
from yonder import __main__ as cli
from yonder.common import encode
from yonder.identity import Member, b64
from yonder.store import connect


class Identity(ClientCase):
    def setUp(self):
        super().setUp()
        self.joined = self.cli('A', 'join', 'Alice', self.guild / 'root.invite')
        self.file = self.root / 'A' / 'member.key'
        self.member = Member.load(self.file)

    def test_only_signing_key_fingerprint_is_bound(self):
        expected = hashlib.sha256(self.member.public).hexdigest()
        with connect(self.guild) as db:
            row = db.execute('SELECT key_hash FROM credentials WHERE member_id=?',
                             (self.joined['member_id'],)).fetchone()
            self.assertEqual(row['key_hash'], expected)
            dump = '\n'.join(db.iterdump())
        for material in (self.member.public, self.member.signing.private_bytes_raw(),
                         self.member.recipient.private_bytes_raw()):
            self.assertNotIn(b64(material), dump)

    def test_file_alone_selects_member_and_endpoint(self):
        path = self.root / 'portable.key'
        shutil.move(self.file, path)
        cmd = [sys.executable, '-m', 'yonder']
        env = {'YONDER_HOME': str(self.root / 'unused'), 'YONDER_KEY': str(self.file)}
        with patch.dict(os.environ, env):
            os.environ.pop('YONDER_PORT', None)
            me = json.loads(subprocess.check_output([*cmd, '--key', path, 'me'], timeout=10))
            self.assertEqual(me['member_id'], self.joined['member_id'])
            os.environ['YONDER_KEY'] = str(path)
            self.assertEqual(json.loads(subprocess.check_output([*cmd, 'me'], timeout=10)), me)
            post = ['post', 'test', '--reward', '10', '--deposit', '1', '--criteria', '合成', '--key', 'once']
            result = subprocess.check_output([*cmd, '--key', path, *post], timeout=10)
            self.assertEqual(subprocess.check_output([*cmd, *post], timeout=10), result)
            self.assertFalse((self.root / 'unused').exists())

    def test_signatures_bind_all_fields_and_are_one_use(self):
        def send(auth, action='chat', body='text', key='id'):
            headers = {'Authorization': auth, 'Idempotency-Key': key, 'Content-Type': 'application/json'}
            return self.http('/v1/' + action, headers=headers, data=encode({'body': body}))[0]

        def proof():
            return self.proof('A', 'chat', {'body': 'text'}, 'id')

        self.assertEqual(send(self.member.handle), 401)  # A public fingerprint is not proof.
        self.assertEqual(send(proof(), body='changed'), 401)
        self.assertEqual(send(proof(), key='changed'), 401)
        self.assertEqual(send(proof(), action='publish-profile'), 401)
        auth = proof()
        self.assertNotIn(b64(self.member.signing.private_bytes_raw()), auth)
        self.assertNotIn(b64(self.member.recipient.private_bytes_raw()), auth)
        self.assertEqual(send(auth), 200)
        self.assertEqual(send(auth), 401)
        self.assertEqual(send(proof()), 200)

    def test_locked_rotation_preserves_recipient_and_extensions(self):
        path = self.root / 'private.key'
        self.member.extensions['future'] = {'tag': '测试'}
        self.member.passphrase = 'synthetic phrase'
        self.member.save(path)
        self.assertNotIn('private_key', path.read_text())
        with self.assertRaises(ValueError):
            Member.load(path, 'wrong')
        old = self.cli('A', 'me')['credential_id']
        with patch('yonder.identity.getpass', return_value=self.member.passphrase):
            status, result = cli.run(dict(home=self.root, member_file=path, port=None, action='rotate', credential_id=old))
        self.assertEqual(status, 200)
        self.assertNotEqual(result['credential_id'], old)
        self.cli('A', 'me', error='unauthorized')
        replacement = Member.load(path, self.member.passphrase)
        self.assertNotEqual(replacement.handle, self.member.handle)
        self.assertEqual(replacement.binding(), self.member.binding())
        self.assertEqual(replacement.extensions, self.member.extensions)

    def test_damaged_container_fails_before_network(self):
        original = json.loads(self.file.read_bytes())
        for change in ({'version': 2}, {'identity': {}}, {'extensions': {}},
                       {'extensions': {'connection': {'origin': 'https://example.invalid'}}},
                       {'binding': 'corrupt'}, {'encryption': original['identity']}):
            self.file.write_bytes(encode(original | change))
            with self.assertRaises(ValueError), patch.object(cli, 'request') as send:
                cli.run(dict(home=self.file.parent, port=None, action='me'))
            send.assert_not_called()
        if os.name == 'posix':
            self.file.write_bytes(encode(original))
            self.file.chmod(0o644)
            with self.assertRaises(ValueError):
                Member.load(self.file)
