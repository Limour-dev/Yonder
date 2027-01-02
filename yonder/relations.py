"""Reader-scoped inputs for Q. Only a work can define a resident predicate."""
import json
from datetime import UTC, datetime
from typing import NamedTuple

from . import experience, mentions, references, rights, statements
from .codes import ACTION, ACTIONS, TRANSFER
from .store import READABLE_RESPONSE, Problem


class View(NamedTuple):
    roles: dict[str, str]
    sql: str = ''  # First column identifies the source event, then one value per role.


PUBLISHED, MENTIONED, REVISED = '发表', '提及', '修订'
RESPONSES = (READABLE_RESPONSE.format(actor=':actor', now=':now') +
             ' AND p.room_id IS :room AND p.space_id IS :space')
# Both ends are checked by manuscripts.VISIBLE, including personal grants.
DRAFTS = {
    '执笔': View({'作者': 'U', '手稿': 'F'}, 'SELECT draft_id,author_id,draft_id FROM readable_drafts'),
    '续写': View({'新手稿': 'F', '原手稿': 'F'}, 'SELECT draft_id,draft_id,parent_draft_id FROM continuations'),
    '引用手稿': View({'手稿': 'F', '所引手稿': 'F', '所引位置': 'F'},
                     'SELECT draft_id,draft_id,source_id,source_id,paragraph FROM citations'),
    '取材': View({'文献': 'D', '手稿': 'F', '所引位置': 'F'},
                 'SELECT article_id,article_id,draft_id,draft_id,paragraph FROM publications'),
}
# Unlike prose, these facts have no text to recover. Never pass through a raw
# relation name or expose sequence numbers, credentials or request material.
IDENTITY = {
    '自身': View({'主体': 'U'}, 'SELECT id,id FROM members WHERE id=:actor'),
    '自身余额': View({'主体': 'U', '可用': 'text'}, '''SELECT m.id,m.id,coalesce(b.available,'0')
                  FROM members m LEFT JOIN balances b ON b.id=m.id WHERE m.id=:actor'''),
    '随身余额': View({'物品': 'O', '可用': 'text'}, '''SELECT o.id,o.id,coalesce(b.available,'0')
                  FROM custody o LEFT JOIN balances b ON b.id=o.id WHERE o.holder=:actor'''),
    '公会主体': View({'主体': 'U'}, 'SELECT host_u,host_u FROM world'),
    '公开主体': View({'主体': 'U'}, 'SELECT id,id FROM members'),
    '我的行动': View({'主体': 'U', '事件': 'E'},
                   'SELECT id,actor,id FROM events WHERE actor=:actor ORDER BY sequence'),
    '我的邀请': View({'发行人': 'U', '发行事件': 'E', '状态': 'text'},
                   '''SELECT i.issued_event,i.issuer,i.issued_event,s.state FROM invitations i
                      JOIN invite_status s ON s.invite_id=i.id WHERE i.issuer=:actor'''),
}
# Restrict rows before Q joins, counts and provenance are evaluated.
PLACES = {
    '权利来信': View({'空间': 'S', '权利': 'text', '寄件人': 'U', '信件': 'M'}, '''SELECT message_id,space_id,to_right,sender,message_id
        FROM readable_right_letters WHERE reader=:actor AND sender<>:actor AND text_available(message_id)'''),
    '空间来信': View({'空间': 'S', '寄件人': 'U', '信件': 'M'}, '''SELECT message_id,space_id,sender,message_id
        FROM readable_space_letters WHERE reader=:actor'''),
    '可读来信': View({'收件人': 'U', '寄件人': 'U', '信件': 'M'}, '''SELECT d.message_id,d.recipient,d.sender,d.message_id
        FROM deliveries d JOIN readers r ON d.stream=r.room_id WHERE r.member_id=:actor'''),
    '未读来信': View({'寄件人': 'U', '信件': 'M'}, '''SELECT message_id,sender,message_id FROM unread_mail
        WHERE member_id=:actor'''),
    '公开来信': View({'收件人': 'U', '寄件人': 'U', '信件': 'M'}, '''SELECT message_id,space_id,sender,message_id
        FROM space_letters JOIN world_interior USING(space_id)'''),
    '空间开放': View({'空间':'S', '文献':'D'}, "SELECT article_id,subject,article_id FROM work_paths WHERE reader=:actor AND doorway='S'"),
    '物品开放': View({'物品':'O', '文献':'D'}, "SELECT article_id,subject,article_id FROM work_paths WHERE reader=:actor AND doorway='O'"),
    '个人开放': View({'主体':'U', '文献':'D'}, "SELECT article_id,subject,article_id FROM work_paths WHERE reader=:actor AND doorway='U'"),
    '我持有': View({'物品': 'O'}, 'SELECT id,id FROM custody WHERE holder=:actor'),
    '进入资格': View({'空间': 'S', '主体': 'U'}, '''SELECT space_id,space_id,member_id FROM accessible WHERE space_id IN
        (SELECT space_id FROM accessible WHERE member_id=:actor)'''),
    '内部': View({'外部': '*', '空间': 'S'}, f'''SELECT space_id,kind,space_id,space_id FROM spaces JOIN entities ON id=space_id
        WHERE space_id IN ({rights.KNOWN})'''.replace('?1', ':actor')),
    '可进入': View({'空间': 'S'}, 'SELECT space_id,space_id FROM accessible WHERE member_id=:actor'),
    '我的权利': View({'资源': '*', '权利': 'text'}, f'''SELECT DISTINCT resource,kind,resource,permission
        FROM ({rights.EFFECTIVE}) JOIN entities ON id=resource
        UNION SELECT space_id,'S',space_id,'manage' FROM ({rights.MANAGED})'''.replace('?1', ':actor')),
    '陈列': View({'空间': 'S', '目标': '*'}, '''SELECT seq,space_id,reference FROM placements
        WHERE space_id IN (SELECT space_id FROM accessible WHERE member_id=:actor)'''),
}
# Event, writer, then one value per role. Optional edges are separate relations:
# an unknown place or recipient must never turn into a made-up address.
ROUTES = f'''SELECT g.granted_event,g.issuer_u,g.subject,g.resource,g.acquire
    FROM live_grants g WHERE g.permission='enter' AND (g.issuer_u=?1 OR
    g.seq IN (SELECT seq FROM ({rights.EFFECTIVE})) OR g.resource IN (SELECT space_id FROM ({rights.MANAGED})))'''.replace('?1', ':actor')
