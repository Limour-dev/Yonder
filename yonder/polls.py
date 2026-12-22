"""Advisory, named votes in fixed groups and opt-in spaces. No settlement or close job."""

import re

from . import originals, spaces
from .codes import CHOICE, RULE
from .common import deadline_after, epoch_ms, iso_time
from .parameters import check_fields, cursor_field
from .social import membership
from .store import Problem

PLAN = {'title': None, 'body': originals.validate, 'rule': 8, 'duration_seconds': int}
FIELDS = {
    'open-poll': {'room_id': 16, **PLAN},
    'open-space-poll': {'space_id': 16, 'version': int, **PLAN},
    'poll-vote': {'poll_id': 16, 'choice': 7},
    'polls': {'room_id': 16, 'before': int}, 'poll': {'poll_id': 16},
    'space-polls': {'space_id': 16, 'before': int}, 'my-polls': {'before': int},
}
MISSING = ('not_found', 'check the poll ID and your current membership', 404)
# A voter snapshot is not an access grant. Rejoining cannot revive an old seat.
VISIBLE = ''' FROM poll_voters v JOIN polls p USING(poll_id)
              LEFT JOIN poll_cancellations c USING(poll_id)
              LEFT JOIN poll_votes mine ON mine.poll_id=p.poll_id AND mine.member_id=v.member_id
              LEFT JOIN participants m ON m.room_id=p.room_id AND m.member_id=v.member_id
              LEFT JOIN space_members s ON s.space_id=p.space_id AND s.member_id=v.member_id
              WHERE v.member_id=? AND (m.member_id IS NOT NULL OR s.joined_version<=p.space_version)'''
PENDING = ' AND c.cancelled_at IS NULL AND p.closes_at>? AND mine.choice IS NULL'
SUMMARY = '''p.poll_id,p.room_id,p.space_id,p.space_version,c.cancelled_at,p.seq,p.proposer_id,p.title,
             p.rule,p.quorum,p.opened_at,p.closes_at,mine.choice my_choice,
             CASE WHEN p.room_id IS NOT NULL THEN p.previous_poll_id ELSE
               (SELECT poll_id FROM polls old WHERE old.poll_id=p.previous_poll_id
                AND old.space_id=p.space_id AND old.space_version>=s.joined_version) END previous_poll_id,
             (SELECT title FROM rooms WHERE id=p.room_id) room_title,
             (SELECT title FROM spaces WHERE space_id=p.space_id) space_title,
             (SELECT count(*) FROM poll_voters WHERE poll_id=p.poll_id) eligible_count,
             (SELECT count(*) FROM poll_votes WHERE poll_id=p.poll_id) vote_count'''


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action in ('open-poll', 'open-space-poll'):
        if 'quorum' in data:
            fields['quorum'] = int
        if 'previous_poll_id' in data:
            fields['previous_poll_id'] = 16
    elif action == 'poll-vote':
        fields['share_with_space' if 'share_with_space' in data else 'share_with_group'] = bool
        if 'body' in data:
            fields['body'] = originals.validate
    elif action == 'poll' and 'body_offset' in data:
        fields['body_offset'] = int
        if 'vote_id' in data:
            fields['vote_id'] = 16
    elif action == 'my-polls':
        if 'closed' in data:
            fields['closed'] = bool
        elif 'closing_by' in data:
            fields['closing_by'] = 32
    cursor_field(action, data, fields)
    check_fields(data, fields)


def check_group(db, actor, room):
    if membership(db, actor, room)['kind'] != 'group':
        raise Problem('invalid_fields', 'choose a fixed group, not a DM')


