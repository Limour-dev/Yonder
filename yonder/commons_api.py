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


Declare = q.shape('Declare', Signature, optional=True, subject_promise_id=q.Identifier, space_id=q.Identifier)
Back = q.shape('Back', Signature, eternity_g=NotRequired[q.Positive], source_id=NotRequired[q.Identifier], work_id=q.Identifier, recipient_id=q.Identifier,
    reviewer_ids=q.Identifiers, required=NotRequired[Annotated[q.Positive, Field(
        description='Distinct approvals on the same delivery. Omit for all.')]], amount_g=q.Version, duration_seconds=q.Duration)
Confirm = q.shape('Confirm', delivery_id=q.Identifier, promise_ids=q.Identifiers)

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


JointReceipt = r.shape('JointReceipt', r.Receipt, event_ids=list[r.ID])
PromiseQuery = q.shape('PromiseQuery', PromiseId, q.ReadOptions, delivery_id=NotRequired[q.Identifier])
Versions = q.shape('Versions', PromiseId, q.Page)
VersionInfo = r.shape('VersionInfo', delivery_id=r.ID, at=r.Time, delivery_bytes=int)
Deliver = q.shape('Deliver', PromiseId, q.Body, module=__name__, partial=NotRequired[q.Flag])
PromisePage = q.shape('PromisePage', q.Page, optional=True, space_id=q.Identifier, subject_promise_id=q.Identifier,
                      personal=Literal['issued', 'beneficiary', 'review'], outstanding=q.Flag)
PromiseReceipt = r.shape('PromiseReceipt', r.Receipt, promise_id=r.ID, partial=NotRequired[bool], text_digest=NotRequired[q.Digest])
# The receipt preserves omission of the threshold; the live terms always resolve it.
Funding = r.shape('Funding', source_id=NotRequired[r.ID], amount_g=int, recipient_id=r.ID, reviewer_ids=list[r.ID])
Backed = r.shape('Backed', PromiseReceipt, Funding, eternity_g=NotRequired[int], required=NotRequired[int], deadline_at=r.Time, work_id=r.ID, duration_seconds=int)
Confirmed = r.shape('Confirmed', r.Receipt, delivery_id=r.ID, promise_ids=list[r.ID], paid_ids=list[r.ID])
Confirmation = r.shape('Confirmation', delivery_id=r.ID, member_id=r.ID, event_id=r.ID, at=r.Time)
Guarantee = r.shape('Guarantee', Funding, required=int, confirmations=list[Confirmation], deadline_at=r.Time, duration_seconds=int)
Declaration = r.shape('Declaration', promise_id=r.ID, issuer=r.ID, space_id=r.ID | None, subject_promise_id=r.ID | None,
                      statement=r.Text, issued_at=r.Time, completion_id=r.ID | None, completed_at=r.Time | None,
                      outcome=Literal['fulfilled', 'paid', 'refunded'] | None,
                      guarantee=NotRequired[Guarantee], delivery_id=NotRequired[r.ID])
PromiseResult = r.shape('PromiseResult', Declaration, r.Read, delivery=NotRequired[r.Text])
