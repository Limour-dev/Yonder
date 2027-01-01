"""Single-writer, memory-only member-to-member transfers. Never use event receipts or wait sources."""
from base64 import b64decode, b64encode
from collections import deque
from dataclasses import dataclass, field
from hashlib import sha256
import secrets
from time import monotonic

from .common import RELAY_BLOCK, RELAY_KEY
from .store import Problem
TTL = 300_000
GRACE = 30_000
WINDOW = 4
GONE = ('relay_gone', 'transfer unavailable or expired; do not reclaim', 410)
CONFLICT = ('relay_conflict', 'check operation, offset and contents; do not restart', 409)
BUSY = ('relay_full', 'transfer quota exhausted', 429)


def validate(action, data, key):
    if key != RELAY_KEY:
        raise Problem('invalid_fields', 'check relay identifiers')


def transient(call, relays):
    if relays is None:
        raise Problem('unavailable', 'use a running node', 503)
    return relays.handle(call)


def credentials(call, sender, recipient):
    rows = call.db.execute('''SELECT id FROM credentials WHERE member_id IN (?,?)
                            AND purpose=0 AND revoked_at IS NULL ORDER BY member_id''', (sender, recipient))
    pair = tuple(row[0] for row in rows)
    if len(pair) != 2:
        raise Problem('not_found', 'choose another member by ID', 404)
    return pair


def tick():
    return int(monotonic() * 1000)


@dataclass
class Transfer:
    sender: int
    recipient: int
    credentials: tuple
    size: int
    upload: str
    issued: int
    expires_at: int
    transfer: str = field(default_factory=lambda: secrets.token_hex(16))
    download: str | None = None
    sent: int = 0
    ack: int = 0
    prefix: object = field(default_factory=sha256)
    offered: int = 0
    last: tuple | None = None
    digest: object = field(default_factory=sha256)
    file_hash: str | None = None
    blocks: deque = field(default_factory=deque)
    upload_until: int = 0
    active_until: int = 0
    closed: str | None = None

    def close(self, reason):
        # Keep only a bounded tombstone for lost create/finish/complete responses.
        self.closed = reason
        self.blocks.clear()
        self.digest = self.last = None
        if reason != 'complete':
            self.file_hash = None

    def authorize(self, call):
        try:
            if credentials(call, self.sender, self.recipient) != self.credentials:
                raise Problem(*GONE)
        except Problem:
            self.close('restricted')
            raise

    def info(self):
        return dict(transfer=self.transfer, size=self.size, received=self.sent, expires_at=self.expires_at,
                    sender=self.sender, recipient=self.recipient, claimed=bool(self.download),
                    uploaded=bool(self.file_hash))

    def push(self, data):
        offset, check = data['offset'], data['block_hash']
        if data['operation'] == 'push':
            try:
                block = b64decode(data['block'], validate=True)
            except ValueError:
                raise Problem(*CONFLICT) from None
            if (not block or len(block) != min(RELAY_BLOCK, self.size - offset) or
                    sha256(block).hexdigest() != check):
                raise Problem(*CONFLICT)
        if self.last == (offset, check):
            return self.position()
        if offset != self.sent or self.file_hash or offset >= self.size:
            raise Problem(*CONFLICT)
        if self.full():
            return dict(wait=True, received=self.sent)
        if data['operation'] == 'push':
            self.digest.update(block)
            self.blocks.append((block, check))
            self.last = offset, check
            self.sent += len(block)
        return self.position()

    def position(self):
        # Tell the sender to probe for credit before sending another block.
        return dict(received=self.sent, full=self.full())

    def full(self):
        # Bound queued bytes, not the length of a file flowing through the window.
        return len(self.blocks) >= (WINDOW if self.download else 32)

    def pull(self, offset):
        # The next request commits only the last block actually offered. A lost
        # response can repeat that offer, never seek into acknowledged history.
        if offset == self.offered and offset > self.ack:
            self.prefix.update(self.blocks.popleft()[0])
            self.ack = offset
        elif offset != self.ack:
            raise Problem(*CONFLICT)
        if self.blocks:
            block, check = self.blocks[0]
            self.offered = offset + len(block)
            return dict(offset=offset, block=b64encode(block).decode(), block_hash=check)
        if self.file_hash:
            return dict(offset=offset, file_hash=self.file_hash)
        return dict(offset=offset, wait=True)

    def step(self, actor, data, now):
        op, secret = data['operation'], data.get('secret')
        if op == 'revoke' and actor == self.sender and self.closed in (None, 'revoke'):
            self.close(op)
            return dict(revoked=True)
        if op == 'claim' and actor == self.recipient and not self.closed and (self.sent or self.file_hash):
            # Rebind only this recipient. A crash may leave one saved but
            # unacknowledged block. Never discard it on a claim alone.
            offset = data.get('offset', 0)
            if offset not in (self.ack, self.offered):
                raise Problem(*CONFLICT)
            prefix = self.prefix.copy()
            if offset > self.ack:
                prefix.update(self.blocks[0][0])
            if (offset or 'prefix_hash' in data) and data.get('prefix_hash') != prefix.hexdigest():
                raise Problem(*CONFLICT)
            self.download = secret
            return self.info()
        if actor == self.sender and self.upload == secret:
            if op == 'finish' and self.closed in (None, 'complete'):
                if not self.file_hash:
                    if self.sent != self.size or self.digest.hexdigest() != data['file_hash']:
                        raise Problem(*CONFLICT)
                    self.file_hash = data['file_hash']
                    self.digest = None
                if data['file_hash'] != self.file_hash:
                    raise Problem(*CONFLICT)
                return self.info()
            if not self.closed and not self.file_hash:
                if op in ('push', 'probe'):
                    result = self.push(data)
                    self.upload_until = now + GRACE
                    return result
                if op == 'abort':
                    self.close(op)
                    return dict(aborted=True)
        if actor == self.recipient and self.download and self.download == secret:
            if op == 'complete' and self.closed in (None, 'complete'):
                if self.ack != self.size or self.file_hash != data['file_hash']:
                    raise Problem(*CONFLICT)
                self.close(op)
                return dict(complete=True)
            if not self.closed:
                if op == 'pull':
                    return self.pull(data['offset'])
                if op == 'abort':
                    self.close(op)
                    return dict(aborted=True)
        raise Problem(*GONE)


