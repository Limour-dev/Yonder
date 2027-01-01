"""Open a visible original, posting or act. Never replay a write or disclose its envelope."""
from dataclasses import replace
import json
from typing import Annotated, Literal, NotRequired

from pydantic import Field

from . import access, economy, objects, members, originals, profiles, promises, social
from . import commons_api as c, contract as q, responses as r
from .codes import ACTION, ACTIONS, TRANSFER_CODE
from .store import READABLE_RESPONSE, Problem, object_mark


class Event(q.Page):
    """An exact event, not a grant on another edition or its audience."""
    event_id: q.Identifier


class Entry(q.ReadOptions):
    """An issued invitation."""
    entry_id: q.Identifier




class SignedOriginal(r.Projection):
    event_id: r.ID
    message_id: r.ID
    member_id: r.ID
    at: r.Time
    body: r.Text


class Response(r.Read, SignedOriginal):
    view: Literal['response']


class Completion(c.PromiseResult):
    view: Literal['promise']


class Description(r.Story):
    view: Literal['story']


class Transfers(r.History):
    view: Literal['history']




class Issued(r.PageInfo):
    items: list[r.Invitation]
    view: Literal['invites']


class Letter(r.MessageResult):
    view: Literal['message']
    audience_ids: NotRequired[list[r.ID]]
    items: NotRequired[list[SignedOriginal]]
    next_before: NotRequired[q.Continuation | None]


class KeyOffers(r.PageInfo):
    items: list[r.KeyOffer]
    view: Literal['key-offers']


# Only completed changes with independent, durable evidence. In particular, a send
# can be a description, a letter or a parcel. Never expose general send metadata.
PASSAGES = {
    'grant-entry': ('member_id', 'object_id', 'via_space_id', 'acquire', 'right', 'revoke'),
    'transfer-grant': ('member_id', 'object_id', 'shared', 'shared_since', 'transferred'),
    'enter-space': ('object_id', 'via_space_id', 'acquired', 'acquire_only', 'membership_id', 'reside'),
    'leave-space': (),
    'create-space': ('membership_id', 'authority_id'),
}
MOVES = {
    'give-object': ('member_id',),
    'place-object': ('space_id',),
    'take-object': ('space_id', 'message_id'),
    'refuse-object': ('message_id', 'recipient_id', 'pending_return'),
    'create-object': (),
    'open-interior': ('space_id', 'authority_id'),
    'fix-object': ('space_id', 'key_id', 'place'),
    'unfix-object': ('space_id', 'key_id', 'take', 'release_id', 'recipient_id', 'issuer'),
    'withdraw-key': ('key_id', 'release_id'),
    'join': ('space_id', 'ticket'),
    'invite': ('space_id', 'ticket', 'outside'),
    'revoke-invite': (),
    'decline-invite': (),
}


class Act(r.Read):
    """Your own act at the recorded instant, not current custody, access or presence."""
    event_id: r.ID
    actor_id: r.ID
    at: r.Time


class Joint(Act):
    """The committed sequence. Open each event_id separately for its result."""
    view: Literal['together']
    action: Literal['together']
    event_ids: list[r.ID]


class Effect(Act):
    together_id: NotRequired[r.ID]


class Passage(Effect):
    view: Literal['passage']
    reside: NotRequired[bool]
    right: NotRequired[Literal['enter', 'display', 'invite']]
    revoke: NotRequired[bool]
    action: Literal[*PASSAGES]
    space_id: r.ID
    authority_id: NotRequired[r.ID]
    member_id: NotRequired[r.ID]
    object_id: NotRequired[r.ID]
    via_space_id: NotRequired[r.ID]
    shared: NotRequired[bool]
    acquire: NotRequired[bool]
    acquired: NotRequired[bool]
    acquire_only: NotRequired[bool]
    membership_id: NotRequired[r.ID]
    shared_since: NotRequired[r.ID]
    transferred: NotRequired[bool]


class Movement(Effect, r.Marked):
    view: Literal['movement']
    action: Literal[*MOVES]
    member_id: NotRequired[r.ID]
    space_id: NotRequired[r.ID]
    message_id: NotRequired[r.ID]
    pending_return: NotRequired[bool]
    authority_id: NotRequired[r.ID]
    key_id: NotRequired[r.ID]
    place: NotRequired[bool]
    take: NotRequired[bool]
    release_id: NotRequired[r.ID]
    recipient_id: NotRequired[r.ID]
    issuer: NotRequired[r.ID]
    cost_g: NotRequired[int]
    source_id: NotRequired[r.ID]
    ticket: NotRequired[bool]
    outside: NotRequired[bool]


