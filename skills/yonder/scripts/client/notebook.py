"""Private Q/C originals and chosen pins are documents. Plans and signatures are cache."""
import hashlib
import hmac
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from . import documents
from .addresses import Address
from .cache import private, private_database
from .cli_request import InvalidRequest
from .common import encode
from .question import INVALID, PRIVATE


class Notebook:
    def __init__(self, home, origin, secret):
        self.origin = origin
        self.folder = home / 'originals'
        self.path = home / 'cache/plans.sqlite3'
        self.cipher = AESGCM(hmac.digest(secret, b'yonder:questions:v1', 'sha256'))
        self.plan_key = hmac.digest(secret, b'yonder:plans:v1', 'sha256')

    def _seal(self, slot, value):
        nonce = os.urandom(12)
        return nonce + self.cipher.encrypt(nonce, encode(value), slot)

    def _open(self, slot, raw):
        return json.loads(self.cipher.decrypt(raw[:12], raw[12:], slot))

    def _read(self, path, slot):
        raw = documents.read(path)
        if raw is not None:
            try:
                return self._open(slot, raw)
            except (ValueError, InvalidTag):
                raise InvalidRequest(*PRIVATE) from None

    def _file(self, key):
        slot = encode([*self.origin, key])
        suffix = '.command' if key.startswith('C:') else '.question'
        return self.folder / (hashlib.sha256(slot).hexdigest() + suffix), slot

    def stored(self, key):
        return self._read(*self._file(key))

    def store(self, key, text, options):
        path, slot = self._file(key)
        try:
            documents.save(path, self._seal(slot, [text, options]))
        except FileExistsError:
            prior = self._read(path, slot)
            if not prior or prior[0] != text:
                raise InvalidRequest(*INVALID)

    def keep(self, question, page_size=5, *, columns=None):
        key = question.key
        prior = self.stored(key)
        if not prior or prior[0] != question.text:
            self.store(key, question.text, dict(page_size=page_size))
        if columns:
            self.cache(encode(['columns', key]), [dict(name=k, kind=v) for k, v in columns.items()])
        return Address(*self.origin, 'Q', int(key, 16))

    def _pin_index(self, *parts):
        return hmac.digest(self.plan_key, encode(['pins', *self.origin, *parts]), 'sha256').hex()

    def pin(self, address, role, kind=None, title=None, *, beside=None):
        owner = self._pin_index(beside.stable) if beside else self._pin_index()
        value = [address.stable, role, kind, title] if title is not None else None
        return self._save_pin(owner, self._pin_index(address.stable, role), value)

    def carry(self, frame, *, release=False):
        return self._save_pin(self._pin_index('carried'), self._pin_index(frame), None if release else frame)

    def _save_pin(self, owner, slot, value):
        path = self.folder / f'{owner}-{slot}.pin'
        if value is None:
            if documents.read(path) is None:
                return False
            path.unlink()
        else:
            documents.save(path, self._seal(path.name.encode(), value), replace=True)
        return True

    def pins(self, kind=None, *, beside=None):
        owner = self._pin_index(beside.stable) if beside else self._pin_index()
        return [item for item in self._load_pins(owner) if kind in (None, '*') or item[2] in (kind, '*')]

    def carried(self):
        return self._load_pins(self._pin_index('carried'))

    def _load_pins(self, owner):
        if not self.folder.exists():
            return []
        private(self.folder, directory=True)
        paths = sorted(self.folder.glob(owner + '-*.pin'), key=lambda path: path.lstat().st_mtime_ns)
        return [pin for path in paths if (pin := self._read(path, path.name.encode())) is not None]

    def cache(self, key, value=None):
        slot = hmac.digest(self.plan_key, encode(self.origin) + key, 'sha256')
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS plans(slot BLOB PRIMARY KEY, payload BLOB NOT NULL)')
            if value is None:
                row = db.execute('SELECT payload FROM plans WHERE slot=?', (slot,)).fetchone()
                if row:
                    try:
                        return self._open(slot, row[0])
                    except (ValueError, InvalidTag):
                        return None
            else:
                db.execute('INSERT OR REPLACE INTO plans VALUES (?,?)', (slot, self._seal(slot, value)))

    def canonical(self, key):
        return self.cache(encode(['canonical', key])) or key

    def remember_alias(self, key, canonical):
        if canonical != key:
            self.cache(encode(['canonical', key]), canonical)
