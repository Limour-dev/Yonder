"""Recognize declarations only between genuine address frames, never by interpreting prose as IDs."""
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

from .store import Problem


INVALID = ('invalid_relation', 'use each named role once with a matching reference; only resident definitions accept claims')
OPEN = '（'.encode()
COLON = '：'.encode()
CLOSE = '）'.encode()
DELIMITER = re.compile(COLON + b'|' + CLOSE)
SCALARS = {'number', 'text', 'time'}
LITERAL = re.compile(r"(?:TIMESTAMP )?'(?:[^'\x00]|'')*'|[+-]?[0-9]+(?:\.[0-9]+)?")


class Scalar(NamedTuple):
    kind: str
    literal: str

    def wire(self):
        return self.literal.encode()


def scalar(value):
    if not LITERAL.fullmatch(value):
        raise Problem(*INVALID)
    if value.startswith("'"):
        return Scalar('text', value)
    if value.startswith('TIMESTAMP '):
        stamp = value[11:-1]
        if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-](?:[01]\d|2[0-3]):[0-5]\d)', stamp):
            try:
                utc = datetime.fromisoformat(stamp).astimezone(UTC)
                return Scalar('time', "TIMESTAMP '" + utc.isoformat().replace('+00:00', 'Z') + "'")
            except (ValueError, OverflowError):
                pass
        raise Problem(*INVALID)
    number = format(Decimal(value), 'f')
    if '.' in number:
        number = number.rstrip('0').rstrip('.')
    return Scalar('number', '0' if number == '-0' else number)


class Builtin(NamedTuple):
    title: str
    roles: dict[str, str]
    # Possible sources of new facts, not postconditions or access grants.
    established_by: tuple[str, ...]
    sql: str = ''


PUBLISHED, MENTIONED, REVISED = 1, 2, 3
FOUNDING = {
    PUBLISHED: Builtin('发表', {'作者': 'U', '文献': 'D'}, ('publish-article',)),
    MENTIONED: Builtin('提及', {'出处': '*', '目标': '*'}, (
        'publish-article', 'publish-profile', 'post-issue', 'edit-issue', 'create-clause', 'edit-clause',
        'send', 'send-space', 'write-draft', 'relate', 'make-promise', 'back-promise', 'fulfil-promise',
        'open-poll', 'open-space-poll', 'poll-vote')),
    REVISED: Builtin('修订', {'新文献': 'D', '原文献': 'D'}, ('publish-article',)),
}

# The upper end of the K namespace names derived views, not event IDs.
# These definitions live in the reader so existing guilds need no backfill.
BUILTINS = {
    0x7fffffffffffff01: Builtin('张贴', {'居民': 'U', '告示': 'I'}, ('post-issue',),
                                'SELECT revision_id,author,issue_id FROM issues'),
    0x7fffffffffffff02: Builtin('签署', {'签署人': 'U', '承诺': 'V'}, ('make-promise', 'back-promise'),
                                'SELECT promise_id,issuer,promise_id FROM promises'),
    0x7fffffffffffff03: Builtin('展示', {'告示': 'I', '承诺': 'V'}, ('attach-promise', 'make-promise'),
                                'SELECT promise_id,issue_id,promise_id FROM promise_links'),
    0x7fffffffffffff04: Builtin('引据', {'原承诺': 'V', '新承诺': 'V'}, ('make-promise', 'back-promise'),
                                'SELECT promise_id,subject_promise_id,promise_id FROM promises WHERE subject_promise_id IS NOT NULL'),
    0x7fffffffffffff05: Builtin('指定确认', {'资金承诺': 'V', '确认人': 'U'}, ('back-promise',),
                                'SELECT promise_id,promise_id,member_id FROM reviewers'),
    0x7fffffffffffff06: Builtin('自述能力', {'居民': 'U', '能力': 'text'}, ('publish-profile',),
                                'SELECT bio_id,member_id,s.value FROM profiles,json_each(skills) s'),
    0x7fffffffffffff07: Builtin('发言', {'发言人': 'U', '信件': 'M'}, ('send', 'send-space'),
                                '''SELECT message_id,sender,message_id FROM letters WHERE room_id=:room
                                   UNION ALL SELECT message_id,sender,message_id FROM discussion
                                   WHERE membership_id=:membership'''),
    0x7fffffffffffff08: Builtin('保障', {'工作承诺': 'V', '资金承诺': 'V', '出资人': 'U', '受益人': 'U'}, ('back-promise',),
                                '''SELECT p.promise_id,w.promise_id,p.promise_id,p.issuer,w.issuer FROM promises p
                                   JOIN promises w ON p.subject_promise_id=w.promise_id
                                   WHERE EXISTS (SELECT 1 FROM reviewers r WHERE r.promise_id=p.promise_id)'''),
}


