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
    amount_g: q.Version
    duration_seconds: q.Duration


class Confirm(q.Empty):
    delivery_id: q.Identifier
    promise_ids: q.Identifiers


class HandOver(q.Give):
    action: Literal['give-object']


class Release(q.Deliver):
    action: Literal['unfix-object']


class Admit(q.PersonalEntry):
    action: Literal['grant-entry']


class Pay(Confirm):
    """All listed reservations must pay now, not just record an approval."""
    action: Literal['confirm-delivery']


class Mint(q.Empty):
    action: Literal['create-object']


class Allocate(q.Payment):
    action: Literal['deposit-g']
    source_id: NotRequired[q.Identifier]
    object_step: q.Positive


class Place(q.SpaceAnchor):
    action: Literal['place-object']
    object_step: q.Positive


Step = Annotated[HandOver | Release | Admit | Pay | Mint | Allocate | Place, Field(discriminator='action')]


class Together(q.Empty):
    steps: Annotated[list[Step], Field(min_length=2)]


class JointReceipt(r.Receipt):
    event_ids: list[r.ID]


class PromiseQuery(PromiseId, q.ReadOptions):
    pass


class Deliver(PromiseId, q.Body):
    pass


class PromisePage(q.Page, total=False):
    space_id: q.Identifier
    subject_promise_id: q.Identifier
    personal: Literal['issued', 'beneficiary', 'review']
    outstanding: q.Flag


class OwnSignatures(q.Page):
    """Read your signatures across all audiences you can still reach."""
    personal: Literal['issued']
    include_spaces: q.Flag
    outstanding: NotRequired[q.Flag]


class PromiseReceipt(r.Receipt):
    promise_id: r.ID
    text_digest: NotRequired[q.Digest]  # Private evidence for a delivery signed by original_id.


class Backed(PromiseReceipt):
    source_id: NotRequired[r.ID]
    amount_g: int
    recipient_id: r.ID
    reviewer_ids: list[r.ID]
    deadline_at: r.Time
    work_id: r.ID
    duration_seconds: int


class Confirmed(r.Receipt):
    delivery_id: r.ID
    promise_ids: list[r.ID]
    paid_ids: list[r.ID]


class Confirmation(r.Projection):
    member_id: r.ID
    event_id: r.ID
    at: r.Time


class Guarantee(r.Projection):
    source_id: NotRequired[r.ID]
    amount_g: int
    recipient_id: r.ID
    reviewer_ids: list[r.ID]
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
    delivery_id: NotRequired[r.ID]  # Only when reviewing a guarantee with an actual delivery.


class PromiseResult(Declaration, r.Read):
    delivery: NotRequired[r.Text]