class Parcel(Effect):
    """Objects enclosed at dispatch, not a claim that the recipient collected them."""
    view: Literal['parcel']
    action: Literal['send']
    message_id: r.ID
    object_ids: list[r.ID]


class Approval(Effect):
    """Only paid_ids generated honour postings in this event."""
    view: Literal['confirmation']
    action: Literal['confirm-delivery']
    delivery_id: r.ID
    promise_ids: list[r.ID]
    paid_ids: list[r.ID]


class Consumption(r.AccusationReceipt, r.Read):
    view: Literal['accusation']
    action: Literal['accuse', 'support', 'clear-accusations']




type ReceiptView = Annotated[
    Completion | Description | Transfers | Issued
    | Response | Letter | KeyOffers | Joint | Passage | Movement | Parcel | Approval | Consumption,
    Field(discriminator='view'),
]

MISSING = ('not_found', 'check the receipt and its audience', 404)


class Use(r.Projection):
    """Use event_id for reuse or receipt. record_id is the containing promise for a delivery,
    the invitation message for a response, otherwise the edition's own ID.
    """
    event_id: r.ID
    at: r.Time
    kind: Literal['message', 'article', 'description', 'draft', 'signature', 'delivery', 'response']
    record_id: r.ID


class Writing(r.Read, Use):
    body: r.Text


def read(call, reader, action, **filters):
    """Reapply the original reader's policy and projection in this same snapshot."""
    original = replace(call, action=action, data={'before': 0, **filters})
    access.authorize(original)
    result = reader(original)
    if 'items' in result and not result['items']:
        raise Problem(*MISSING)
    return dict(view=action, **result)


def own_act(call, ref, action):
    row = call.db.execute('''SELECT created_at,receipt_id,result FROM events WHERE id=? AND actor=?
                             UNION ALL SELECT created_at,id,result FROM receipts WHERE id=? AND actor=? AND action=?''',
                          (ref, call.actor, ref, call.actor, ACTION['together'])).fetchone()
    if not row:
        raise Problem(*MISSING)
    at, key, result = row
    data = json.loads(result)
    act = dict(action=action, actor_id=call.actor, event_id=ref, at=at)
    if action == 'together':
        return dict(act, view='together', event_ids=data['event_ids'])
    if key != ref:
        act['together_id'] = key
    if action == 'confirm-delivery':
        paid = call.db.execute('SELECT reference FROM transfers WHERE event_id=? AND kind=? ORDER BY seq',
                               (ref, TRANSFER_CODE['honour']))
        return dict(act, view='confirmation', delivery_id=data['delivery_id'], promise_ids=data['promise_ids'],
                    paid_ids=[promise for promise, in paid])
    if action == 'send':
        if not data.get('object_ids'):
            raise Problem(*MISSING)
        return dict(act, view='parcel', message_id=ref, object_ids=data['object_ids'])
    if action in PASSAGES:
        return dict(act, view='passage', space_id=data['space_id'],
                    **{k: data[k] for k in PASSAGES[action] if k in data})
    return movement(call, act, data)


def movement(call, act, data):
    if 'object_id' not in data:  # An introduction without a deposit.
        raise Problem(*MISSING)
    action, obj = act['action'], data['object_id']
    mark = object_mark(call.guild['node_id'], call.guild['guild_id'], obj)
    item = dict(act, view='movement', object_id=obj, mark=mark)
    item.update({k: data[k] for k in MOVES[action] if k in data})
    if action in ('place-object', 'take-object', 'fix-object', 'invite'):
        if not item.keys() & {'message_id', 'space_id', 'outside'}:
            from .store import destination_at
            item['space_id'] = destination_at(call.db, act['event_id'])
    if action in ('create-object', 'open-interior', 'fix-object', 'invite'):
        costs = call.db.execute('SELECT source,amount_g FROM transfers WHERE event_id=?', (act['event_id'],))
        item['cost_g'] = 0
        for source, amount in costs:
            item['cost_g'] += amount
            if source != call.actor:
                item['source_id'] = source
    return item