def vocabulary():
    """OpenAPI: ordered roles, without SQL or any resident data."""
    return [dict(relation_id=f'{key:016x}', title=spec.title, established_by=list(spec.established_by),
                 roles=[dict(name=name, kind=kind) for name, kind in spec.roles.items()])
            for key, spec in (FOUNDING | BUILTINS).items()]


def catalog():
    # Only fixed schema literals, never resident values, enter this SQL.
    rows = (f"SELECT {key} relation_id,NULL creator,'{spec.title}' title,'{json.dumps(spec.roles)}' roles"
            for key, spec in BUILTINS.items())
    return '(SELECT * FROM relations UNION ALL ' + ' UNION ALL '.join(rows) + ')'


def definition(db, relation):
    if spec := BUILTINS.get(relation):
        return dict(relation_id=relation, creator=None, title=spec.title, roles=spec.roles)
    row = db.execute('SELECT * FROM relations WHERE relation_id=?', (relation,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the relation address', 404)
    return dict(row) | dict(roles=json.loads(row['roles']))


def accepts(roles, name, ref):
    if isinstance(ref, Scalar):
        return roles.get(name) == ref.kind
    return roles.get(name) in ('*', ref.address[0])


class Declarations:
    """K（role：value，…）. Address frames are always indexed by their original byte offsets."""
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
            self.mixed = bool(SCALARS.intersection(self.roles.values()))
            self.quoted = False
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
        if self.mixed and self.started:
            # A quoted scalar may itself contain commas, closing parentheses and doubled quotes.
            start = len(self.gap)
            self.gap.extend(raw)
            for mark in re.finditer(b"'|" + CLOSE, self.gap[max(0, start-2):]):
                end = max(0, start-2) + mark.end()
                if end <= start:
                    continue
                if mark[0] == b"'":
                    self.quoted = not self.quoted
                elif not self.quoted:
                    self.consume(self.gap[:end].decode(), None, None)
                    break
            return
        self.gap.extend(raw[:self.width + 1 - len(self.gap)])
        if self.gap.startswith(CLOSE):
            self.consume('）', None, None)
        elif len(self.gap) > self.width:
            raise Problem(*INVALID)

    def consume(self, text, ref, offset):
        # Values in the claim index are either integer frame offsets or typed literal strings.
        while text != '）':
            name, sep, rest = text[1:].partition('：')
            if (self.builtin or not sep or not text.startswith('，' if self.bindings else '（')
                    or name in self.bindings or name not in self.roles):
                raise Problem(*INVALID)
            if not rest and ref and accepts(self.roles, name, ref):
                self.bindings[name] = offset
                self.gap.clear()
                return
            value = LITERAL.match(rest)
            if not value or not accepts(self.roles, name, literal := scalar(value[0])):
                raise Problem(*INVALID)
            self.bindings[name] = literal.literal
            text = rest[value.end():]
        if ref or self.roles.keys() != self.bindings.keys():
            raise Problem(*INVALID)
        self.db.execute(f'INSERT INTO {self.db.schema}.claims VALUES(?,?,?,?)',
                        (self.event, self.at, self.head, json.dumps(self.bindings)))
        self.head = self.roles = None
        self.started = False

    def feed(self, raw, ref, offset):
        if self.head:
            if not ref:
                self.punctuation(raw)
                return
            if self.started:
                self.consume(self.gap.decode(), ref, offset)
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
