"""One signed response per seat, disclosed at a deadline. No authority follows."""

from contextlib import closing
from pathlib import Path
import re
import sqlite3

from . import originals, spaces, store
from .codes import ACTION, CHOICE, RULE, label
from .common import deadline_after, epoch_ms, iso_time
from .rooms import membership
from .store import READABLE_RESPONSE, Problem

MISSING = ('not_found', 'check the poll ID and your current membership', 404)
# A voter snapshot is not an access grant. Rejoining cannot revive an old seat.
FOR_READER = ''' FROM poll_seats p LEFT JOIN poll_votes mine
                 ON mine.poll_id=p.poll_id AND mine.member_id=p.reader WHERE p.reader=?'''
# Every path to an expression (including claims inside it) uses the same gate.
VISIBLE = f'''SELECT poll_id,room_id,space_id,title,'poll' kind,proposer_id author_id,opened_at written_at
FROM poll_seats WHERE reader={{actor}} AND poll_id={{event}}
UNION ALL
SELECT poll_id,room_id,space_id,title,'vote',b.member_id,b.created_at
FROM poll_seats p JOIN poll_responses b USING(poll_id)
WHERE p.reader={{actor}} AND b.event_id={{event}} AND {READABLE_RESPONSE}'''
PENDING = ' AND p.cancelled_at IS NULL AND p.closes_at>? AND mine.event_id IS NULL'
SUMMARY = '''p.poll_id,p.room_id,p.space_id,p.space_version,p.cancelled_at,p.seq,p.proposer_id,p.title,
             p.rule,p.quorum,p.opened_at,p.closes_at,mine.event_id my_response_id,
             (SELECT result->>'choice' FROM events WHERE id=mine.event_id) my_choice,
             CASE WHEN p.room_id IS NOT NULL THEN p.previous_poll_id ELSE
               (SELECT poll_id FROM space_proposals old WHERE old.poll_id=p.previous_poll_id
                AND old.space_id=p.space_id AND old.reader=p.reader) END previous_poll_id,
             (SELECT title FROM rooms WHERE id=p.room_id) room_title,
             (SELECT title FROM spaces WHERE space_id=p.space_id) space_title,
             (SELECT count(*) FROM poll_voters WHERE poll_id=p.poll_id) eligible_count,
             (SELECT count(*) FROM poll_votes WHERE poll_id=p.poll_id) vote_count'''


def check_group(db, actor, room):
    if membership(db, actor, room)['kind'] != 'group':
        raise Problem('invalid_fields', 'choose a fixed group, not a DM')


def open_poll(db, actor, data, event, now):
    room, space = data.get('room_id'), data.get('space_id')
    if space:
        if spaces.current(db, actor, space).version != data['version']:
            raise Problem(*spaces.CHANGED)
        voters = spaces.roster(db, space)
        scope = 'space_id'
    else:
        check_group(db, actor, room)
        voters = [r[0] for r in db.execute('SELECT member_id FROM participants WHERE room_id=?', (room,))]
        scope = 'room_id'
    previous = data.get('previous_poll_id')
    if previous and not db.execute('SELECT 1' + FOR_READER + f' AND p.{scope}=? AND p.poll_id=?',
                                   (actor, data[scope], previous)).fetchone():
        raise Problem(*MISSING)
    rule, quorum = data.get('rule'), data.get('quorum')
    if quorum is not None and quorum > len(voters):
        raise Problem('invalid_fields', 'quorum exceeds the opening roster')
    closes = deadline_after(now, data['duration_seconds'])
    size = originals.save(db, event, data['body'])
    db.execute(f'''INSERT INTO polls(poll_id,room_id,space_id,space_version,seq,title,body_bytes,
                                     closes_at,previous_poll_id)
                   SELECT ?,?,?,?,coalesce(max(seq),0)+1,?,?,?,? FROM polls WHERE {scope}=?''',
               (event, room, space, data.get('version'), data['title'], size, closes, previous, data[scope]))
    db.executemany('INSERT INTO poll_voters VALUES (?,?)', ((event, voter) for voter in voters))
    return event, dict(poll_id=event, closes_at=closes, eligible_count=len(voters), rule=rule,
                       quorum=quorum, previous_poll_id=previous, **{scope: data[scope]})


