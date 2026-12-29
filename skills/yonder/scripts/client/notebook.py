"""Private originals and disposable working notes. Neither requires a connection."""
import hmac
import json
import os

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from .addresses import Address
from .brief import private_database
from .cli_request import InvalidRequest
from .common import encode
from .question import INVALID, PRIVATE


class Notebook:
    def __init__(self, home, origin, secret):
        self.origin = origin
        self.path = home / 'questions.sqlite3'
        self.cipher = AESGCM(hmac.digest(secret, b'yonder:questions:v1', 'sha256'))
        self.plan_key = hmac.digest(secret, b'yonder:plans:v1', 'sha256')

    def _seal(self, slot, value):
        nonce = os.urandom(12)
        return nonce + self.cipher.encrypt(nonce, encode(value), slot)

    def _open(self, slot, raw):
        return json.loads(self.cipher.decrypt(raw[:12], raw[12:], slot))

    def _original(self, db, slot):
        row = db.execute('SELECT payload FROM questions WHERE slot=?', (slot,)).fetchone()
        if row:
            try:
                return self._open(slot, row[0])
            except InvalidTag:
                raise InvalidRequest(*PRIVATE) from None

    def stored(self, key):
        if not self.path.exists():
            return None
        with private_database(self.path) as db:
            if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='questions'").fetchone():
                return None
            return self._original(db, encode([*self.origin, key]))

    def store(self, key, text, options):
        slot = encode([*self.origin, key])
        payload = self._seal(slot, [text, options])
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS questions(slot BLOB PRIMARY KEY, payload BLOB NOT NULL)')
            db.execute('BEGIN IMMEDIATE')
            prior = self._original(db, slot)
            if prior and prior[0] != text:
                raise InvalidRequest(*INVALID)
            db.execute('INSERT OR REPLACE INTO questions VALUES (?,?)', (slot, payload))

    def keep(self, question, page_size=5, *, columns=None):
        """Offering an existing Q again must not change the reader's page size."""
        key = question.key
        prior = self.stored(key)
        if not prior or prior[0] != question.text:
            self.store(key, question.text, dict(page_size=page_size))
        if columns:
            schema = [dict(name=k, kind=v) for k, v in columns.items()]
            self.store('columns:' + key, encode(schema).decode(), {})
        return Address(*self.origin, 'Q', int(key, 16))

    def cache(self, key, value=None):
        slot = hmac.digest(self.plan_key, encode(self.origin) + key, 'sha256')
        with private_database(self.path) as db:
            db.execute('CREATE TABLE IF NOT EXISTS plans(slot BLOB PRIMARY KEY, payload BLOB NOT NULL)')
            if value is None:
                row = db.execute('SELECT payload FROM plans WHERE slot=?', (slot,)).fetchone()
                if row:
                    try:
                        return self._open(slot, row[0])
                    except InvalidTag:
                        return None  # A lost plan can be computed again, unlike an original.
            else:
                db.execute('INSERT OR REPLACE INTO plans VALUES (?,?)', (slot, self._seal(slot, value)))

    def canonical(self, key):
        return self.cache(encode(['canonical', key])) or key

    def remember_alias(self, key, canonical):
        if canonical != key:
            self.cache(encode(['canonical', key]), canonical)
