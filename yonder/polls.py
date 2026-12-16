"""Advisory, named votes in fixed groups. No settlement or background close job."""

from .common import deadline_after
from .social import membership
from .store import Problem

FIELDS = {
    'open-poll': {'room_id': 32, 'title': 120, 'body': 4096, 'rule': 8, 'duration_seconds': int},
    'poll-vote': {'poll_id': 32, 'choice': 7, 'share_with_group': bool},
    'polls': {'room_id': 32, 'before': int}, 'poll': {'poll_id': 32},
    'my-polls': {'before': int},
}
MISSING = ('not_found', 'check the poll ID in your group', 404)
# Require both present membership and a seat in the original electorate.
VISIBLE = ''' FROM polls p JOIN participants m ON m.room_id=p.room_id
              JOIN poll_voters v ON v.poll_id=p.poll_id AND v.member_id=m.member_id
              LEFT JOIN poll_votes mine ON mine.poll_id=p.poll_id AND mine.member_id=m.member_id
              WHERE m.member_id=?'''
PENDING = ' AND p.closes_at>? AND mine.choice IS NULL'
SUMMARY = '''p.poll_id,p.room_id,p.seq,p.proposer_id,p.title,p.rule,p.quorum,p.opened_at,p.closes_at,
             p.previous_poll_id,mine.choice my_choice,
             (SELECT title FROM rooms WHERE id=p.room_id) room_title,
             (SELECT count(*) FROM poll_voters WHERE poll_id=p.poll_id) eligible_count,
             (SELECT count(*) FROM poll_votes WHERE poll_id=p.poll_id) vote_count'''


def check_group(db, actor, room):
    if membership(db, actor, room)['kind'] != 'group':
        raise Problem('invalid_fields', 'choose a fixed group, not a DM')


def open_poll(db, actor, data, event, now):
    room = data['room_id']
    check_group(db, actor, room)
    previous = data.get('previous_poll_id')
    if previous and not db.execute('SELECT 1' + VISIBLE + ' AND p.room_id=? AND p.poll_id=?',
                                   (actor, room, previous)).fetchone():
        raise Problem(*MISSING)
    voters = db.execute('SELECT member_id FROM participants WHERE room_id=?', (room,)).fetchall()
    rule, quorum = data['rule'], data.get('quorum')
    if rule == 'majority':
        if quorum is None or quorum > len(voters):
            raise Problem('invalid_fields', 'set quorum from 1 to the group size')
    elif rule != 'survey' or quorum is not None:
        raise Problem('invalid_fields', 'choose majority with quorum or survey without quorum')
    closes = deadline_after(now, data['duration_seconds'])
    db.execute('''INSERT INTO polls(poll_id,room_id,seq,proposer_id,title,body,rule,quorum,
                                    opened_at,closes_at,previous_poll_id)
                  SELECT ?,?,coalesce(max(seq),0)+1,?,?,?,?,?,?,?,? FROM polls WHERE room_id=?''',
               (event, room, actor, data['title'], data['body'], rule, quorum, now, closes, previous, room))
    db.executemany('INSERT INTO poll_voters VALUES (?,?)', ((event, row[0]) for row in voters))
    return event, dict(poll_id=event, room_id=room, closes_at=closes, eligible_count=len(voters),
                       rule=rule, quorum=quorum, previous_poll_id=previous)


def mutate(db, actor, action, data, event, now):
    if action == 'open-poll':
        return open_poll(db, actor, data, event, now)
    poll, choice = data['poll_id'], data['choice']
    row = db.execute('SELECT p.closes_at,mine.choice' + VISIBLE + ' AND p.poll_id=?', (actor, poll)).fetchone()
    if not row:
        raise Problem(*MISSING)
    if now >= row['closes_at']:
        raise Problem('poll_closed', 'the voting deadline has passed', 409)
    if row['choice'] is not None:
        raise Problem('already_voted', 'your vote is final; check poll', 409)
    if choice not in ('yes', 'no', 'abstain'):
        raise Problem('invalid_fields', 'choose yes, no or abstain')
    db.execute('INSERT INTO poll_votes VALUES (?,?,?,?,?)', (poll, actor, event, choice, data.get('body')))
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


def pending_count(db, actor, now):
    return db.execute('SELECT count(*)' + VISIBLE + PENDING, (actor, now)).fetchone()[0]


def personal_page(db, actor, data, now, page):
    closed = data.get('closed', False)
    order, comparison = ('DESC', '<') if closed else ('ASC', '>')
    sql = f'SELECT {SUMMARY}{VISIBLE}' + (' AND p.closes_at<=?' if closed else PENDING)
    params = (actor, now)
    if before := data['before']:
        # Group-local seq can collide. Anchor on a visible poll even if it has since
        # closed or received my vote; neither change moves its deadline.
        anchor = db.execute('SELECT p.closes_at' + VISIBLE + ' AND p.poll_id=?', (actor, before)).fetchone()
        if not anchor:
            raise Problem(*MISSING)
        sql += f' AND (p.closes_at,p.poll_id){comparison}(?,?)'
        params += (anchor[0], before)
    sql += f' ORDER BY p.closes_at {order},p.poll_id {order} LIMIT ?'
    result = page(db, sql, params, cursor='poll_id')
    for item in result['items']:
        item['closed'] = closed
    return result | {'closed': closed}


def query(db, actor, action, data, now, page):
    if action == 'my-polls':
        return personal_page(db, actor, data, now, page)
    if action == 'polls':
        room, before = data['room_id'], data['before']
        check_group(db, actor, room)
        sql = f'SELECT {SUMMARY}{VISIBLE} AND p.room_id=? AND (?=0 OR p.seq<?) ORDER BY p.seq DESC LIMIT ?'
        result = page(db, sql, (actor, room, before, before))
        for item in result['items']:
            item['closed'] = now >= item['closes_at']
        return result
    poll = data['poll_id']
    row = db.execute(f'SELECT {SUMMARY},p.body,mine.reason my_reason{VISIBLE} AND p.poll_id=?',
                     (actor, poll)).fetchone()
    if not row:
        raise Problem(*MISSING)
    result = dict(row, closed=now >= row['closes_at'], visibility='named_in_group_after_close')
    result['voter_ids'] = [r[0] for r in db.execute(
        'SELECT member_id FROM poll_voters WHERE poll_id=? ORDER BY member_id', (poll,))]
    # Even unanimous turnout must not expose another ballot before the deadline.
    if result['closed']:
        votes = [dict(r) for r in db.execute('''SELECT member_id,choice,reason FROM poll_votes
                                                WHERE poll_id=? ORDER BY member_id''', (poll,))]
        counts = dict(yes=0, no=0, abstain=0)
        for vote in votes:
            counts[vote['choice']] += 1
        result.update(votes=votes, counts=counts, outcome=outcome(result, **counts))
    return result
