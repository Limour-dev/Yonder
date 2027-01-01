"""Immutable delivery boundaries. Only an edition, never a mutable name, admits a letter."""
from . import rights
from .store import Problem
from .transaction import Source

MISSING = ('not_found', 'choose a visible inlet', 404)
CHANGED = ('audience_changed', 'review the current inlet and accept its audience again', 409)
RULE = '''SELECT i.id inlet_id,i.version,i.owner_u owner_id,i.title,i.sender_policy,i.notification_policy,
                 i.audience_id room_id,a.history_policy,a.scope space_id
          FROM inlets i JOIN audiences a ON a.id=i.audience_id'''


def visible(db, actor, stream):
    return db.execute('SELECT 1 FROM readers WHERE room_id=? AND member_id=?', (stream, actor)).fetchone()


def preview(db, actor, ref, *, edition=False):
    selector = ' WHERE audience_id=?' if edition else ' WHERE i.id=? ORDER BY version DESC LIMIT 1'
    row = db.execute(RULE + selector, (ref,)).fetchone()
    if not row:
        raise Problem(*MISSING)
    stream = row['room_id']
    reader = bool(visible(db, actor, stream))
    owner = actor == row['owner_id']
    eligible = {'owner': owner, 'reader': reader, 'resident': True}[row['sender_policy']]
    if not (owner or reader or eligible):
        raise Problem(*MISSING)
    result = dict(row, can_send=eligible, can_read=reader)
    if row['history_policy'] in ('fixed', 'granted'):
        result['member_ids'] = [u for u, in db.execute('SELECT member_id FROM readers WHERE room_id=? ORDER BY member_id', (stream,))]
        if not result['member_ids']:
            result['can_send'] = False
    return result


def public_audience(call, stream):
    if stream is None:
        return False
    return call.db.execute('''SELECT 1 FROM audiences WHERE id=? AND (history_policy='public' OR scope=?)''',
                           (stream, call.guild['entry_s'])).fetchone() is not None


def query(call):
    from .economy import restricted_by_accusations
    result = preview(call.db, call.actor, call.data['inlet_id'])
    if public_audience(call, result['room_id']) and restricted_by_accusations(call.db, call.actor):
        result['can_send'] = False
    return result


def install(db, actor, event, rule, *, ref=None, version=1):
    policy = rule['history_policy']
    db.execute('INSERT INTO audiences(id,history_policy,scope) VALUES (?,?,?)', (event, policy, rule.get('space_id')))
    db.execute('INSERT INTO inlets VALUES (?,?,?,?,?,?,?,?)', (ref or event, version, actor, rule['title'],
               rule['sender_policy'], event, rule['notification_policy'], event))
    for u in rule.get('member_ids', ()):
        db.execute('INSERT INTO audience_members VALUES (?,?)', (event, u))
        if policy == 'granted':
            rights.issue(db, actor, event, u, 'read', event)
    return ref or event, dict(inlet_id=ref or event, version=version, room_id=event)


def mutate(call, event):
    db, actor, rule = call.db, call.actor, call.data
    ref = rule.get('inlet_id')
    version = 1
    if ref:
        old = preview(db, actor, ref, edition=call.action == 'withdraw-reader')
        if old['owner_id'] != actor:
            raise Problem(*MISSING)
        if old['version'] != rule.get('version'):
            raise Problem(*CHANGED)
        version += old['version']
        if call.action == 'withdraw-reader':
            u = rule['member_id']
            if old['history_policy'] != 'granted' or u not in old['member_ids']:
                raise Problem(*MISSING)
            rights.change(db, actor, old['room_id'], u, 'none', event)
            db.changed(Source.ROOM, old['room_id'])
            db.changed(Source.UNREAD, u)
            return ref, dict(member_id=u, inlet_id=old['inlet_id'], room_id=old['room_id'], version=old['version'])
    if 'history_policy' not in rule:
        if 'space_id' not in rule:
            raise Problem('invalid_fields', 'choose an audience')
        rule = dict(rule, history_policy='dynamic')
    policy = rule['history_policy']
    named = policy in ('fixed', 'granted')
    if (named != ('member_ids' in rule) or (policy == 'dynamic') != ('space_id' in rule)
            or bool(ref) != ('version' in rule)):
        raise Problem('invalid_fields', 'choose exactly the inputs for this history policy')
    if named and (len(rule['member_ids']) > 64 or any(not db.execute('SELECT 1 FROM members WHERE id=?', (u,)).fetchone()
                                                      for u in rule['member_ids'])):
        raise Problem('invalid_members', 'choose up to 64 residents')
    if space := rule.get('space_id'):
        from .spaces import current
        current(db, actor, space)
    target, receipt = install(db, actor, event, rule, ref=ref, version=version)
    if policy == 'granted':
        receipt['member_ids'] = rule['member_ids']
    return target, receipt


def accept(call):
    data = call.data
    rule = preview(call.db, call.actor, data['inlet_id'])
    if rule.get('member_ids') == []:
        raise Problem(*CHANGED)
    if not rule['can_send']:
        raise Problem(*MISSING)
    if (rule['version'] != data['version'] or rule['history_policy'] != data['accept_history'] or
            rule['owner_id'] != data['owner_id'] or rule['room_id'] != data['audience_id'] or
            rule.get('member_ids') != data.get('member_ids')):
        raise Problem(*CHANGED)
    return rule
