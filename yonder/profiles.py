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


# Consent belongs to a particular signed edition, never to its subject or the
# underlying text. A receipt without that declaration grants nothing extra.
ARCHIVED = "coalesce(e.result->>'keep_public',0)"
VISIBLE = f'''FROM description_changes c JOIN events e ON e.id=c.event_id
    LEFT JOIN descriptions d ON d.bio_id=c.event_id
    WHERE (e.actor=? OR d.bio_id IS NOT NULL OR {ARCHIVED})'''


def edition(call):
    return changes(call, 'c.event_id=?', call.data['event_id'])


def story(call, subject=None):
    if subject is not None:
        return changes(call, 'c.subject_id=?', subject)
    event = call.data['event_id']
    if not call.db.execute('SELECT 1 ' + VISIBLE + ' AND c.event_id=? AND c.body_bytes IS NOT NULL',
                           (call.actor, event)).fetchone():
        raise Problem('not_found', 'choose a visible description', 404)
    root = originals.root(call.db, event)
    return changes(call, f'c.event_id IN ({originals.USES})', root, root)


def changes(call, predicate, *args):
    db, data = call.db, call.data
    where = VISIBLE + ' AND ' + predicate
    params = (call.actor, *args)
    order, compare = ('ASC', '>') if data.get('oldest') else ('DESC', '<')
    before = data['before']
    result = call.page(db, f'''SELECT c.event_id,c.subject_id object_id,e.actor author_id,e.created_at written_at,
            d.bio_id IS NOT NULL current,{ARCHIVED} keep_public,c.body_bytes,c.skills,c.response,c.share_record
        {where} AND (?=0 OR c.event_id{compare}?) ORDER BY c.event_id {order} LIMIT ?''',
        (*params, before, before), cursor='event_id')
    result['total'], = db.execute('SELECT count(*) ' + where, params).fetchone()
    for item in result['items']:
        item['current'] = bool(item['current'])
        item['keep_public'] = bool(item['keep_public'])
        if item['object_id'] == item['author_id']:
            item['member_id'] = item['author_id']
        size = item.pop('body_bytes')
        item['published'] = size is not None
        fields = {key: item.pop(key) for key in ('skills', 'response', 'share_record')}
        if size is not None:
            item['body'] = originals.Span(item['event_id'], 0, size)
            if 'member_id' in item and (item['current'] or item['author_id'] == call.actor):
                item.update(profile_fields(fields))
    return result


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
    previous = db.execute(f'''SELECT c.*,e.actor,{ARCHIVED} keep_public
                              FROM descriptions d JOIN description_changes c ON c.event_id=d.bio_id
                              JOIN events e ON e.id=d.bio_id WHERE d.subject_id=?''', (subject,)).fetchone()
    record = data.get('share_record', False)
    if published and field == 'member_id':
        result['share_record'] = record
    terms = data.get('response') or None
    if not published:
        if previous:
            db.execute('INSERT INTO description_changes(event_id,subject_id) VALUES (?,?)', (event, subject))
            db.execute('DELETE FROM descriptions WHERE subject_id=?', (subject,))
        return subject, result
    result['keep_public'] = data.get('keep_public', False)
    skills = data.get('skills', [])
    if (previous and previous['actor'] == actor and previous['share_record'] == record
            and previous['keep_public'] == result['keep_public']
            and json.loads(previous['skills']) == skills
            and (json.loads(previous['response']) if previous['response'] else None) == terms
            and originals.same_words(db, previous['event_id'], data['body'])):
        # Unchanged presentation is not shared identity. Only explicit reuse can
        # be a no-op; a fresh inscription still gets its own edition and clock.
        result['unchanged'] = True
        if 'original_id' in data:
            return subject, result
    size = originals.save(db, event, data['body'])
    db.execute('''INSERT INTO description_changes(event_id,subject_id,body_bytes,skills,share_record,response)
                  VALUES (?,?,?,?,?,?)''', (event, subject, size, json.dumps(skills), record, json.dumps(terms) if terms else None))
    db.execute('''INSERT INTO descriptions(subject_id,bio_id) VALUES (?,?)
                  ON CONFLICT(subject_id) DO UPDATE SET bio_id=excluded.bio_id''', (subject, event))
    return subject, result
