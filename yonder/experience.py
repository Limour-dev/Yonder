"""One event per subject. No envelope, other attachments or private root in the projection."""
from .codes import ACTION
from .store import VISIBLE_DESCRIPTION


# In particular a private letter reused in a publication is not a public use.
PUBLIC_USES = '''SELECT x.root_id,x.event_id,x.author,e.created_at at,
    CASE WHEN x.audience='selected' THEN 'description' WHEN x.audience='channel' THEN 'message'
         WHEN x.audience='terms' THEN iif(x.destination=x.event_id,'signature','delivery') ELSE 'article' END kind,
    CASE WHEN x.audience='terms' THEN x.destination ELSE x.event_id END record_id
    FROM expressions x JOIN events e ON e.id=x.event_id
    WHERE text_available(x.event_id) AND (
        x.event_id IN (SELECT resource FROM live_grants WHERE permission='read' AND via AND subject IN public_spaces) OR
        x.event_id IN (SELECT message_id FROM space_letters WHERE space_id IN public_spaces) OR
        x.event_id IN (SELECT expression FROM selections WHERE expression IS NOT NULL) OR
        x.event_id IN (SELECT message_id FROM deliveries JOIN audiences ON id=stream WHERE history_policy='public') OR
        (x.audience='terms' AND x.destination IN (SELECT promise_id FROM promises WHERE space_id IS NULL)))'''

# Include the settlement leg in the originating fund's ledger, even when the
# actual payer at that point is V. A refund and an inter-fund transfer can match
# two of the three predicates: never count a posting twice for the same fund.
LEDGER = '''SELECT o.id fund,t.*,e.created_at,lock.source reserved_by
    FROM transfers t JOIN events e ON e.id=t.event_id
    LEFT JOIN transfers lock ON lock.kind=17 AND lock.reference=t.source AND t.source_kind='V'
    JOIN custody o ON o.id IN (t.source,t.destination,lock.source)'''

PHYSICAL = ','.join(str(ACTION[name]) for name in (
    'create-object', 'create-space', 'open-interior', 'take-object', 'refuse-object', 'invite',
    'fix-object', 'unfix-object', 'grant-entry', 'transfer-grant', 'enter-space'))

# Use UNION on (O,E), not on the result JSON. A single event can describe several
# movements or both a physical change and its price. An offer is not a movement
# of the key and its nominee is not a participant until actual delivery.
TRAIL = f'''SELECT result->>'object_id' subject,id event FROM events WHERE action IN ({PHYSICAL})
    UNION SELECT result->>'key_id',id FROM events WHERE action IN ({ACTION['fix-object']},{ACTION['unfix-object']})
    UNION SELECT j.value,e.id FROM events e,json_each(e.result,'$.object_ids') j WHERE e.action={ACTION['send']}
    UNION SELECT c.subject_id,c.event_id {VISIBLE_DESCRIPTION.format(actor=':actor')}
    UNION SELECT m.object_id,m.event_id FROM mentions m JOIN world w USING(node_id,guild_id)
        JOIN ({PUBLIC_USES}) u USING(event_id) WHERE m.kind='z'
    UNION SELECT fund,event_id FROM ({LEDGER})
    UNION SELECT o.id,e.id FROM events e JOIN custody o ON o.id IN (e.object_id,e.result->>'key_id')
        WHERE e.action={ACTION['offer-key']} AND (e.actor=:actor OR e.result->>'peer_id'=:actor)'''

MOVEMENTS = f'''SELECT o.id subject,e.id event_id,e.created_at at,e.action,e.actor actor_id,e.sequence,
    CASE WHEN physical THEN coalesce(e.result->>'space_id',m.space_id,
        CASE WHEN e.action IN ({ACTION['take-object']},{ACTION['fix-object']}) AND e.result->>'message_id' IS NULL
        THEN (SELECT space_id FROM world_interior) END) END space_id,
    CASE WHEN physical THEN coalesce(e.result->>'recipient_id',e.result->>'member_id',
        (SELECT recipient FROM deliveries WHERE message_id=e.id AND stream IN (SELECT id FROM audiences))) END member_id,
    CASE WHEN physical THEN e.result->>'message_id' END message_id,
    CASE WHEN physical AND e.action={ACTION['send']} THEN e.result->>'object_id' END destination_id,
    CASE WHEN physical THEN e.result->>'key_id' END key_id, CASE WHEN physical THEN e.result->>'peer_id' END peer_id,
    (SELECT sum(t.amount_g) FROM ({LEDGER}) t WHERE t.fund=o.id AND t.event_id=e.id) amount_g,
    (SELECT event_id FROM selections WHERE event_id=e.id AND subject_id=o.id) description_id,
    (SELECT article_id FROM published WHERE article_id=e.id) article_id
    FROM (SELECT a.*, (a.subject IN (p.result->>'object_id',p.result->>'key_id') AND p.action IN ({PHYSICAL},{ACTION['offer-key']}))
        OR (p.action={ACTION['send']} AND a.subject IN (SELECT value FROM json_each(p.result,'$.object_ids'))) physical
        FROM ({TRAIL}) a JOIN events p ON p.id=a.event) a
    JOIN custody o ON o.id=a.subject JOIN events e ON e.id=a.event
    LEFT JOIN space_letters m ON m.message_id=e.result->>'message_id'
    WHERE NOT EXISTS (SELECT 1 FROM deliveries d JOIN audiences a ON a.id=d.stream
        WHERE d.message_id IN (e.id,e.result->>'message_id') AND d.sender<>:actor
        AND NOT EXISTS (SELECT 1 FROM readable_letters l WHERE l.message_id=d.message_id AND l.reader=:actor)) '''
