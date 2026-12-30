"""Invitation lifecycle, registration and credential changes within a single authenticated call."""

from hashlib import sha256

from . import fund, interiors, names
from .store import FORBIDDEN, Problem, uid
from .transaction import Source



def query(call):
    db, actor, data, page = call.db, call.actor, call.data, call.page
    if call.action == 'invitation':
        row = db.execute('''SELECT s.issuer,s.invite_id,s.state,l.admission FROM invite_status s
            JOIN letters_of_introduction l ON s.invite_id=l.invitation WHERE digest=? AND description_hash=?''',
            (bytes.fromhex(data['invite_hash']), bytes.fromhex(data['description_hash']))).fetchone()
        if not row:
            raise Problem('invalid_invite', 'check the original invitation', 403)
        return dict(row) | dict(admission=bool(row['admission']))
    sql = 'SELECT seq,invite_id,created_at*1000 created_at,state FROM invite_status WHERE issuer=?'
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
        identity = (names.acquire(db, actor, data['name'], event, now) if data.get('name')
                    else {'name': actor, 'name_lease': None})
        return actor, admission | identity
    if action in ('meet', 'decline-invite'):
        row = find_invitation(db, actor, data)
        if action == 'decline-invite':
            db.execute('UPDATE letters_of_introduction SET declined=1 WHERE invitation=?', (row['invite_id'],))
            result = dict(invite_id=row['invite_id'])
            if row['admission']:
                result['object_id'] = fund.collect(db, row['invite_id'], row['issuer'])
            return row['invite_id'], result
        if row['issuer'] == actor:
            raise Problem(*FORBIDDEN)
        db.execute('UPDATE letters_of_introduction SET recipient=? WHERE invitation=?', (actor, row['invite_id']))
        return row['invite_id'], dict(member_id=actor)
    if action in ('invite', 'introduce'):
        invitation = uid(db)
        if not db.execute('INSERT OR IGNORE INTO invites VALUES (?,?,?,?)',
                          (invitation, bytes.fromhex(data['invite_hash']), actor, now // 1000)).rowcount:
            raise Problem('duplicate_invite', 'use a new invitation file', 409)
        if 'description_hash' in data:
            db.execute('INSERT INTO letters_of_introduction(invitation,description_hash,admission) VALUES (?,?,?)',
                       (invitation, bytes.fromhex(data['description_hash']), action == 'invite'))
        result = fund.deposit(call, event, invitation) if action == 'invite' else {}
        return invitation, result | {'invite_id': invitation}
    if action == 'revoke-invite':
        invitation = data['invite_id']
        row = db.execute('''SELECT s.state,coalesce(l.admission,1) admission FROM invite_status s
                            LEFT JOIN letters_of_introduction l ON l.invitation=s.invite_id
                            WHERE s.invite_id=? AND s.issuer=?''', (invitation, actor)).fetchone()
        if not row:
            raise Problem('not_found', 'check invite_id in invites', 404)
        if row['state'] != 'unused':
            raise Problem('invite_unavailable', 'already used or revoked; refresh invites', 409)
        # The receipt itself is the revocation, under the same lock as join.
        result = dict(invite_id=invitation, state='revoked')
        if row['admission']:
            result['object_id'] = fund.collect(db, invitation, actor)
        return invitation, result
    return change_key(db, actor, call.credential, action, data, now)


def find_invitation(db, actor, data):
    row = db.execute('''SELECT s.invite_id,s.issuer,l.admission,l.recipient,l.description_hash
                        FROM invite_status s LEFT JOIN letters_of_introduction l ON l.invitation=s.invite_id
                        WHERE s.digest=? AND s.state='unused' ''',
                     (sha256(data['invite'].encode()).digest(),)).fetchone()
    if (not row or row['recipient'] not in (None, actor) or
            ('description_hash' in data and (row['description_hash'] != bytes.fromhex(data['description_hash']) or
             row['issuer'] != data['issuer'] or row['invite_id'] != data['invite_id']))):
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    return row


def register(db, key_hash):
    actor, credential = uid(db), uid(db)
    db.execute('INSERT INTO identities(id) VALUES (?)', (actor,))
    db.execute('INSERT INTO credentials VALUES (?,?,?,0,NULL)', (credential, actor, key_hash))
    return actor, credential


def admit(call, event):
    db, actor = call.db, call.actor
    if db.execute('SELECT 1 FROM members WHERE id=?', (actor,)).fetchone():
        raise Problem('already_joined', 'use me or a separate client profile', 409)
    row = find_invitation(db, actor, call.data)
    if row['admission'] == 0:
        raise Problem(*FORBIDDEN)
    db.execute('UPDATE identities SET invite_id=?,joined_at=? WHERE id=?', (row['invite_id'], call.now, actor))
    db.execute('INSERT INTO accounts VALUES (?,0,?)', (actor, actor))
    obj = fund.collect(db, row['invite_id'], actor)
    return dict(member_id=actor, object_id=obj) | interiors.admit(call, row['invite_id'], event, obj)


def change_key(db, actor, credential, action, data, now):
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
    inserted = db.execute('''INSERT INTO credentials VALUES (?,?,?,?,NULL)
                             ON CONFLICT(key_hash) DO NOTHING''',
                          (replacement, actor, bytes.fromhex(data['new_key_hash']), int(enrolling)))
    if not inserted.rowcount:
        raise Problem('credential_used', 'replacement must be a fresh member key', 409)
    if enrolling:
        return replacement, dict(member_id=actor, recovery_id=replacement)
    return replacement, dict(member_id=actor, revoked_credential_id=credential, credential_id=replacement)
