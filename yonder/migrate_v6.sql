-- A revocation is its own immutable receipt. Keep the original digest reserved.
CREATE UNIQUE INDEX revoke_invite_once ON events(object_id) WHERE action='revoke-invite';
CREATE VIEW invite_status AS
    SELECT i.rowid seq,i.id invite_id,i.issuer,i.digest,i.created_at,
           CASE WHEN e.id IS NOT NULL THEN 'revoked'
                WHEN m.id IS NOT NULL THEN 'used' ELSE 'unused' END state
    FROM invites i
    LEFT JOIN members m ON m.invite_id=i.id
    LEFT JOIN events e ON e.object_id=i.id AND e.action='revoke-invite';

PRAGMA user_version = 6;
