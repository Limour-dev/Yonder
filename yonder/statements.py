"""Recognize declarations only between genuine address frames, never by interpreting prose as IDs."""
import json

from .store import Problem


INVALID = ('invalid_relation', 'use each named role once with a matching reference; only resident definitions accept claims')
OPEN = '（'.encode()
CLOSE = '）'.encode()


def definition(db, relation):
    row = db.execute('SELECT * FROM relations WHERE relation_id=?', (relation,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the relation address', 404)
    return dict(row) | dict(roles=json.loads(row['roles']))


def accepts(roles, name, ref):
    return roles.get(name) in ('*', ref.address[0])


class Declarations:
    """K（role：ref，role：ref）. Buffer only punctuation and one role across block boundaries."""
    def __init__(self, db, event):
        self.db, self.event = db, event
        self.head = None
        self.roles = None
        self.gap = bytearray()

    def feed(self, raw, ref, offset):
        if self.head:
            if not ref:
                # A closing delimiter can be followed by an arbitrarily long block of ordinary text.
                taken = min(len(raw), self.width + 1 - len(self.gap))
                self.gap.extend(raw[:taken])
                if self.roles is None:
                    if self.gap.startswith(OPEN):
                        info = definition(self.db, self.head)
                        if info['creator'] is None:
                            raise Problem(*INVALID)
                        self.roles = info['roles']
                        self.width = 6 + max(len(key.encode()) for key in self.roles)
                        self.gap.extend(raw[taken:taken + self.width + 1 - len(self.gap)])
                    elif not OPEN.startswith(self.gap):
                        self.head = None
                elif self.gap.startswith(CLOSE):
                    if self.roles.keys() != self.bindings.keys():
                        raise Problem(*INVALID)
                    self.db.execute(f'INSERT INTO {self.db.schema}.claims VALUES(?,?,?,?)',
                                    (self.event, self.at, self.head, json.dumps(self.bindings)))
                    self.head = self.roles = None
                if self.roles and len(self.gap) > self.width:
                    raise Problem(*INVALID)
                return
            if self.roles:
                label = self.gap.decode()
                if not label.startswith('，' if self.bindings else '（') or not label.endswith('：'):
                    raise Problem(*INVALID)
                name = label[1:-1]
                if name in self.bindings or not accepts(self.roles, name, ref):
                    raise Problem(*INVALID)
                self.bindings[name] = offset
                self.gap.clear()
                return
            self.head = None
        if ref and ref.address[0] == 'K':
            if not hasattr(self, 'origin'):
                self.origin = tuple(self.db.execute('SELECT node_id,guild_id FROM genesis').fetchone())
            if ref.address[1:3] == self.origin:
                self.head, self.at = ref.address[3], offset
                self.bindings, self.width = {}, len(OPEN)
                self.gap.clear()

    def finish(self):
        if self.roles:
            raise Problem(*INVALID)