def mutate(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action in ('open-poll', 'open-space-poll'):
        return open_poll(db, actor, data, event, now)
    poll = data['poll_id']
    row = db.execute('SELECT p.space_id,p.cancelled_at,p.closes_at,p.rule,mine.event_id' + FOR_READER +
                     ' AND p.poll_id=?', (actor, poll)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if row['cancelled_at'] is not None:
        raise Problem('poll_cancelled', 'this collection was cancelled', 409)
    if bool(row['space_id']) != ('share_with_space' in data):
        raise Problem('invalid_fields', 'confirm named disclosure to the correct electorate')
    if now >= row['closes_at']:
        raise Problem('poll_closed', 'the response deadline has passed', 409)
    if row['event_id'] is not None:
        raise Problem('already_voted', 'your response is final; check poll', 409)
    if (row['rule'] is not None) != ('choice' in data):
        raise Problem('invalid_fields', 'send only an original unless the opening specifies a ballot rule')
    size = originals.save(db, event, data['body']) if 'body' in data else None
    db.execute('INSERT INTO poll_votes VALUES (?,?,?,?)', (poll, actor, event, size))
    return poll, dict(poll_id=poll, choice=data.get('choice'), closes_at=row['closes_at'])


def outcome(poll, yes, no, abstain):
    if poll['rule'] == 'survey':
        return 'survey'
    if yes + no + abstain < poll['quorum']:
        return 'no_quorum'
    if not (yes or no):
        return 'no_valid_votes'
    if yes == no:
        return 'tie'
    return 'passed' if yes > no else 'rejected'


def first_pending(db, actor, now):
    sql = 'SELECT p.poll_id,p.closes_at' + FOR_READER + PENDING + ' ORDER BY p.closes_at,p.poll_id LIMIT 1'
    return dict(db.execute(sql, (actor, now)).fetchone())


def pending_count(db, actor, now):
    return db.execute('SELECT count(*)' + FOR_READER + PENDING, (actor, now)).fetchone()[0]


def closing_time(value):
    # The filter is inclusive, so flooring to a stored millisecond is exact.
    if re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d{1,6})?(?:Z|[+-]\d\d:[0-5]\d)', value, re.ASCII):
        try:
            stamp = epoch_ms(value)
            iso_time(stamp)  # Reject UTC dates outside the supported range.
            return stamp
        except (ValueError, OverflowError):
            pass
    raise Problem('invalid_fields', 'closing_by: use a time with zone, e.g. 2030-01-02T11:00:00+08:00')


def personal_page(db, actor, data, now, page):
    closed = data.get('closed', False)
    order, comparison = ('DESC', '<') if closed else ('ASC', '>')
    stamp = 'coalesce(p.cancelled_at,p.closes_at)' if closed else 'p.closes_at'
    sql = f'SELECT {SUMMARY}{FOR_READER}' + (f' AND {stamp}<=?' if closed else PENDING)
    params = (actor, now)
    filters = {'closed': closed}
    if 'closing_by' in data:
        filters['closing_by'] = closing_time(data['closing_by'])
        sql += ' AND p.closes_at<=?'
        params += (filters['closing_by'],)
    if before := data['before']:
        # Pending anchors keep their original deadline even after a vote or cancellation.
        anchor = db.execute(f'SELECT {stamp}' + FOR_READER + ' AND p.poll_id=?', (actor, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += f' AND ({stamp},p.poll_id){comparison}(?,?)'
        params += (anchor[0], before)
    sql += f' ORDER BY {stamp} {order},p.poll_id {order} LIMIT ?'
    result = page(db, sql, params, cursor='poll_id')
    return summaries(result, now) | filters


def describe(item, now):
    item['closed'] = item['cancelled_at'] is not None or now >= item['closes_at']
    # Do not expose the number of proposals before a member joined.
    hidden = ('room_id', 'room_title', 'seq') if item['space_id'] else (
        'space_id', 'space_title', 'space_version', 'cancelled_at')
    for key in hidden:
        del item[key]


def summaries(result, now):
    for item in result['items']:
        describe(item, now)
    return result


def query(call):
    db, actor, action, data, now, page = call.db, call.actor, call.action, call.data, call.now, call.page
    if action == 'my-polls':
        return personal_page(db, actor, data, now, page)
    if action == 'polls':
        room, before = data['room_id'], data['before']
        check_group(db, actor, room)
        sql = f'SELECT {SUMMARY}{FOR_READER} AND p.room_id=? AND (?=0 OR p.seq<?) ORDER BY p.seq DESC LIMIT ?'
        return summaries(page(db, sql, (actor, room, before, before)), now)
    if action == 'space-polls':
        space = data['space_id']
        spaces.current(db, actor, space)
        sql = f'SELECT {SUMMARY}{FOR_READER} AND p.space_id=?'
        params = (actor, space)
        if before := data['before']:
            anchor = db.execute('SELECT p.seq' + FOR_READER + ' AND p.space_id=? AND p.poll_id=?',
                                params + (before,)).fetchone()
            if not anchor:
                raise Problem(*MISSING)
            sql += ' AND p.seq<?'
            params += (anchor[0],)
        return summaries(page(db, sql + ' ORDER BY p.seq DESC LIMIT ?', params, cursor='poll_id'), now)
    poll = data['poll_id']
    sql = f'SELECT {SUMMARY},p.body_bytes{FOR_READER} AND p.poll_id=?'
    row = db.execute(sql, (actor, poll)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row)
    describe(result, now)
    originals.detail(db, result, ref='poll_id')
    result['visibility'] = 'named_in_space_after_close' if row['space_id'] else 'named_in_group_after_close'
    result['voter_ids'] = [r[0] for r in db.execute(
        'SELECT member_id FROM poll_voters WHERE poll_id=? ORDER BY member_id', (poll,))]
    sql = f'''SELECT b.member_id,b.choice,b.event_id vote_id,b.created_at,b.body_bytes
              FROM poll_seats p JOIN poll_responses b USING(poll_id)
              WHERE p.reader=? AND p.poll_id=? AND {READABLE_RESPONSE.format(now='?')} ORDER BY b.member_id'''
    votes = result['votes'] = [dict(r) for r in db.execute(sql, (actor, poll, now))]
    for vote in votes:
        if vote['body_bytes'] is None:
            del vote['body_bytes']
            vote['body'] = None
        else:
            originals.detail(db, vote, ref='vote_id')
    if row['cancelled_at'] is not None:
        result.update(outcome='cancelled', visibility='own_vote_only')
    elif result['closed'] and row['rule'] is not None:
        counts = dict.fromkeys(CHOICE, 0)
        for vote in votes:
            counts[vote['choice']] += 1
        result.update(counts=counts, outcome=outcome(result, **counts))
    return result


def convert_offline(directory: Path):
    """One-off only: remove duplicate projections in an isolated v135 copy."""
    uri = (directory / store.DB_NAME).resolve().as_uri() + '?mode=rw'
    with closing(sqlite3.connect(uri, uri=True, isolation_level=None)) as db:
        # SQLite's table replacement procedure: check all references before commit.
        db.execute('PRAGMA foreign_keys=OFF')
        db.execute('BEGIN EXCLUSIVE')
        if db.execute('PRAGMA user_version').fetchone() != (135,) or store.SCHEMA_VERSION != 136:
            raise ValueError('expected the 135 to 136 transition')
        store.check_rules(db)
        store.check_database(db)
        # Never guess at missing receipt fields or silently choose one of two histories.
        if db.execute(f'''SELECT 1 FROM polls p JOIN events e ON e.id=p.poll_id
                WHERE e.actor IS NOT p.proposer_id OR e.created_at IS NOT p.opened_at
                   OR e.action != CASE WHEN p.room_id IS NULL THEN {ACTION['open-space-poll']}
                                      ELSE {ACTION['open-poll']} END
                   OR e.result->>'rule' IS NOT {label('p.rule', RULE)}
                   OR e.result->>'quorum' IS NOT p.quorum
                UNION ALL SELECT 1 FROM poll_votes v JOIN events e ON e.id=v.event_id
                WHERE e.actor IS NOT v.member_id OR e.action!={ACTION['poll-vote']}
                   OR e.object_id!=v.poll_id OR e.result->>'choice' IS NOT {label('v.choice', CHOICE)}
                LIMIT 1''').fetchone():
            raise ValueError('poll and receipt histories disagree')

        schema = Path(__file__).with_name('schema.sql').read_text(encoding='utf8')
        start = schema.index('CREATE TABLE polls (')
        ddl = schema[start:schema.index(';', start)]
        guards = db.execute("SELECT sql FROM sqlite_schema WHERE tbl_name='polls' AND type IN ('index','trigger') AND sql IS NOT NULL").fetchall()
        db.execute(ddl.replace('CREATE TABLE polls ', 'CREATE TABLE reduced_polls '))
        db.execute('''INSERT INTO reduced_polls SELECT poll_id,room_id,space_id,space_version,seq,
                      title,body_bytes,closes_at,previous_poll_id FROM polls''')
        db.execute('DROP TABLE polls')
        db.execute('ALTER TABLE reduced_polls RENAME TO polls')
        for sql, in guards:
            db.execute(sql)
        db.execute('ALTER TABLE poll_votes DROP COLUMN choice')
        store.check_database(db)
        db.execute('PRAGMA user_version=136')
        db.commit()
