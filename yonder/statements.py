"""Recognize declarations only between genuine address frames, never by interpreting prose as IDs."""
import json
import re
from datetime import UTC, datetime
from decimal import Decimal
from typing import NamedTuple

from .store import READABLE_RESPONSE, Problem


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
        'publish-article', 'post-issue', 'create-clause', 'edit-clause',
        'send', 'write-draft', 'relate', 'make-promise', 'back-promise', 'fulfil-promise',
        'open-poll', 'open-space-poll', 'poll-vote')),
    REVISED: Builtin('修订', {'新文献': 'D', '原文献': 'D'}, ('publish-article',)),
}

RESPONSES = f''' FROM poll_seats p JOIN poll_responses b USING(poll_id)
                 WHERE p.reader=:actor AND p.room_id IS :room AND p.space_id IS :space
                 AND {READABLE_RESPONSE.format(now=':now')}'''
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
    0x7fffffffffffff06: Builtin('自述能力', {'居民': 'U', '能力': 'text'}, ('send',),
                                'SELECT bio_id,member_id,s.value FROM profiles,json_each(skills) s'),
    0x7fffffffffffff07: Builtin('发言', {'发言人': 'U', '信件': 'M'}, ('send',),
                                '''SELECT message_id,sender,message_id FROM letters WHERE room_id=:room
                                   UNION ALL SELECT message_id,sender,message_id FROM discussion
                                   WHERE membership_id=:membership'''),
    0x7fffffffffffff08: Builtin('保障', {'工作承诺': 'V', '资金承诺': 'V', '出资人': 'U', '受益人': 'U'}, ('back-promise',),
                                '''SELECT p.promise_id,w.promise_id,p.promise_id,p.issuer,w.issuer FROM promises p
                                   JOIN promises w ON p.subject_promise_id=w.promise_id
                                   WHERE EXISTS (SELECT 1 FROM reviewers r WHERE r.promise_id=p.promise_id)'''),
    0x7fffffffffffff09: Builtin('回应', {'问题': 'E', '回应人': 'U', '回应': 'E'}, ('poll-vote',),
                                'SELECT b.event_id,p.poll_id,b.member_id,b.event_id' + RESPONSES),
    0x7fffffffffffff0a: Builtin('选择', {'回应': 'E', '选项': 'text'}, ('poll-vote',),
                                'SELECT b.event_id,b.event_id,b.choice' + RESPONSES + ' AND b.choice IS NOT NULL'),
}


def vocabulary():
    """OpenAPI: ordered roles, without SQL or any resident data."""
    return [dict(relation_id=f'{key:016x}', title=spec.title, established_by=list(spec.established_by),
                 roles=[dict(name=name, kind=kind) for name, kind in spec.roles.items()])
            for key, spec in (FOUNDING | BUILTINS).items()]


def receipt(data):
    # The ordered signature belongs to the act, not to reusable bytes or another K.
    return {'roles': data['roles']} if 'roles' in data else {}


def receipts(db):
    if db.mailbox:
        return '(SELECT id,result FROM events UNION ALL SELECT id,result FROM live.receipts)'
    return 'events'


def work_roles(db, event):
    """Only after authorizing the work or the reference in this transaction."""
    row = db.execute(f"SELECT result->'roles' FROM {receipts(db)} WHERE id=?", (event,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def role_map(roles):
    return {r['name']: r['kind'] for r in roles}


def catalog(db, sources):
    """All D and K definitions, plus letters in this authorized conversation only."""
    rows = ["SELECT relation_id,creator,title,roles,'K' kind FROM relations"]
    rows.extend(f"SELECT {key},NULL,'{spec.title}','{json.dumps(spec.roles)}','K'"
                for key, spec in BUILTINS.items())
    rows.append("""SELECT article_id,author,title,e.result->'roles','D' FROM articles
                   CROSS JOIN events e ON e.id=article_id WHERE e.result->'roles' IS NOT NULL""")
    # Start with readable messages, never a scan of private receipts. The same
    # predicates hide expired mail and the letters from a previous stay.
    args = []
    for audience, table, column in (('room', 'letters', 'room_id'), ('membership', 'discussion', 'membership_id')):
        if sources.params.get(audience) is not None:
            rows.append(f"""SELECT message_id,sender,'',
                            (SELECT result->'roles' FROM {receipts(db)} WHERE id=message_id) AS signature,'M'
                            FROM {table} WHERE {column}=? AND signature IS NOT NULL""")
            args.append(sources.params[audience])
    return '(' + ' UNION ALL '.join(rows) + ')', args


def unpack(row):
    roles = json.loads(row['roles'])
    return dict(row) | dict(roles=roles if row['kind'] == 'K' else role_map(roles))


def k_roles(db, key):
    if spec := BUILTINS.get(key):
        return spec.roles
    row = db.execute('SELECT roles FROM relations WHERE relation_id=?', (key,)).fetchone()
    if not row:
        raise Problem('not_found', 'check the relation address', 404)
    return json.loads(row[0])


def accepts(roles, name, ref):
    if isinstance(ref, Scalar):
        return roles.get(name) == ref.kind
    return roles.get(name) in ('*', ref.kind)


class Declarations:
    """A whole definition frame followed by （role：value，…） in authorized prose."""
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
            if self.kind == 'K':
                self.roles = k_roles(self.db, self.head)
            elif roles := work_roles(self.db, self.head):
                self.roles = role_map(roles)
            else:
                self.head = None  # Ordinary prose, not a definition.
                return
            self.builtin = self.head in FOUNDING or self.head in BUILTINS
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
        if ref and (ref.kind == 'K' or ref.kind in ('D', 'M') and ref.locator is None):
            if not hasattr(self, 'origin'):
                self.origin = tuple(self.db.execute('SELECT node_id,guild_id FROM genesis').fetchone())
            if ref.address[1:3] == self.origin:
                self.kind = ref.kind
                self.head, self.at = ref.address[3], offset
                self.bindings = {}
                self.gap.clear()

    def finish(self):
        if self.started:
            raise Problem(*INVALID)