def open_poll(db, actor, data, event, now):
    room, space = data.get('room_id'), data.get('space_id')
    if space:
        if spaces.current(db, actor, space)['version'] != data['version']:
            raise Problem(*spaces.CHANGED)
        voters = spaces.roster(db, space)
        scope = 'space_id'
    else:
        check_group(db, actor, room)
        voters = [r[0] for r in db.execute('SELECT member_id FROM participants WHERE room_id=?', (room,))]
        scope = 'room_id'
    previous = data.get('previous_poll_id')
    if previous and not db.execute('SELECT 1' + VISIBLE + f' AND p.{scope}=? AND p.poll_id=?',
                                   (actor, data[scope], previous)).fetchone():
        raise Problem(*MISSING)
    rule, quorum = data['rule'], data.get('quorum')
    if rule == 'majority':
        if quorum is None or quorum > len(voters):
            raise Problem('invalid_fields', 'set quorum from 1 to the electorate size')
    elif rule != 'survey' or quorum is not None:
        raise Problem('invalid_fields', 'choose majority with quorum or survey without quorum')
    closes = deadline_after(now, data['duration_seconds'])
    size = originals.save(db, event, data['body'])
    db.execute(f'''INSERT INTO polls(poll_id,room_id,space_id,space_version,seq,proposer_id,title,body_bytes,
                                     rule,quorum,opened_at,closes_at,previous_poll_id)
                   SELECT ?,?,?,?,coalesce(max(seq),0)+1,?,?,?,?,?,?,?,? FROM polls WHERE {scope}=?''',
               (event, room, space, data.get('version'), actor, data['title'], size, RULE.index(rule), quorum,
                now, closes, previous, data[scope]))
    db.executemany('INSERT INTO poll_voters VALUES (?,?)', ((event, voter) for voter in voters))
    return event, dict(poll_id=event, closes_at=closes, eligible_count=len(voters), rule=rule,
                       quorum=quorum, previous_poll_id=previous, **{scope: data[scope]})


