"""Walk from an address to visible originals, never from an event to an access grant."""

from . import library, manuscripts, notices, originals, polls, references, rooms, spaces
from .parameters import QUERY_PAGE_SIZE, page_size
from .store import PUBLIC_ROOM, Problem


SCOPE_REQUIRED = ('scope_required', 'choose one guild, room, space or article to search')


def parse(text, *, source=False):
    pattern = references.SOURCE_FRAME if source else references.FRAME
    if not (match := pattern.fullmatch(text.encode())):
        raise Problem(*references.INVALID)
    return references.from_frame(match)


def frame(origin, kind, ref, paragraph=None):
    return references.Reference((kind, *origin, ref), paragraph).wire().decode()


def native(call, address):
    kind, _, guild, ref = address
    if kind == 'L':
        row = call.db.execute('SELECT p.room_id,p.space_id' + polls.VISIBLE + ' AND p.poll_id=?',
                              (call.actor, ref)).fetchone()
        if not row:
            raise Problem(*polls.MISSING)
        return ('R', row[0]) if row[0] else ('S', row[1])
    if kind == 'F':
        # Personal access to a draft need not reveal its home space.
        return 'F', ref
    if kind == 'M':
        if row := spaces.message_row(call.db, call.actor, ref):
            return 'S', row['space_id']
        room = rooms.message_room(call.db, call.actor, ref)
        return ('G', guild) if room == PUBLIC_ROOM else ('R', room)
    if kind in ('I', 'V'):
        sql = ('SELECT space_id FROM issues WHERE issue_id=?' if kind == 'I' else
               'SELECT space_id FROM promises WHERE promise_id=?')
        row = call.db.execute(sql, (ref,)).fetchone()
        if not row:
            raise Problem(*spaces.MISSING)
        if space := notices.audience(call, row[0]):
            return 'S', space
    return 'G', guild


def audience(call, origin, targets):
    scope = call.data.get('scope')
    addresses = {ref.address for ref in targets}
    if any(addr[0] in 'MFL' and addr[1:3] != origin for addr in addresses):
        raise Problem(*references.INVALID)
    if not scope:
        if any(addr[1:3] != origin for addr in addresses):
            raise Problem(*SCOPE_REQUIRED)
        choices = {native(call, addr) for addr in addresses}
        if len(choices) != 1:
            raise Problem(*SCOPE_REQUIRED)
        return choices.pop()
    if scope == 'guild':
        return 'G', origin[1]
    if 'space_id' in scope:
        return 'S', scope['space_id']
    if 'room_id' in scope:
        return 'R', scope['room_id']
    return 'D', scope['article_id']


# Each arm starts at a candidate event and must prove it still belongs to the
# current projection. In particular a notice's original ID is not its edition.
ARTICLE = """SELECT 'D' code, article_id ref, 'article' kind, author author_id, published_at*1000 written_at,
                    title, NULL inline FROM articles WHERE article_id=:event"""
LETTER = """SELECT 'M' code, message_id ref, 'message' kind, sender author_id, sent_at written_at,
                   NULL title, NULL inline FROM letters WHERE message_id=:event AND room_id=:room"""
HALL = """SELECT 'U', member_id, 'profile', member_id, e.created_at, NULL, NULL
          FROM profiles JOIN events e ON e.id=bio_id WHERE bio_id=:event
          UNION ALL SELECT 'H', clause_id, 'clause', author, e.created_at, title, template
          FROM events e JOIN clauses ON clause_id=e.object_id WHERE e.id=:event AND revision_id=e.id
          UNION ALL SELECT 'A', assertion_id, 'assertion', e.actor, e.created_at, NULL, statement
          FROM events e JOIN assertions ON assertion_id=e.id WHERE e.id=:event"""
BOARD = """SELECT 'I', issue_id, 'issue', author, e.created_at, title, NULL
           FROM events e JOIN issues ON issue_id=e.object_id
           WHERE e.id=:event AND revision_id=e.id AND space_id IS :space
           UNION ALL SELECT 'V', promise_id, 'promise', issuer, e.created_at, NULL, statement
           FROM promises JOIN events e ON e.id=promise_id WHERE promise_id=:event AND space_id IS :space
           UNION ALL SELECT 'V', promise_id, 'delivery', issuer, e.created_at, NULL, NULL
           FROM events e JOIN promises ON promise_id=e.object_id
           WHERE e.id=:event AND completion_id=e.id AND delivery_bytes IS NOT NULL AND space_id IS :space"""
