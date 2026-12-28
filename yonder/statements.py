"""Recognize declarations only between genuine address frames, never by interpreting prose as IDs."""
import json
import re

from .store import Problem


INVALID = ('invalid_relation', 'use each named role once with a matching reference; only resident definitions accept claims')
OPEN = '（'.encode()
COLON = '：'.encode()
CLOSE = '）'.encode()
DELIMITER = re.compile(COLON + b'|' + CLOSE)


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
        self.started = False

    def punctuation(self, raw):
        # An opening parenthesis alone can also introduce an ordinary aside, e.g. K（旧称）.
        if self.roles is None:
            take = min(len(raw), len(OPEN) - len(self.gap))
            self.gap.extend(raw[:take])
            if not OPEN.startswith(self.gap):
                self.head = None
                return
            if self.gap != OPEN:
                return
            info = definition(self.db, self.head)
            self.roles = info['roles']
            self.builtin = info['creator'] is None
            self.width = len(OPEN) + max(len(key.encode()) for key in self.roles) + len(COLON)
            raw = raw[take:]
        if not self.started:
            # Only the first delimiter matters. Even a misspelled, overlong role
            # followed by a colon is a malformed claim, not an ordinary aside.
            delimiter = DELIMITER.search(self.gap[-2:] + raw)
            if delimiter and delimiter[0] == CLOSE:
                self.head = self.roles = None
                return
            self.started = bool(delimiter)
            if not self.started and len(self.gap) + len(raw) > self.width:
                self.gap[:] = (self.gap + raw)[-self.width-1:]
                return
        self.gap.extend(raw[:self.width + 1 - len(self.gap)])
        if self.gap.startswith(CLOSE):
            if self.roles.keys() != self.bindings.keys():
                raise Problem(*INVALID)
            self.db.execute(f'INSERT INTO {self.db.schema}.claims VALUES(?,?,?,?)',
                            (self.event, self.at, self.head, json.dumps(self.bindings)))
            self.head = self.roles = None
            self.started = False
        elif len(self.gap) > self.width:
            raise Problem(*INVALID)

    def feed(self, raw, ref, offset):
        if self.head:
            if not ref:
                self.punctuation(raw)
                return
            if self.started:
                label = self.gap.decode()
                if self.builtin or not label.startswith('，' if self.bindings else '（') or not label.endswith('：'):
                    raise Problem(*INVALID)
                name = label[1:-1]
                if name in self.bindings or not accepts(self.roles, name, ref):
                    raise Problem(*INVALID)
                self.bindings[name] = offset
                self.gap.clear()
                return
            self.head = self.roles = None
        if ref and ref.address[0] == 'K':
            if not hasattr(self, 'origin'):
                self.origin = tuple(self.db.execute('SELECT node_id,guild_id FROM genesis').fetchone())
            if ref.address[1:3] == self.origin:
                self.head, self.at = ref.address[3], offset
                self.bindings = {}
                self.gap.clear()

    def finish(self):
        if self.started:
            raise Problem(*INVALID)
