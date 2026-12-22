"""Invitation lifecycle, registration and credential changes within a single authenticated call."""

from hashlib import sha256

from . import names
from .common import INVITE_CODE
from .parameters import check_fields
from .store import FORBIDDEN, ISSUANCE, Problem, transfer, uid

FIELDS = {
    'join': {'invite': 24}, 'invite': {'invite_hash': 64},
    'invites': {'before': int}, 'revoke-invite': {'invite_id': 16},
    'rotate': {'credential_id': 16, 'new_key_hash': 64},
    'enroll-recovery': {'node_id': 16, 'guild_id': 16, 'member_id': 16, 'new_key_hash': 64},
    'revoke-recovery': {'recovery_id': 16},
    'recover': {'node_id': 16, 'guild_id': 16, 'member_id': 16, 'new_key_hash': 64},
}


def validate(action, data, key):
    fields = FIELDS[action].copy()
    if action == 'join' and 'name' in data:
        fields['name'] = None
    if action == 'invites' and 'with_account' in data:
        fields['with_account'] = bool
    check_fields(data, fields, allow_empty=('name',))
    if action == 'join' and not INVITE_CODE.fullmatch(data['invite']):
        raise Problem('invalid_invite', 'check invitation code', 403)


def query(db, actor, action, data, now, page):
    return page(db, '''SELECT seq,invite_id,created_at*1000 created_at,state FROM invite_status
                       WHERE issuer=? AND (?=0 OR seq<?) ORDER BY seq DESC LIMIT ?''',
                (actor, data['before'], data['before']))


def mutate_authenticated(call, event):
    db, actor, action, data, now = call.db, call.actor, call.action, call.data, call.now
    if action == 'join':
        grant = call.guild['grant_g']
        transfer(db, event, 'grant', actor, ISSUANCE, actor, grant)
        identity = (names.acquire(db, actor, data['name'], event, now) if data.get('name')
                    else {'name': actor, 'name_lease': None})
        return actor, {'member_id': actor, 'grant_g': grant} | identity
    if action == 'invite':
        invitation = uid(db)
        if not db.execute('INSERT OR IGNORE INTO invites VALUES (?,?,?,?)',
                          (invitation, bytes.fromhex(data['invite_hash']), actor, now // 1000)).rowcount:
            raise Problem('duplicate_invite', 'use a new invitation file', 409)
        return invitation, {'invite_id': invitation}
    if action == 'revoke-invite':
        invitation = data['invite_id']
        row = db.execute('SELECT state FROM invite_status WHERE invite_id=? AND issuer=?',
                         (invitation, actor)).fetchone()
        if not row:
            raise Problem('not_found', 'check invite_id in invites', 404)
        if row['state'] != 'unused':
            raise Problem('invite_unavailable', 'already used or revoked; refresh invites', 409)
        # The receipt itself is the revocation, under the same lock as join.
        return invitation, {'invite_id': invitation, 'state': 'revoked'}
    return change_key(db, actor, call.credential, action, data, now)


def register(db, key_hash, data, now):
    invitation = db.execute("SELECT invite_id FROM invite_status WHERE digest=? AND state='unused'",
                            (sha256(data['invite'].encode()).digest(),)).fetchone()
    if not invitation:
        raise Problem('invalid_invite', 'request a fresh unused invitation', 403)
    actor, credential = uid(db), uid(db)
    db.execute('INSERT INTO members(id,invite_id,joined_at) VALUES (?,?,?)', (actor, invitation[0], now))
    db.execute("INSERT INTO credentials VALUES (?,?,?,0,NULL)", (credential, actor, key_hash))
    db.execute("INSERT INTO accounts VALUES (?,0,?)", (actor, actor))
    return actor, credential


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
    replacement = uid(db)
    inserted = db.execute('''INSERT INTO credentials VALUES (?,?,?,?,NULL)
                             ON CONFLICT(key_hash) DO NOTHING''',
                          (replacement, actor, bytes.fromhex(data['new_key_hash']), int(enrolling)))
    if not inserted.rowcount:
        raise Problem('credential_used', 'replacement must be a fresh member key', 409)
    if enrolling:
        return replacement, dict(member_id=actor, recovery_id=replacement)
    return replacement, dict(member_id=actor, revoked_credential_id=credential, credential_id=replacement)