SPACE = """SELECT 'M' code, message_id ref, 'message' kind, sender author_id, sent_at*1000 written_at,
                  NULL title, NULL inline FROM space_messages
           WHERE message_id=:event AND space_id=:space AND version>=:floor"""
DRAFT = """SELECT 'F', draft_id, 'draft', author_id, written_at, NULL, NULL FROM visible
           WHERE draft_id=:event AND (CASE WHEN :space IS NULL THEN guild_readable ELSE home_id=:space END)"""


def sources(call, kind, ref):
    """Authorize the scope even for an empty index. Use the owners' audience predicates."""
    params = dict(space=None, room=None, actor=call.actor)
    if kind == 'F':
        return (manuscripts.VISIBLE.replace('?1', ':actor') +
                "SELECT 'F' code,draft_id ref,'draft' kind,author_id,written_at FROM visible WHERE draft_id=:event"), params
    if kind == 'D':
        return ARTICLE, params
    if kind == 'G':
        params['room'] = PUBLIC_ROOM
        arms = [ARTICLE, LETTER, HALL, BOARD, DRAFT]
    else:
        if kind == 'R':
            if ref == PUBLIC_ROOM:
                return LETTER, dict(room=ref)
            rooms.membership(call.db, call.actor, ref)
            params['room'] = ref
            arms = [LETTER]
        else:
            space = spaces.current(call.db, call.actor, ref)
            params.update(space=ref, floor=space['joined_version'])
            arms = [SPACE, BOARD, DRAFT]
        electorate = polls.VISIBLE.replace('v.member_id=?', 'v.member_id=:actor')
        electorate += ' AND p.room_id IS :room AND p.space_id IS :space'
        arms.append("SELECT 'L',p.poll_id,'poll',p.proposer_id,p.opened_at,p.title,NULL" + electorate + ' AND p.poll_id=:event')
        arms.append("""SELECT 'L',p.poll_id,'vote',b.member_id,e.created_at,p.title,NULL
                       FROM poll_votes b JOIN events e ON e.id=b.event_id JOIN polls p USING(poll_id)
                       WHERE b.event_id=:event AND p.poll_id IN (SELECT p.poll_id""" + electorate + """
                         AND (b.member_id=:actor OR (c.cancelled_at IS NULL AND p.closes_at<=:now)))""")
        params['now'] = call.now
    return manuscripts.VISIBLE.replace('?1', ':actor') + ' UNION ALL '.join(arms), params


def candidates(db, target, ceiling, article):
    if article:
        if article <= ceiling:
            yield article
        return
    # by_target serves both permanent and temporary originals through the same view.
    sql = f'''SELECT DISTINCT event_id FROM mentions WHERE {references.TARGET}
              AND event_id<=? ORDER BY event_id DESC'''
    for event, in db.execute(sql, (*target.address, ceiling)):
        yield event


def positions(db, event, wanted):
    rows = db.execute('''SELECT offset,note_number,kind,node_id,guild_id,object_id,
                         CASE WHEN offset IS NOT NULL OR EXISTS (SELECT 1 FROM articles WHERE article_id=object_id)
                              THEN coalesce(paragraph,selection) END
                         FROM mentions WHERE event_id=? ORDER BY offset IS NULL,offset,note_number''', (event,))
    for offset, note, kind, node, guild, obj, locator in rows:
        ref = references.resolve(db, references.Reference((kind, node, guild, obj), locator))
        whole = references.Reference(ref.address, None)
        if wanted is None or ref in wanted or whole in wanted:
            yield offset, note, ref, whole


def matches(db, event, wanted, skip, budget):
    # Keep memory bounded even when a book cites one address thousands of times.
    found, places = set(), []
    for index, (offset, note, ref, whole) in enumerate(positions(db, event, wanted)):
        found.update((ref, whole))
        if index >= skip and len(places) <= budget:
            places.append((offset, note, ref))
        if len(places) > budget and wanted <= found:
            break
    return places if wanted <= found else []


