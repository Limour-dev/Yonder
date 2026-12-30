"""Member cards and voluntary directory entries."""
import json

from . import interiors, originals, rooms
from .common import DAY_MS
from .parameters import page_size
from .store import PUBLIC_ROOM, Problem, balance, object_mark

PROFILES = '''SELECT p.seq,p.member_id,coalesce(n.name,p.member_id) name,p.bio_id,p.body_bytes,p.skills,
                     p.response,p.share_record,'self' bio_source,e.created_at bio_updated_at
              FROM profiles p JOIN events e ON e.id=p.bio_id
              LEFT JOIN name_leases n ON n.member_id=p.member_id AND n.expires_at>?'''


def profile_fields(row):
    item = dict(row)
    item['share_record'] = bool(item['share_record'])
    if terms := item.pop('response'):
        item['response'] = json.loads(terms)
    if tags := json.loads(item.pop('skills')):
        item['skills'] = tags
    return item


def directory(db, data, now):
    sql, params = PROFILES, [now]
    if before := data['before']:
        sql += ' WHERE p.seq<?'
        params.append(before)
    keyword = data.get('keyword', '')
    needle = keyword.encode().lower()
    items = []
    for row in db.execute(sql + ' ORDER BY p.seq DESC', params):
        item = profile_fields(row)
        tags = item.get('skills', [])
        if 'skill' in data and data['skill'].casefold() not in {tag.casefold() for tag in tags}:
            continue
        labels = [item['name'], *tags]
        by_label = any(needle in label.encode().lower() for label in labels if isinstance(label, str))
        excerpt = originals.find(db, item.pop('bio_id'), '' if by_label else keyword, excerpt='bio')
        if excerpt is None:
            continue
        if len(items) == page_size(data):
            return dict(items=items, next_before=items[-1]['seq'])
        del item['body_bytes']
        items.append(item | excerpt)
    return dict(items=items, next_before=None)


def member_card(db, actor, peer, now):
    row = db.execute('''SELECT m.joined_at,coalesce(n.name,m.id) name FROM members m
                        LEFT JOIN name_leases n ON n.member_id=m.id AND n.expires_at>?
                        WHERE m.id=?''', (now, peer)).fetchone()
    if not row:
        raise Problem('not_found', 'verify the member ID from the message or contract, not the nickname', 404)
    public = []
    for letter in db.execute('''SELECT message_id,sent_at,body_bytes FROM letters
                                WHERE room_id=? AND sender=? AND sent_at>=? ORDER BY seq DESC LIMIT 3''',
                             (PUBLIC_ROOM, peer, now - 7 * DAY_MS)):
        item = dict(letter)
        originals.preview(db, item, 100)
        public.append(item)
    card = dict(member_id=peer, name=row['name'], available_g=balance(db, peer),
                membership_days=max(0, (now - row['joined_at']) // DAY_MS), public=public)
    _, room = rooms.find_dm(db, actor, peer)
    if room:
        card['dm_room_id'] = room
    return card


def query(call):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'profile':
        peer = data['member_id']
        if not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone() or not db.execute(
                'SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
            if not db.execute('SELECT 1 FROM contacts WHERE actor=? AND peer=?', (actor, peer)).fetchone():
                raise Problem('not_found', 'check your correspondence', 404)
            row = db.execute('SELECT name FROM name_leases WHERE member_id=? AND expires_at>?', (peer, now)).fetchone()
            card = dict(member_id=peer, name=row[0] if row else peer, private_contact=True)
            _, room = rooms.find_dm(db, actor, peer)
            if room:
                card['dm_room_id'] = room
            return card
        profile = member_card(db, actor, peer, now)
        profile.update(object_id=peer, mark=object_mark(call.guild['node_id'], call.guild['guild_id'], peer))
        row = db.execute(PROFILES + ' WHERE p.member_id=?', (now, peer)).fetchone()
        if not row:
            return profile
        profile.update(profile_fields(row))
        count, = db.execute('SELECT count(*) FROM collaborations WHERE published AND (proposer=? OR peer_id=?)',
                            (row['member_id'], row['member_id'])).fetchone()
        if count:
            profile['collaborations'] = count
        if data.get('preview'):
            profile.update(originals.prefix(db, profile['bio_id'], profile.pop('body_bytes'), 'bio'))
            return profile
        return originals.detail(db, profile, ref='bio_id', field='bio')
    if action == 'people':
        if data.get('tags_only'):
            tags = {}
            small = {}
            for row in db.execute(PROFILES + ' ORDER BY p.seq DESC', (now,)):
                profile = profile_fields(row)
                member = {k: profile[k] for k in ('member_id', 'name', 'response') if k in profile}
                for tag in {s.casefold() for s in profile.get('skills', ())}:
                    tags[tag] = tags.get(tag, 0) + 1
                    if tags[tag] <= 3:
                        small.setdefault(tag, []).append(member)
                    else:
                        small.pop(tag, None)
            after, size = data['before'], page_size(data)
            keys = sorted(k for k in tags if not after or k > after)
            items = [dict(skill=k, members=tags[k], **({'profiles': small[k]} if k in small else {}))
                     for k in keys[:size]]
            return dict(items=items, next_before=keys[size - 1] if len(keys) > size else None)
        return directory(db, data, now)


def mutate(call, event):
    db, actor, data = call.db, call.actor, call.data
    published = 'describe' in data
    subject = data['describe'] if published else data.get('object_id', 'self')
    if subject == 'self':
        subject, field = actor, 'member_id'
    else:
        interiors.require_held(db, actor, subject)
        field = 'object_id'
    result = {field: subject, 'published': published}
    previous = db.execute(f'''SELECT d.*,e.actor FROM descriptions d JOIN events e ON e.id=d.bio_id
                              WHERE d.{field}=?''', (subject,)).fetchone()
    record = data.get('share_record', False)
    if published and field == 'member_id':
        result['share_record'] = record
    terms = data.get('response') or None
    if previous:
        if (published and previous['actor'] == actor and previous['share_record'] == record
                and json.loads(previous['skills']) == data.get('skills', [])
                and (json.loads(previous['response']) if previous['response'] else None) == terms
                and originals.matches(db, previous['bio_id'], data['body'])):
            return subject, result | dict(unchanged=True)
        # A reused original belongs to its root. Remove only locally written blocks.
        db.execute('DELETE FROM main.originals WHERE event_id=?', (previous['bio_id'],))
    if not published:
        db.execute(f'DELETE FROM descriptions WHERE {field}=?', (subject,))
        return subject, result
    size = originals.save(db, event, data['body'])
    db.execute(f'''INSERT INTO descriptions({field},bio_id,body_bytes,skills,share_record,response)
                   VALUES (?,?,?,?,?,?) ON CONFLICT({field}) DO UPDATE SET
                   bio_id=excluded.bio_id,body_bytes=excluded.body_bytes,skills=excluded.skills,
                   share_record=excluded.share_record,response=excluded.response''',
               (subject, event, size, json.dumps(data.get('skills', [])), record, json.dumps(terms) if terms else None))
    return subject, result