EXPERIENCES = {
    '物品履历': View({'物品': 'O', '事件': 'E', '行动': 'text', '时间': 'time'},
        f'SELECT event_id,actor_id,subject,event_id,action,at FROM ({experience.MOVEMENTS})'),
    '物品移动': View({'物品': 'O', '事件': 'E', '行动': 'text', '行动人': 'U', '时间': 'time', '空间': 'S'},
        f'''SELECT event_id,actor_id,subject,event_id,action,actor_id,at,space_id FROM ({experience.MOVEMENTS})
            WHERE space_id IS NOT NULL AND actor_id IS NOT NULL'''),
    '物品交接': View({'物品': 'O', '事件': 'E', '行动人': 'U', '接收人': 'U', '时间': 'time'},
        f'''SELECT event_id,actor_id,subject,event_id,actor_id,member_id,at FROM ({experience.MOVEMENTS})
            WHERE member_id IS NOT NULL AND actor_id IS NOT NULL AND action IN ({ACTION['send']},{ACTION['invite']},
            {ACTION['unfix-object']}) AND key_id IS NOT subject'''),
    '历史说明': View({'对象': '*', '署名': 'U', '版本': 'E', '时间': 'time', '说明': 'text', '状态': 'text'},
        '''SELECT c.event_id,e.actor,t.kind,c.subject_id,e.actor,c.event_id,e.created_at,
           CASE WHEN text_available(c.event_id) THEN expanded_text(x.root_id,o.content) ELSE '' END,
           CASE WHEN c.expression IS NULL THEN '撤下' WHEN text_available(c.event_id) THEN '可读' ELSE '消逝' END
           FROM selections c JOIN events e ON e.id=c.event_id JOIN entities t ON t.id=c.subject_id
           LEFT JOIN expressions x ON x.event_id=c.expression LEFT JOIN originals o ON o.event_id=x.root_id'''),
    '固定历史': View({'物品': 'O', '空间': 'S', '行动人': 'U', '事件': 'E', '时间': 'time', '行动': 'text'},
        f'''SELECT e.id,e.actor,e.object_id,coalesce(f.result->>'space_id',(SELECT space_id FROM world_interior)),
                   e.actor,e.id,e.created_at,e.action FROM events e JOIN events f ON f.id=(
                SELECT id FROM events WHERE action={ACTION['fix-object']} AND object_id=e.object_id
                AND sequence<=e.sequence ORDER BY sequence DESC LIMIT 1)
            WHERE e.action IN ({ACTION['fix-object']},{ACTION['unfix-object']})'''),
    '基金收支': View({'基金': 'O', '事件': 'E', '时间': 'time', '用途': 'text', '金额': 'number', '来源': '*', '去向': 'value'},
        f'''SELECT event_id,actor_u,fund,event_id,created_at,kind,amount_g,source_kind,source,destination_kind,destination
            FROM ({experience.LEDGER})'''),
    '基金支持': View({'基金': 'O', '资金承诺': 'V', '工作承诺': 'V', '金额': 'number', '时间': 'time'},
        f'''SELECT t.event_id,t.actor_u,t.fund,t.reference,p.subject_promise_id,t.amount_g,t.created_at
            FROM ({experience.LEDGER}) t JOIN promises p ON p.promise_id=t.reference
            WHERE t.kind=17 AND (p.space_id IS NULL OR p.space_id IN ({rights.ACCESSIBLE}) OR EXISTS
            (SELECT 1 FROM parties WHERE promise_id=p.promise_id AND member_id=?1))'''.replace('?1', ':actor')),
    '固定': View({'物品': 'O', '钥匙': 'O', '状态': 'text'}, '''SELECT k.id,e.actor,f.object_id,k.id,
        iif(f.object_id IN (SELECT object_id FROM fixed),'固定','解开') FROM fastenings f JOIN custody k ON k.id=f.key_id
        JOIN events e ON e.id=k.id WHERE k.holder=:actor OR f.object_id IN (SELECT id FROM custody WHERE holder=:actor
        UNION SELECT id FROM floor JOIN accessible USING(space_id) WHERE member_id=:actor)'''),
    '空间通路': View({'经由': 'S', '空间': 'S', '一次性': 'number'}, ROUTES + ' AND g.via'),
    '物品通行证': View({'物品': 'O', '空间': 'S', '一次性': 'number'}, ROUTES + ' AND NOT g.via AND g.subject IN (SELECT id FROM custody)'),
    '个人通路': View({'主体': 'U', '空间': 'S', '一次性': 'number'}, ROUTES + ' AND NOT g.via AND g.subject IN (SELECT id FROM identities)'),
    '文献版本': View({'文献': 'D', '版本': 'E'}, '''SELECT article_id,author,article_id,article_id FROM published JOIN readable_works USING(article_id)
        WHERE reader=:actor AND text_available(article_id)'''),
    '原文复用': View({'使用': 'E', '另一次使用': 'E', '用途': 'text', '另一用途': 'text'},
        f'''WITH uses AS ({experience.PUBLIC_USES} UNION SELECT x.root_id,x.event_id,x.author,e.created_at,
            CASE x.audience WHEN 'channel' THEN 'message' WHEN 'response' THEN 'response' WHEN 'grant' THEN 'draft'
            WHEN 'selected' THEN 'description' WHEN 'terms' THEN iif(x.destination=x.event_id,'signature','delivery') ELSE 'article' END,
            iif(x.audience IN ('terms','response'),x.destination,x.event_id)
            FROM expressions x JOIN events e ON e.id=x.event_id WHERE x.author=:actor
                OR x.event_id IN (SELECT article_id FROM readable_works WHERE reader=:actor)
                OR x.event_id IN (SELECT message_id FROM readable_letters WHERE reader=:actor)
                OR x.event_id IN (SELECT message_id FROM readable_space_letters WHERE reader=:actor)
                OR x.event_id IN (SELECT message_id FROM readable_right_letters WHERE reader=:actor)
                OR (x.audience='grant' AND x.event_id IN (SELECT resource FROM effective_rights WHERE permission='read' AND member_id=:actor))
                OR (x.audience='terms' AND x.destination IN (SELECT promise_id FROM promises WHERE space_id IN
                    (SELECT space_id FROM accessible WHERE member_id=:actor) OR promise_id IN (SELECT promise_id FROM parties WHERE member_id=:actor))))
            SELECT a.event_id,a.author,a.event_id,b.event_id,a.kind,b.kind
            FROM uses a JOIN uses b ON a.root_id=b.root_id AND a.event_id<>b.event_id'''),
}
VIEWS = {
    **EXPERIENCES,
    **IDENTITY,
    **PLACES,
    '可见历史': View({'主体': 'U', '事件': 'E'}, '''SELECT id,actor,id FROM events WHERE actor=:actor OR id IN
        (SELECT message_id FROM readable_letters WHERE reader=:actor) OR id IN (SELECT message_id FROM readable_space_letters WHERE reader=:actor)
        OR id IN (SELECT message_id FROM readable_right_letters WHERE reader=:actor)
        OR id IN (SELECT article_id FROM readable_works WHERE reader=:actor) OR id IN (SELECT event_id FROM selections) ORDER BY sequence'''),
    '当前描述': View({'署名': 'U', '版本': 'E'}, '''SELECT bio_id,author,bio_id FROM current_selection
        JOIN expressions ON event_id=bio_id WHERE text_available(bio_id)'''),
    '作品': View({'文献': 'D', '标题': 'text'}, '''SELECT article_id,article_id,title
        FROM published JOIN readable_works USING(article_id) WHERE reader=:actor AND text_available(article_id)'''),
    PUBLISHED: View({'作者': 'U', '文献': 'D'}, 'SELECT article_id,author,article_id FROM published JOIN readable_works USING(article_id) WHERE reader=:actor'),
    REVISED: View({'新文献': 'D', '原文献': 'D'}, '''SELECT expression,expression,target FROM expression_links WHERE predicate='修订'
        AND expression IN (SELECT article_id FROM readable_works WHERE reader=:actor)
        AND target IN (SELECT article_id FROM readable_works WHERE reader=:actor)'''),
    MENTIONED: View({'出处': '*', '目标': '*'}),
    **DRAFTS,
    '签署': View({'签署人': 'U', '承诺': 'V'}, 'SELECT promise_id,issuer,promise_id FROM promises'),
    '引据': View({'原承诺': 'V', '新承诺': 'V'},
                 'SELECT promise_id,subject_promise_id,promise_id FROM promises WHERE subject_promise_id IS NOT NULL'),
    '指定确认': View({'资金承诺': 'V', '确认人': 'U'}, 'SELECT promise_id,promise_id,member_id FROM consents'),
    '发言': View({'发言人': 'U', '信件': 'M'}, '''SELECT message_id,sender,message_id FROM letters WHERE room_id=:room
                UNION ALL SELECT message_id,sender,message_id FROM space_letters WHERE space_id=coalesce(:space,:room)'''),
    '保障': View({'工作承诺': 'V', '资金承诺': 'V', '出资人': 'U', '受益人': 'U'},
                 '''SELECT p.promise_id,w.promise_id,p.promise_id,p.issuer,w.issuer FROM promises p
                    JOIN promises w ON p.subject_promise_id=w.promise_id
                    WHERE EXISTS (SELECT 1 FROM consents r WHERE r.promise_id=p.promise_id)'''),
    '回应': View({'问题': 'E', '回应人': 'U', '回应': 'E'}, 'SELECT b.event_id,p.message_id,b.member_id,b.event_id' + RESPONSES),
}


