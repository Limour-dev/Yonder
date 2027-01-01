"""Independent signatures and explicit settlement terms."""
from typing import Annotated, Literal, NotRequired

from pydantic import Field, model_validator, with_config

from . import contract as q, responses as r
from .contract import PromiseId


@with_config(strict=True, extra='forbid', json_schema_extra=q.original_choice('statement'))
class Signature(q.Empty, total=False):
    statement: q.Prose
    original_id: q.OriginalId

    @model_validator(mode='after')
    def one_text(self):
        return q.one_original(self, 'statement')


class Declare(Signature, total=False):
    subject_promise_id: q.Identifier
    space_id: q.Identifier


class Back(Signature):
    source_id: NotRequired[q.Identifier]
    work_id: q.Identifier
    recipient_id: q.Identifier
    reviewer_ids: q.Identifiers
    required: NotRequired[Annotated[q.Positive, Field(description='Distinct approvals on the same delivery. Omit for all.')]]
    amount_g: q.Version
    duration_seconds: q.Duration


class Confirm(q.Empty):
    delivery_id: q.Identifier
    promise_ids: q.Identifiers


class Together(q.Empty):
    """Each step is action plus the ordinary wire fields. Replace any *_id with
    *_step: N or *_step: {step: N, field: 'key_id'} to use an earlier receipt.
    On confirm-delivery, require_paid=true makes settlement a commit condition.
    """
    steps: Annotated[list[dict[str, object]], Field(min_length=2, json_schema_extra={
        'items': {'type': 'object', 'required': ['action'], 'properties': {
            'action': {'type': 'string', 'description': 'Name of the ordinary immediate write operation.'}
        }}
    })]


class JointReceipt(r.Receipt):
    event_ids: list[r.ID]


class PromiseQuery(PromiseId, q.ReadOptions):
    delivery_id: NotRequired[q.Identifier]


class Versions(PromiseId, q.Page):
    pass


class VersionInfo(r.Projection):
    delivery_id: r.ID
    at: r.Time
    delivery_bytes: int


class Deliver(PromiseId, q.Body):
    partial: NotRequired[q.Flag]


class PromisePage(q.Page, total=False):
    space_id: q.Identifier
    subject_promise_id: q.Identifier
    personal: Literal['issued', 'beneficiary', 'review']
    outstanding: q.Flag


class PromiseReceipt(r.Receipt):
    promise_id: r.ID
    partial: NotRequired[bool]
    text_digest: NotRequired[q.Digest]  # Private evidence for a delivery signed by original_id.


class Backed(PromiseReceipt):
    source_id: NotRequired[r.ID]
    amount_g: int
    recipient_id: r.ID
    reviewer_ids: list[r.ID]
    required: NotRequired[int]
    deadline_at: r.Time
    work_id: r.ID
    duration_seconds: int


class Confirmed(r.Receipt):
    delivery_id: r.ID
    promise_ids: list[r.ID]
    paid_ids: list[r.ID]


class Confirmation(r.Projection):
    delivery_id: r.ID
    member_id: r.ID
    event_id: r.ID
    at: r.Time


class Guarantee(r.Projection):
    source_id: NotRequired[r.ID]
    amount_g: int
    recipient_id: r.ID
    reviewer_ids: list[r.ID]
    required: int
    confirmations: list[Confirmation]
    deadline_at: r.Time
    duration_seconds: int


class Declaration(r.Projection):
    promise_id: r.ID
    issuer: r.ID
    space_id: r.ID | None
    subject_promise_id: r.ID | None
    statement: r.Text
    issued_at: r.Time
    completion_id: r.ID | None
    completed_at: r.Time | None
    outcome: Literal['fulfilled', 'withdrawn', 'paid', 'refunded'] | None
    guarantee: NotRequired[Guarantee]
    delivery_id: NotRequired[r.ID]


class PromiseResult(Declaration, r.Read):
    delivery: NotRequired[r.Text]