class Relays:
    def __init__(self):
        self.boot = secrets.token_hex(16)
        self.entries = {}

    def sweep(self):
        now = tick()
        for name, item in list(self.entries.items()):
            if now >= max(item.issued + TTL, item.active_until):
                del self.entries[name]
            elif not item.closed and not item.file_hash and now >= item.upload_until:
                item.close('expired')

    def handle(self, call):
        self.sweep()
        now, actor, data = tick(), call.actor, call.data
        op = data['operation']
        if op == 'prepare':
            # Bound create retries to this node lifetime without reading anyone's mail.
            return dict(boot=self.boot, issued=now)
        if op == 'list':
            items = []
            for item in self.entries.values():
                if item.closed or not (actor == item.sender or
                                       actor == item.recipient and (item.sent or item.file_hash)):
                    continue
                try:
                    item.authorize(call)
                except Problem:
                    continue  # A revoked transfer does not hide unrelated files.
                items.append(item.info())
            return dict(items=items)
        if op == 'create':
            if data['boot'] != self.boot or not 0 <= now - data['issued'] < GRACE:
                raise Problem(*GONE)
            peer = data['peer_id']
            pair = credentials(call, actor, peer)
            for entry in self.entries.values():
                if entry.sender == actor and entry.upload == data['secret']:
                    if entry.closed or (entry.recipient, entry.size, entry.issued) != (peer, data['size'], data['issued']):
                        raise Problem(*CONFLICT)
                    entry.authorize(call)
                    return entry.info()
            active = [v for v in self.entries.values() if not v.closed]
            if len(self.entries) >= 256 or len(active) >= 32:
                raise Problem(*BUSY)
            if sum(v.sender == actor for v in active) >= 4:
                raise Problem(*BUSY)
            item = Transfer(actor, peer, pair, data['size'], data['secret'], data['issued'],
                            call.now + TTL - (now - data['issued']), upload_until=now + GRACE)
            self.entries[item.transfer] = item
            return item.info()
        item = self.entries.get(data['transfer'])
        if not item or actor not in (item.sender, item.recipient):
            raise Problem(*GONE)
        item.authorize(call)
        progress = item.sent, item.ack
        result = item.step(actor, data, now)
        if progress != (item.sent, item.ack):
            item.active_until = now + TTL
            item.expires_at = call.now + TTL
        return result
