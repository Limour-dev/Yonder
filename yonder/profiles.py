"""Member cards and voluntary directory entries."""

from . import interiors, originals, rooms
from .common import DAY_MS
from .parameters import page_size
from .store import ARCHIVED, PUBLIC_ROOM, VISIBLE_DESCRIPTION, Problem, balance, object_mark


def directory(db, data):
    keyword = data.get('keyword', '')
    needle = keyword.casefold()
    # Browsing lists only current publications. A nickname is searchable
    # independently, even if its owner has never written an introduction.
    rows = db.execute('''SELECT m.id member_id,m.name,d.bio_id,e.created_at bio_updated_at
                         FROM members m LEFT JOIN descriptions d ON d.subject_id=m.id
                         LEFT JOIN events e ON e.id=d.bio_id
                         WHERE (?1=0 OR m.id<?1) AND (d.bio_id IS NOT NULL OR (?2 AND m.name IS NOT NULL))
                         ORDER BY m.id DESC''', (data['before'], bool(keyword)))

    def match(row):
        name = row['name']
        by_name = name and needle in name.casefold()
        item = dict(member_id=row['member_id'], name=name or row['member_id'])
        if row['bio_id'] is None:
            return item if by_name else None
        excerpt = originals.find(db, row['bio_id'], '' if by_name else keyword, excerpt='bio')
        if excerpt is not None:
            return dict(item, bio_updated_at=row['bio_updated_at'], **excerpt)

    return originals.matching_page(rows, match, cursor='member_id', limit=page_size(data))


def member_card(db, actor, peer, now):
    row = db.execute('SELECT joined_at,coalesce(name,id) name FROM members WHERE id=?', (peer,)).fetchone()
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
VISIBLE = VISIBLE_DESCRIPTION.format(actor='?')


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
            d.bio_id IS NOT NULL current,{ARCHIVED} keep_public,c.body_bytes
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
        if size is not None:
            item['body'] = originals.Span(item['event_id'], 0, size)
    return result


def query(call):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'profile':
        peer = data['member_id']
        if not db.execute('SELECT 1 FROM members WHERE id=?', (peer,)).fetchone() or not db.execute(
                'SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
            row = db.execute('''SELECT coalesce(i.name,i.id) FROM contacts c JOIN identities i ON i.id=c.peer
                                WHERE c.actor=? AND c.peer=?''', (actor, peer)).fetchone()
            if not row:
                raise Problem('not_found', 'check your correspondence', 404)
            card = dict(member_id=peer, name=row[0], private_contact=True)
            _, room = rooms.find_dm(db, actor, peer)
            if room:
                card['dm_room_id'] = room
            return card
        profile = member_card(db, actor, peer, now)
        profile.update(object_id=peer, mark=object_mark(call.guild['node_id'], call.guild['guild_id'], peer))
        row = db.execute('''SELECT p.bio_id,p.body_bytes,e.created_at bio_updated_at
                            FROM profiles p JOIN events e ON e.id=p.bio_id WHERE p.member_id=?''', (peer,)).fetchone()
        if not row:
            return profile
        profile.update(row)
        if data.get('preview'):
            profile.update(originals.prefix(db, profile['bio_id'], profile.pop('body_bytes'), 'bio'))
            return profile
        return originals.detail(db, profile, ref='bio_id', field='bio')
    if action == 'people':
        return directory(db, data)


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
    previous = db.execute(f'''SELECT c.event_id,e.actor,{ARCHIVED} keep_public
                              FROM descriptions d JOIN description_changes c ON c.event_id=d.bio_id
                              JOIN events e ON e.id=d.bio_id WHERE d.subject_id=?''', (subject,)).fetchone()
    if not published:
        if previous:
            db.execute('INSERT INTO description_changes(event_id,subject_id) VALUES (?,?)', (event, subject))
            db.execute('DELETE FROM descriptions WHERE subject_id=?', (subject,))
        return subject, result
    result['keep_public'] = data.get('keep_public', False)
    if (previous and previous['actor'] == actor and previous['keep_public'] == result['keep_public']
            and originals.same_words(db, previous['event_id'], data['body'])):
        # Unchanged presentation is not shared identity. Only explicit reuse can
        # be a no-op; a fresh inscription still gets its own edition and clock.
        result['unchanged'] = True
        if 'original_id' in data:
            return subject, result
    size = originals.save(db, event, data['body'])
    db.execute('INSERT INTO description_changes(event_id,subject_id,body_bytes) VALUES (?,?,?)', (event, subject, size))
    db.execute('''INSERT INTO descriptions(subject_id,bio_id) VALUES (?,?)
                  ON CONFLICT(subject_id) DO UPDATE SET bio_id=excluded.bio_id''', (subject, event))
    return subject, result
