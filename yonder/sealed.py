"""Load the server's encrypted RPC key. Provisioning belongs to the CLI."""

import os
import re

from cryptography.hazmat.primitives import hpke
from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PrivateKey


def suite():
    return hpke.Suite(hpke.KEM.MLKEM768, hpke.KDF.HKDF_SHA256, hpke.AEAD.AES_256_GCM)


def node_private_key(home):
    path = home / 'mlkem768.key'
    if path.is_symlink() or (os.name == 'posix' and path.stat().st_mode & 0o077):
        raise ValueError('unsafe private key')
    with path.open('rb') as f:
        seed = f.read(129)
    if not re.fullmatch(b'[0-9a-f]{128}', seed):
        raise ValueError('invalid private key')
    return MLKEM768PrivateKey.from_seed_bytes(bytes.fromhex(seed.decode()))