def bind(data):
    """One shared range variable per question in bindings, not one per role."""
    literals, groups, seen = [], {}, set()
    for pair in data.get('bindings', []):
        name, value = pair['name'], pair['value']
        if name in seen:
            raise Problem(*statements.INVALID)
        seen.add(name)
        if value.startswith('\0'):
            ref = mentions.parse(value, source=True)
            if ref.address[0] == 'Q' and ref.locator:
                groups.setdefault(ref.address, []).append((name, ref.locator))
                continue
        literals.append(pair)
    return literals, groups


def describe(fields):
    return [dict(name=name, kind=kind) for name, kind in fields.items()]


def query(call):
    """Authorize one Q scope before opening any of its input tables."""
    origin = call.guild['node_id'], call.guild['guild_id']
    scope = mentions.audience(call, origin, [])
    sources = mentions.sources(call, *scope)
    if sources.single and not sources.visible(sources.single):
        raise Problem('not_found', 'check the original and your access', 404)
    return Walk(call, origin, scope, sources)


class Walk:
    def __init__(self, call, origin, scope, sources):
        self.db, self.actor = call.db, call.actor
        self.origin, self.scope, self.sources = origin, scope, sources
        self.catalog, self.params = statements.catalog(self.db, sources)

    def roles(self, work):
        row = self.db.execute(f'SELECT roles FROM {self.catalog} WHERE definition_id=? AND kind=?',
                              (*self.params, work.address[3], work.kind)).fetchone()
        if not row:
            raise Problem('not_found', 'check the definition address and scope', 404)
        return statements.role_map(json.loads(row[0]))

    def local(self, kind, key, locator=None):
        return references.Reference((kind, *self.origin, key), locator)

    def facts(self, name, wanted):
        if name == MENTIONED:
            yield from self.links(wanted)
            return
        spec = VIEWS[name]
        sql = spec.sql
        params = dict(room=None, space=None, now=None, actor=self.actor) | self.sources.params
        if name in DRAFTS:
            if self.scope[0] not in ('G', 'S', 'F', 'D'):
                return
            sql = mentions.DRAFT_VISIBILITY.format(actor=':actor') + sql
        elif name in (PUBLISHED, REVISED):
            if self.scope[0] not in ('G', 'D', 'S'):
                return
        elif self.scope[0] not in ('G', 'R', 'S'):
            return
        if name in EXPERIENCES:
            if self.scope[0] == 'G':
                for event, author, *values in self.db.execute(sql, params):
                    raw = iter(values)
                    pairs = {role: self.value(role, kind, raw) for role, kind in spec.roles.items()}
                    yield event, pairs, dict(source=self.local('E', event), author_id=author, occurrence=tuple(values))
            return
        for event, *values in self.db.execute(sql, params):
            if name in PLACES:
                if self.scope[0] != 'G':
                    return
                if name == '陈列':
                    ref = references.from_frame(references.PLACEMENT.fullmatch(values[1].encode()))
                    if not rights.visible(self.db, self.actor, ref, self.origin):
                        continue
                    pairs = {'空间': self.local('S', values[0]), '目标': ref}
                elif name in ('内部', '我的权利'):
                    first, last = spec.roles
                    tail = self.local('S', values[2]) if name == '内部' else statements.Scalar('text', f"'{values[2]}'")
                    pairs = {first: self.local(values[0], values[1]), last: tail}
                else:
                    pairs = {k: statements.Scalar('text', f"'{v}'") if t == 'text' else self.local(t, v)
                             for (k, t), v in zip(spec.roles.items(), values, strict=True)}
                yield event, pairs, dict(source=self.local('U', self.actor), author_id=self.actor, occurrence=tuple(values))
                continue
            if name in IDENTITY:
                if self.scope[0] != 'G':
                    return
                if name in ('自身余额', '随身余额'):
                    row = dict(code='U' if name == '自身余额' else 'O', ref=event, author_id=self.actor)
                else:
                    row = dict(code='U' if len(values) == 1 else 'E', ref=event, author_id=values[0])
            else:
                row = self.sources.visible(event)
            if not row:
                continue
            occurrence = tuple(values)
            paragraph = values.pop() if '所引位置' in spec.roles else None
            pairs = {role: statements.Scalar('text', "'" + v.replace("'", "''") + "'") if kind == 'text'
                     else self.local(kind, v, paragraph if role == '所引位置' else None)
                     for (role, kind), v in zip(spec.roles.items(), values, strict=True)}
            yield event, pairs, dict(source=self.local(row['code'], row['ref']), author_id=row['author_id'], occurrence=occurrence)

    def value(self, role, kind, raw):
        value = next(raw)
        if kind in ('*', 'value'):
            kind, value = value, next(raw)
            if kind == 'USED':
                kind, value = 'text', 'USED'
        if kind == 'time':
            utc = datetime.fromtimestamp(value // 1000, UTC).replace(microsecond=value % 1000 * 1000)
            return statements.Scalar(kind, "TIMESTAMP '" + utc.isoformat().replace('+00:00', 'Z') + "'")
        if kind == 'number':
            return statements.Scalar(kind, str(value))
        if kind == 'text':
            if role == '行动':
                value = ACTIONS[value]
            if role == '用途' and isinstance(value, int):
                value = TRANSFER[value]
            return statements.Scalar(kind, "'" + value.replace("'", "''") + "'")
        return self.local(kind, value)

    def claims(self, key, position):
        sql = 'SELECT event_id,offset,bindings FROM text_claims WHERE definition_id=?'
        args = [key]
        if self.sources.single:
            sql += ' AND event_id=?'
            args.append(self.sources.single)
        if position:
            sql += ' AND event_id=? AND offset=?'
            args.extend(position)
        for event, offset, bindings in self.db.execute(sql, args):
            row = self.sources.visible(event)
            if not row:
                continue
            parts = self.db.execute('''SELECT b.key,kind,node_id,guild_id,object_id,coalesce(paragraph,selection)
                FROM json_each(?) b JOIN mentions m ON m.event_id=? AND m.offset=b.value WHERE b.type='integer' ''', (bindings, event))
            values = {name: references.resolve(self.db, references.Reference((kind, n, g, i), loc)) for name, kind, n, g, i, loc in parts}
            values.update((k, statements.scalar(v)) for k, v in json.loads(bindings).items() if isinstance(v, str))
            yield event, values, self.proof(event, row, offset)

    def proof(self, event, row, offset):
        number = mentions.location(self.db, event, row['code'])(offset).number
        return dict(source=self.local(row['code'], row['ref'], number), author_id=row['author_id'],
                    written_at=row['written_at'], occurrence=offset)

    def links(self, wanted):
        target, source = wanted.get('目标'), wanted.get('出处')
        if source and source.address[1:3] != self.origin:
            return
        if source and source.address[0] in 'DFME':
            events = [source.address[3]]
        elif target:
            events = mentions.candidates(self.db, target, (1 << 63) - 1, self.sources.single)
        elif self.sources.single:
            events = [self.sources.single]
        elif source:
            # An edited profile has a stable source but a different current event.
            sql = {
                'U': 'SELECT bio_id FROM profiles WHERE member_id=?',
                'z': 'SELECT bio_id FROM current_selection JOIN custody ON id=subject_id WHERE subject_id=?',
                'V': '''SELECT promise_id FROM promises WHERE promise_id=?1 UNION ALL
                        SELECT delivery_id FROM submissions WHERE promise_id=?1''',
            }.get(source.address[0])
            if not sql:
                return
            events = (e for e, in self.db.execute(sql, (source.address[3],)) if e)
        else:
            events = (e for e, in self.db.execute('SELECT DISTINCT event_id FROM mentions'))
        for event in events:
            row = self.sources.visible(event)
            if not row or source and self.local(row['code'], row['ref']).address != source.address:
                continue
            for offset, ref, _ in mentions.positions(self.db, event, {target} if target else None):
                proof = self.proof(event, row, offset)
                at = proof['source']
                if source is None or references.matches(at, source):
                    yield event, {'出处': at, '目标': ref}, proof
