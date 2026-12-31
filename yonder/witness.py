"""Read the visible original behind a receipt, never the private write response."""
from dataclasses import replace
from typing import Annotated, Literal

from pydantic import Field

from . import access, clauses, economy, fund, members, moderation, notices, profiles, promises, social, spaces
from . import commons_api as c, contract as q, responses as r
from .codes import ACTIONS
from .references import Reference
from .store import Problem


class Event(q.Page):
    """An exact event, not a grant on another edition or its audience."""
    event_id: q.Identifier


class Entry(q.ReadOptions):
    """A fund, issued invitation, incoming offer, report or restriction."""
    entry_id: q.Identifier


class Notice(c.IssueDetail):
    view: Literal['issue']


class Edition(c.ClauseResult):
    view: Literal['clause']


class Completion(c.PromiseResult):
    view: Literal['promise']


class Description(r.Story):
    view: Literal['story']


class Transfers(r.History):
    view: Literal['history']


class Collaboration(r.PageInfo):
    items: list[r.MutualRecord]
    view: Literal['records']


class Allocation(r.PageInfo):
    items: list[r.PublicFund]
    view: Literal['fund']


class Issued(r.PageInfo):
    items: list[r.Invitation]
    view: Literal['invites']


class Incoming(r.PageInfo):
    items: list[r.SpaceOffer]
    view: Literal['space-offers']


class Evidence(r.Reports):
    view: Literal['reports', 'restrictions']


class Letter(r.MessageResult):
    view: Literal['message']


class KeyOffers(r.PageInfo):
    items: list[r.KeyOffer]
    view: Literal['key-offers']


type ReceiptView = Annotated[
    Notice | Edition | Completion | Description | Transfers | Collaboration | Allocation | Issued | Incoming | Evidence | Letter | KeyOffers,
    Field(discriminator='view'),
]

MISSING = ('not_found', 'check the receipt and its audience', 404)


class Use(r.Projection):
    """Use event_id for reuse or receipt. record_id is the containing promise for a delivery,
    the poll for a vote, the issue for a notice, otherwise the edition's own ID.
    """
    event_id: r.ID
    at: r.Time
    kind: Literal['message', 'article', 'description', 'draft', 'issue', 'signature', 'delivery', 'poll', 'vote']
    record_id: r.ID


def read(call, reader, action, **filters):
    """Reapply the original reader's policy and projection in this same snapshot."""
    original = replace(call, action=action, data={'before': 0, **filters})
    access.authorize(original)
    result = reader(original)
    if 'items' in result and not result['items']:
        raise Problem(*MISSING)
    return dict(view=action, **result)


def event(call, ref, action, parent):
    if action == 'offer-key':
        return read(call, fund.query, 'key-offers', release_id=ref)
    if action in ('post-issue', 'edit-issue'):
        item = read(call, notices.query, 'issue', issue_id=parent)
    elif action in ('create-clause', 'edit-clause'):
        item = read(call, clauses.query, 'clause', clause_id=parent)
    elif action in ('fulfil-promise', 'withdraw-promise'):
        item = read(call, promises.query, 'promise', promise_id=parent)
        if item['completion_id'] != ref:
            raise Problem(*MISSING)
        return item
    elif action in ('send', 'send-space') and call.db.execute(
            'SELECT 1 FROM space_messages WHERE message_id=?', (ref,)).fetchone():
        return read(call, social.query, 'message', message_id=ref)
    elif call.db.execute('SELECT 1 FROM description_changes WHERE event_id=?', (ref,)).fetchone():
        return read(call, profiles.edition, 'story', event_id=ref)
    elif action == 'propose-record' or action is None:  # Temporary records have no durable event.
        return read(call, social.query, 'records', record_id=ref)
    else:
        # One confirmation can settle many guarantees. Never choose one of them as its owner.
        return read(call, economy.query, 'history', **call.data)
    if item['revision_id'] != ref:
        kind = 'I' if item['view'] == 'issue' else 'H'
        original = Reference((kind, call.guild['node_id'], call.guild['guild_id'], parent), None)
        raise Problem('state_changed', 'this edition has been replaced; reopen the original', 409,
                      original=original.stable())
    return item


def entry(call, ref, action, parent):
    if action == 'create-fund':
        return read(call, fund.query, 'fund', seal_id=parent)
    if action in ('offer-space', 'use-backup'):
        return read(call, spaces.query, 'space-offers', offer_id=ref)
    if action == 'report':
        return read(call, moderation.query, 'reports', report_id=ref)
    if action == 'restrict':
        return read(call, moderation.query, 'restrictions', ruling_id=ref)
    if action is None:  # Invitation IDs are allocated separately from the issuing event.
        return read(call, members.query, 'invites', invite_id=ref)
    raise Problem(*MISSING)


def query(call):
    ref = call.data.get('event_id') or call.data['entry_id']
    row = call.db.execute('SELECT action,object_id FROM events WHERE id=?', (ref,)).fetchone()
    action = ACTIONS[row['action']] if row else None
    parent = row['object_id'] if row else None
    try:
        if 'event_id' in call.data:
            return event(call, ref, action, parent)
        return entry(call, ref, action, parent)
    except Problem as exc:
        # Neither the type nor the former audience of an inaccessible object is public.
        if exc.status in (403, 404):
            raise Problem(*MISSING) from None
        raise
