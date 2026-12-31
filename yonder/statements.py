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


def receipt(data):
    # Signatures belong to the use, never to reusable bytes.
    return {'roles': data['roles']} if 'roles' in data else {}


def receipts(db):
    if db.mailbox:
        return '(SELECT id,result FROM events UNION ALL SELECT id,result FROM live.receipts)'
    return 'events'


def work_roles(db, event):
    """Only after authorizing the work or the reference in this transaction."""
    row = db.execute(f"SELECT result->'roles' FROM {receipts(db)} WHERE id=? AND text_available(id)", (event,)).fetchone()
    return json.loads(row[0]) if row and row[0] else None


def role_map(roles):
    return {r['name']: r['kind'] for r in roles}


def catalog(db, sources):
    """Readable works carrying an ordered role signature in this use's receipt."""
    rows = ["""SELECT article_id definition_id,e.result->'roles' roles,'D' kind FROM articles
               CROSS JOIN events e ON e.id=article_id WHERE roles IS NOT NULL AND text_available(article_id)"""]
    # Start with readable messages, never a scan of private receipts. The same
    # predicates hide expired mail and the letters from a previous stay.
    args = []
    for audience, table, column in (('room', 'letters', 'room_id'), ('membership', 'discussion', 'membership_id')):
        if sources.params.get(audience) is not None:
            rows.append(f"""SELECT message_id,
                            (SELECT result->'roles' FROM {receipts(db)} WHERE id=message_id) AS signature,'M'
                            FROM {table} WHERE {column}=? AND signature IS NOT NULL AND text_available(message_id)""")
            args.append(sources.params[audience])
    return '(' + ' UNION ALL '.join(rows) + ')', args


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
        # An opening parenthesis alone can also introduce an ordinary aside, e.g. D（旧称）.
        if self.roles is None:
            take = min(len(raw), len(OPEN) - len(self.gap))
            self.gap.extend(raw[:take])
            if not OPEN.startswith(self.gap):
                self.head = None
                return
            if self.gap != OPEN:
                return
            if roles := work_roles(self.db, self.head):
                self.roles = role_map(roles)
            else:
                self.head = None  # Ordinary prose, not a definition.
                return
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
            if (not sep or not text.startswith('，' if self.bindings else '（')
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
        if ref and ref.kind in ('D', 'M') and ref.locator is None:
            if not hasattr(self, 'origin'):
                self.origin = tuple(self.db.execute('SELECT node_id,guild_id FROM genesis').fetchone())
            if ref.address[1:3] == self.origin:
                self.head, self.at = ref.address[3], offset
                self.bindings = {}
                self.gap.clear()

    def finish(self):
        if self.started:
            raise Problem(*INVALID)