def mutate(db, actor, action, data, event, now):
    if action in ('open-poll', 'open-space-poll'):
        return open_poll(db, actor, data, event, now)
    poll, choice = data['poll_id'], data['choice']
    row = db.execute('SELECT p.space_id,c.cancelled_at,p.closes_at,mine.choice' + VISIBLE + ' AND p.poll_id=?',
                     (actor, poll)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if row['cancelled_at']:
        raise Problem('poll_cancelled', 'a voter left the space; propose again with the new roster', 409)
    if bool(row['space_id']) != ('share_with_space' in data):
        raise Problem('invalid_fields', 'confirm named disclosure to the correct electorate')
    if now >= row['closes_at']:
        raise Problem('poll_closed', 'the voting deadline has passed', 409)
    if row['choice'] is not None:
        raise Problem('already_voted', 'your vote is final; check poll', 409)
    if choice not in ('yes', 'no', 'abstain'):
        raise Problem('invalid_fields', 'choose yes, no or abstain')
    size = originals.save(db, event, data['body']) if 'body' in data else None
    db.execute('INSERT INTO poll_votes VALUES (?,?,?,?,?)', (poll, actor, event, CHOICE.index(choice), size))
    return poll, dict(poll_id=poll, choice=choice, closes_at=row['closes_at'])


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
    sql = 'SELECT p.poll_id,p.closes_at' + VISIBLE + PENDING + ' ORDER BY p.closes_at,p.poll_id LIMIT 1'
    return dict(db.execute(sql, (actor, now)).fetchone())


def pending_count(db, actor, now):
    return db.execute('SELECT count(*)' + VISIBLE + PENDING, (actor, now)).fetchone()[0]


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
    stamp = 'coalesce(c.cancelled_at,p.closes_at)' if closed else 'p.closes_at'
    sql = f'SELECT {SUMMARY}{VISIBLE}' + (f' AND {stamp}<=?' if closed else PENDING)
    params = (actor, now)
    filters = {'closed': closed}
    if 'closing_by' in data:
        filters['closing_by'] = closing_time(data['closing_by'])
        sql += ' AND p.closes_at<=?'
        params += (filters['closing_by'],)
    if before := data['before']:
        # Pending anchors keep their original deadline even after a vote or cancellation.
        anchor = db.execute(f'SELECT {stamp}' + VISIBLE + ' AND p.poll_id=?', (actor, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += f' AND ({stamp},p.poll_id){comparison}(?,?)'
        params += (anchor[0], before)
    sql += f' ORDER BY {stamp} {order},p.poll_id {order} LIMIT ?'
    result = page(db, sql, params, cursor='poll_id')
    return summaries(result, now) | filters


def describe(item, now):
    item['rule'] = RULE[item['rule']]
    if item['my_choice'] is not None:
        item['my_choice'] = CHOICE[item['my_choice']]
    item['closed'] = bool(item['cancelled_at']) or now >= item['closes_at']
    # Do not expose the number of proposals before a member joined.
    hidden = ('room_id', 'room_title', 'seq') if item['space_id'] else (
        'space_id', 'space_title', 'space_version', 'cancelled_at')
    for key in hidden:
        del item[key]


def summaries(result, now):
    for item in result['items']:
        describe(item, now)
    return result


def query(db, actor, action, data, now, page):
    if action == 'my-polls':
        return personal_page(db, actor, data, now, page)
    if action == 'polls':
        room, before = data['room_id'], data['before']
        check_group(db, actor, room)
        sql = f'SELECT {SUMMARY}{VISIBLE} AND p.room_id=? AND (?=0 OR p.seq<?) ORDER BY p.seq DESC LIMIT ?'
        return summaries(page(db, sql, (actor, room, before, before)), now)
    if action == 'space-polls':
        space = data['space_id']
        spaces.current(db, actor, space)
        sql = f'SELECT {SUMMARY}{VISIBLE} AND p.space_id=?'
        params = (actor, space)
        if before := data['before']:
            anchor = db.execute('SELECT p.seq' + VISIBLE + ' AND p.space_id=? AND p.poll_id=?',
                                params + (before,)).fetchone()
            if not anchor:
                raise Problem(*MISSING)
            sql += ' AND p.seq<?'
            params += (anchor[0],)
        return summaries(page(db, sql + ' ORDER BY p.seq DESC LIMIT ?', params, cursor='poll_id'), now)
    poll = data['poll_id']
    row = db.execute(f'SELECT {SUMMARY},p.body_bytes{VISIBLE} AND p.poll_id=?', (actor, poll)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row)
    describe(result, now)
    # The same audience governs both the ballot and every subsequent read of its reason.
    reveal = result['closed'] and not row['cancelled_at']
    sql = '''SELECT member_id,choice,event_id AS vote_id,body_bytes FROM poll_votes
             WHERE poll_id=? AND (? OR member_id=?)'''
    params = (poll, reveal, actor)
    if 'body_offset' in data:
        if 'vote_id' not in data:
            return originals.detail(db, result, data['body_offset'], ref='poll_id')
        vote = db.execute(sql + ' AND event_id=?', params + (data['vote_id'],)).fetchone()
        if not vote or not vote['body_bytes']:
            raise Problem(*MISSING)
        return originals.detail(db, vote, data['body_offset'], ref='vote_id')

    result['visibility'] = 'named_in_space_after_close' if row['space_id'] else 'named_in_group_after_close'
    result['voter_ids'] = [r[0] for r in db.execute(
        'SELECT member_id FROM poll_voters WHERE poll_id=? ORDER BY member_id', (poll,))]
    votes = result['votes'] = [dict(r) for r in db.execute(sql + ' ORDER BY member_id', params)]
    fields = [(result, 'poll_id', 'body')]
    counts = dict(yes=0, no=0, abstain=0)
    for vote in votes:
        vote['choice'] = CHOICE[vote['choice']]
        counts[vote['choice']] += 1
        if vote['body_bytes'] is None:
            del vote['body_bytes']
            vote['reason'] = None
        else:
            fields.append((vote, 'vote_id', 'reason'))
    originals.pack(db, fields)
    if row['cancelled_at']:
        result.update(outcome='cancelled', visibility='own_vote_only')
    elif reveal:
        result.update(counts=counts, outcome=outcome(result, **counts))
    return result
