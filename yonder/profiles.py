"""Voluntary directory entries and the response terms a member chose to share."""
import json

from . import originals
from .attempts import closed_counts
from .parameters import page_size
from .store import Problem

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


def query(db, actor, action, data, now, page):
    if action == 'profile':
        row = db.execute(PROFILES + ' WHERE p.member_id=?', (now, data['member_id'])).fetchone()
        if not row:
            raise Problem('not_found', 'no published profile; verify the member ID from the message or contract, not the nickname', 404)
        profile = profile_fields(row)
        count, = db.execute('SELECT count(*) FROM collaborations WHERE published AND (proposer=? OR peer_id=?)',
                            (row['member_id'], row['member_id'])).fetchone()
        if count:
            profile['collaborations'] = count
        if profile['share_record']:
            profile['closed_counts'] = closed_counts(db, row['member_id'], now, profile=True)
        if data.get('preview'):
            profile.update(originals.prefix(db, profile['bio_id'], profile.pop('body_bytes'), 'bio'))
            return profile
        return originals.detail(db, profile, ref='bio_id', field='bio')
    if action == 'people':
        if data.get('tags_only'):
            if 'keyword' in data or 'skill' in data:
                raise Problem('invalid_fields', 'list tags without a profile filter')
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
            start, size = data['before'], page_size(data)
            items = [dict(skill=k, members=tags[k], **({'profiles': small[k]} if k in small else {}))
                     for k in sorted(tags)[start:start + size]]
            return dict(items=items, next_before=start + size if start + size < len(tags) else None)
        return directory(db, data, now)


def mutate(db, actor, action, data, event, now):
    db.execute('DELETE FROM main.originals WHERE event_id=(SELECT bio_id FROM profiles WHERE member_id=?)', (actor,))
    if action == 'hide-profile':
        db.execute('DELETE FROM profiles WHERE member_id=?', (actor,))
        return actor, {'member_id': actor, 'published': False}
    size = originals.save(db, event, data['body'])
    record = data.get('share_record', False)
    terms = {k: data[k] for k in ('first_response', 'discussion', 'accepts_follow_up') if k in data}
    db.execute('''INSERT INTO profiles(member_id,bio_id,body_bytes,skills,share_record,response)
                  VALUES (?,?,?,?,?,?) ON CONFLICT(member_id) DO UPDATE SET
                  bio_id=excluded.bio_id,body_bytes=excluded.body_bytes,skills=excluded.skills,
                  share_record=excluded.share_record,response=excluded.response''',
               (actor, event, size, json.dumps(data.get('skills', [])), record, json.dumps(terms) if terms else None))
    return actor, {'member_id': actor, 'published': True, 'share_record': record}