def excerpt(db, event, offset, inline, start, stop):
    """Keep a passage inside the addressed paragraph, including across block boundaries."""
    left = max(start, offset - 4 * originals.LEFT_CONTEXT)
    end = offset + 4 * originals.SEARCH_WINDOW_CHARS
    if stop is not None:
        end = min(end, stop)
    if inline is not None:
        raw = inline.encode()[left:end]
    else:
        rows = db.execute('''SELECT offset,content FROM originals WHERE event_id=? AND offset>=? AND offset<? ORDER BY offset''',
                          (event, left - left % originals.BLOCK, end))
        raw = b''.join(block[max(0, left-pos):end-pos] for pos, block in rows)
    before = raw[:offset-left].decode(errors='ignore')[-originals.LEFT_CONTEXT:]
    after = raw[offset-left:].decode(errors='ignore')
    at = offset - len(before.encode())
    text = before + after
    return (('…' if at > start else '') + references.render(db, event, at, text[:originals.SEARCH_WINDOW_CHARS])
            + ('…' if len(text) > originals.SEARCH_WINDOW_CHARS else ''))


def location(db, event, code, offset, paragraphs=None):
    if code in ('D', 'F'):
        table = 'article' if code == 'D' else 'draft'
        return db.execute(f'''SELECT paragraph,start,end FROM {table}_paragraphs
            WHERE {table}_id=? AND start<=? AND end>?''', (event, offset, offset)).fetchone()
    if code == 'M':
        if paragraphs is None:
            paragraphs = enumerate(originals.paragraphs(db, event), 1)
        for number, (start, end) in paragraphs:
            if offset < end:
                return number, start, end
    return None, 0, None


def describe(db, origin, event, row, hits):
    item = dict(row)
    code, ref, inline = (item.pop(k) for k in ('code', 'ref', 'inline'))
    if not item['title']:
        del item['title']
    source = frame(origin, code, ref)
    paragraphs = enumerate(originals.paragraphs(db, event), 1) if code == 'M' else None
    number, start, end = None, 0, None
    places = []
    for offset, note, target in hits:
        place = dict(at=source, target=target.wire().decode())
        if note is not None:
            place['note_number'] = note
        else:
            if end is None or offset >= end:
                number, start, end = location(db, event, code, offset, paragraphs)
            place['at'] = frame(origin, code, ref, number)
            place['excerpt'] = excerpt(db, event, offset, inline, start, end)
        places.append(place)
    return item | dict(source=source, places=places)


def visible(call, targets, kind, ref, ceiling):
    db = call.db
    sql, params = sources(call, kind, ref)
    for event in candidates(db, targets[0], ceiling, ref if kind == 'D' else None):
        row = db.execute(sql, params | dict(event=event)).fetchone()
        if not row:
            if kind == 'D':  # A missing search location is not an empty page of a readable book.
                raise Problem(*library.MISSING)
            continue
        yield event, row


def evidence(call):
    """One original per answer, with a place for each target, independent of excerpt pagination."""
    db = call.db
    origin = call.guild['node_id'], call.guild['guild_id']
    targets = list(dict.fromkeys(references.resolve(db, parse(t)) for t in call.data['targets']))
    kind, ref = audience(call, origin, targets)
    wanted = set(targets)
    for event, row in visible(call, targets, kind, ref, 2**63 - 1):
        missing = wanted.copy()
        code, key = row['code'], row['ref']
        source = references.Reference((code, *origin, key), None)
        path = [source.wire().decode()]
        for offset, _, target, whole in positions(db, event, wanted):
            if target not in missing and whole not in missing:
                continue
            missing.difference_update((target, whole))
            if offset is not None:
                number, _, _ = location(db, event, code, offset)
                path.append(frame(origin, code, key, number))
            if not missing:
                yield source, tuple(dict.fromkeys(path))
                break


def query(call):
    data, db = call.data, call.db
    origin = call.guild['node_id'], call.guild['guild_id']
    targets = list(dict.fromkeys(references.resolve(db, parse(t)) for t in data['targets']))
    kind, ref = audience(call, origin, targets)
    result = dict(scope=frame(origin, kind, ref), targets=[t.wire().decode() for t in targets], items=[], next_before=None)
    ceiling, skip = map(int, data['before'].split(':')) if data['before'] else (2**63-1, 0)
    limit = page_size(data)
    budget = limit if kind == 'D' else QUERY_PAGE_SIZE
    wanted = set(targets)
    cursor = None
    for event, row in visible(call, targets, kind, ref, ceiling):
        passed = skip if event == ceiling else 0
        hits = matches(db, event, wanted, passed, budget)
        if not hits:
            continue
        if len(result['items']) == limit or not budget:
            result['next_before'] = cursor
            break
        page = hits[:budget]
        result['items'].append(describe(db, origin, event, row, page))
        cursor = f'{event}:{passed + len(page)}'
        budget -= len(page)
        if len(hits) > len(page):
            result['next_before'] = cursor
            break
    return result
