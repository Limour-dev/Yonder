"""Invitation lifecycle, registration and credential changes within a single authenticated call."""

from hashlib import sha256

from . import objects, interiors, names
from .store import FORBIDDEN, Problem, birth, uid
from .transaction import Source



def query(call):
    db, actor, data, page = call.db, call.actor, call.data, call.page
    if call.action == 'invitation':
        row = db.execute('''SELECT issuer,invite_id,state,admission FROM invite_status
                           WHERE digest=? AND description_hash=?''',
            (bytes.fromhex(data['invite_hash']), bytes.fromhex(data['description_hash']))).fetchone()
        if not row:
            raise Problem('invalid_invite', 'check the original invitation', 403)
        return dict(row) | dict(admission=bool(row['admission']))
    sql = 'SELECT seq,invite_id,created_at,state FROM invite_status WHERE issuer=?'
    params = (actor,)
    if 'invite_id' in data:
        sql += ' AND invite_id=?'
        params += (data['invite_id'],)
    return page(db, sql + ' AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?', params + (data['before'], data['before']))


def mutate_authenticated(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'set-dm-retention':
        db.execute('UPDATE identities SET dm_retention=? WHERE id=?', (data['dm_retention'], actor))
        return actor, data
    if action == 'join':
        admission = admit(call, event)
        return actor, admission | names.set_name(db, actor, data.get('name'))
    if action in ('meet', 'decline-invite'):
        row = find_invitation(db, actor, data)
        if action == 'decline-invite':
            db.execute('UPDATE invitations SET revoked_event=? WHERE id=?', (event, row['invite_id']))
            result = dict(invite_id=row['invite_id'])
            if row['admission']:
                result['object_id'] = objects.collect(db, row['invite_id'], row['issuer'], event)
            return row['invite_id'], result
        if row['issuer'] == actor or row['recipient'] is not None:
            raise Problem(*FORBIDDEN)
        db.execute('''UPDATE invitations SET contact_event=?,accepted_event=iif(object_o IS NULL,?,NULL)
                      WHERE id=?''', (event, event, row['invite_id']))
        return row['invite_id'], dict(member_id=actor)
    if action in ('invite', 'introduce'):
        invitation = uid(db)
        birth(db, invitation, 'I', event)
        obj = destination = None
        if action == 'invite':
            obj = data.get('object_id', event)
            if not data.get('outside'):
                destination = data.get('space_id', call.guild['entry_s'])
        description = bytes.fromhex(data['description_hash']) if 'description_hash' in data else None
        if not db.execute('''INSERT INTO invitations(id,issuer,digest,description_hash,object_o,destination_s,issued_event)
                             VALUES (?,?,?,?,?,?,?) ON CONFLICT(digest) DO NOTHING''',
                          (invitation, actor, bytes.fromhex(data['invite_hash']), description, obj, destination, event)).rowcount:
            raise Problem('duplicate_invite', 'use a new invitation file', 409)
        result = objects.deposit(call, event, invitation) if action == 'invite' else {}
        return invitation, result | {'invite_id': invitation}
    if action == 'revoke-invite':
        invitation = data['invite_id']
        row = db.execute('SELECT state,admission FROM invite_status WHERE invite_id=? AND issuer=?',
                         (invitation, actor)).fetchone()
        if not row:
            raise Problem('not_found', 'check invite_id in invites', 404)
        if row['state'] != 'unused':
            raise Problem('invite_unavailable', 'already used or revoked; refresh invites', 409)
        db.execute('UPDATE invitations SET revoked_event=? WHERE id=?', (event, invitation))
        result = dict(invite_id=invitation, state='revoked')
        if row['admission']:
            result['object_id'] = objects.collect(db, invitation, actor, event)
        return invitation, result
    return change_key(db, actor, call.credential, action, data, now, event)


def find_invitation(db, actor, data):
    row = db.execute('''SELECT s.* FROM invite_status s
                        WHERE s.digest=? AND s.state='unused' ''',
                     (sha256(data['invite'].encode()).digest(),)).fetchone()
    if (not row or row['recipient'] not in (None, actor) or
            ('description_hash' in data and (row['description_hash'] != bytes.fromhex(data['description_hash']) or
             row['issuer'] != data['issuer'] or row['invite_id'] != data['invite_id']))):
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    return row


def admit(call, event):
    db, actor = call.db, call.actor
    row = find_invitation(db, actor, call.data)
    if row['admission'] == 0:
        raise Problem(*FORBIDDEN)
    if row['issuer'] == actor:
        raise Problem(*FORBIDDEN)
    db.execute('UPDATE invitations SET accepted_event=? WHERE id=?', (event, row['invite_id']))
    if not db.execute('SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
        home = call.guild['home_s']
        version, = db.execute('UPDATE spaces SET version=version+1 WHERE space_id=? RETURNING version', (home,)).fetchone()
        db.execute('INSERT INTO stays VALUES (?,?,?,?,?,1,NULL)', (home, actor, event, call.now, version))
    obj = objects.collect(db, row['invite_id'], actor, event)
    return dict(member_id=actor, object_id=obj) | interiors.admit(call, row['invite_id'], event, obj)


def change_key(db, actor, credential, action, data, now, event):
    recovery = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=1 AND revoked_at IS NULL",
                          (actor,)).fetchone()
    if action == 'revoke-recovery':
        if not recovery or recovery[0] != data['recovery_id']:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, recovery[0]))
        return recovery[0], data
    enrolling = action == 'enroll-recovery'
    if enrolling:
        if recovery:
            raise Problem('already_enrolled', 'revoke current recovery_id before replacing it', 409)
    else:
        if action == 'recover':
            if not recovery or recovery[0] != credential:
                raise Problem(*FORBIDDEN)
            db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
            credential = db.execute("SELECT id FROM credentials WHERE member_id=? AND purpose=0 AND revoked_at IS NULL",
                                    (actor,)).fetchone()[0]
        elif data['credential_id'] != credential:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE credentials SET revoked_at=? WHERE id=?', (now, credential))
        db.changed(Source.CREDENTIAL, actor)
    replacement = uid(db)
    birth(db, replacement, 'K', event)
    inserted = db.execute('''INSERT INTO credentials VALUES (?,?,?,?,?,NULL)
                             ON CONFLICT(key_hash) DO NOTHING''',
                          (replacement, actor, bytes.fromhex(data['new_key_hash']), int(enrolling), now))
    if not inserted.rowcount:
        raise Problem('credential_used', 'replacement must be a fresh member key', 409)
    if enrolling:
        return replacement, dict(member_id=actor, recovery_id=replacement)
    return replacement, dict(member_id=actor, revoked_credential_id=credential, credential_id=replacement)