VISIBLE_RESPONSES = '''SELECT b.event_id,b.member_id,b.message_id,b.body_bytes,
                    (SELECT created_at FROM events WHERE id=b.event_id) at''' + READABLE_RESPONSE.format(actor='?', now='?')


def response(call, event):
    row = call.db.execute(VISIBLE_RESPONSES + ' AND b.event_id=?', (call.actor, call.now, event)).fetchone()
    if not row:
        row = call.db.execute('''SELECT event_id,member_id,message_id,body_bytes,created_at at
            FROM answers_given JOIN events ON id=event_id WHERE event_id=? AND member_id=?''', (event, call.actor)).fetchone()
    if not row:
        raise Problem(*MISSING)
    return originals.detail(call.db, dict(row), ref='event_id')


def responses(call, message):
    db = call.db
    sql = VISIBLE_RESPONSES + ' AND p.message_id=? AND b.event_id<? ORDER BY b.event_id DESC LIMIT ?'
    page = call.page(db, sql, (call.actor, call.now, message, call.data['before'] or (1 << 63) - 1), cursor='event_id')
    originals.fill(db, page['items'], ref='event_id')
    page['audience_ids'] = [member for member, in db.execute(
        'SELECT member_id FROM invited WHERE message_id=? ORDER BY member_id', (message,))]
    return page


def own_act_data(call, ref):
    at, data = call.db.execute('SELECT created_at,result FROM events WHERE id=? AND actor=?', (ref, call.actor)).fetchone()
    return call.origin | json.loads(data) | dict(event_id=ref, at=at)

def event(call, ref, action, parent, actor):
    if action == 'respond':
        return dict(view='response', **response(call, ref))
    if action == 'send' and call.db.execute(
            'SELECT 1 FROM response_readers WHERE message_id=? AND reader=?', (ref, call.actor)).fetchone():
        letter = read(call, social.query, 'message', message_id=ref)
        return letter | responses(call, ref)
    if action == 'offer-key':
        return read(call, objects.query, 'key-offers', release_id=ref)
    if action == 'make-promise':
        return read(call, promises.query, 'promise', promise_id=ref)
    elif action == 'fulfil-promise':
        return read(call, promises.query, 'promise', promise_id=parent, delivery_id=ref)
    elif action == 'withdraw-promise':
        return read(call, promises.query, 'promise', promise_id=parent)
    elif action == 'send' and call.db.execute(
            'SELECT 1 FROM space_letters WHERE message_id=?', (ref,)).fetchone():
        return read(call, social.query, 'message', message_id=ref)
    elif call.db.execute('SELECT 1 FROM selections WHERE event_id=?', (ref,)).fetchone():
        return read(call, profiles.edition, 'story', event_id=ref)
    elif action is None:
        raise Problem(*MISSING)
    elif actor == call.actor and action in ('accuse', 'support', 'clear-accusations'):
        result = own_act_data(call, ref)
        return dict(result, view='accusation', action=action)
    elif actor == call.actor and (action in PASSAGES or action in MOVES or action in ('send', 'together', 'confirm-delivery')):
        return own_act(call, ref, action)
    else:
        # A beneficiary can see their own postings, not the reviewer's other decisions.
        return read(call, economy.query, 'history', **call.data)


def entry(call, ref, action, parent):
    if action is None:  # Invitation IDs are allocated separately from the issuing event.
        return read(call, members.query, 'invites', invite_id=ref)
    raise Problem(*MISSING)


def query(call):
    ref = call.data.get('event_id') or call.data['entry_id']
    row = call.db.execute('SELECT action,object_id,actor FROM events WHERE id=?', (ref,)).fetchone()
    if not row and 'event_id' in call.data and call.db.execute(
            'SELECT 1 FROM receipts WHERE id=? AND actor=? AND action=?', (ref, call.actor, ACTION['together'])).fetchone():
        return own_act(call, ref, 'together')
    action = ACTIONS[row['action']] if row else None
    parent = row['object_id'] if row else None
    try:
        if 'event_id' in call.data:
            return event(call, ref, action, parent, row['actor'] if row else None)
        return entry(call, ref, action, parent)
    except Problem as exc:
        # Neither the type nor the former audience of an inaccessible object is public.
        if exc.status in (403, 404):
            raise Problem(*MISSING) from None
        raise
