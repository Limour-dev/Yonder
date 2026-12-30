"""Wire vocabulary for notices, reusable declarations and independent signatures."""
from typing import Annotated, Literal, NotRequired

from pydantic import Field, model_validator, with_config

from . import contract as q, responses as r
from .contract import ClauseId, IssueId, PromiseId


class IssuePage(q.Page, total=False):
    space_id: q.Identifier
    closed: bool


class IssueQuery(IssueId, q.ReadOptions):
    pass


class NoticeBody(q.Empty):
    body: q.Original


class NewIssue(q.Title, NoticeBody):
    space_id: NotRequired[q.Identifier]




class IssueReceipt(r.Receipt):
    issue_id: r.ID




class IssueDetail(r.Notice, r.Read):
    body: r.Text




class ClauseQuery(ClauseId, q.ReadOptions):
    pass


class Edition(ClauseId):
    revision_id: q.Identifier


class Backing(q.Empty, total=False):
    """Fixed reservation terms. Omitted terms remain blank until explicit signature."""
    amount_g: q.Version
    duration_seconds: q.Duration
    reviewer_ids: q.Identifiers


class BackingView(r.Projection, total=False):
    amount_g: int
    duration_seconds: int
    reviewer_ids: list[r.ID]


class Form(q.Title):
    template: q.Prose
    backing: NotRequired[Backing]


class Compose(Form):
    source: NotRequired[Edition]


class Amend(Edition, Form):
    pass


class Blank(q.Empty):
    name: q.Text
    value: q.Prose


class Fill(Edition, q.ReadOptions):
    fields: list[Blank]
    backing: NotRequired[Backing]


class Rendering(r.Read):
    statement: str
    blanks: list[str]
    backing: NotRequired[BackingView]


class ClauseReceipt(r.Receipt):
    clause_id: r.ID
    backing: NotRequired[BackingView]


class Clause(r.Projection):
    clause_id: r.ID
    revision_id: r.ID
    author: r.ID
    title: str
    template: str
    derived_from: r.ID | None
    backing: NotRequired[BackingView]


class ClauseResult(Clause, r.Read):
    pass


@with_config(strict=True, extra='forbid', json_schema_extra=q.original_choice('statement', {'clause', 'fields'}))
class Signature(q.Empty, total=False):
    statement: q.Prose
    original_id: q.OriginalId
    clause: Edition
    fields: list[Blank]

    @model_validator(mode='after')
    def one_text(self):
        if ('statement' in self) == ('original_id' in self):
            raise ValueError('supply either a new statement or an existing original')
        if 'original_id' in self and self.keys() & {'clause', 'fields'}:
            raise ValueError('review and submit the filled text for a clause')
        return self


class Declare(Signature, total=False):
    issue_id: q.Identifier
    subject_promise_id: q.Identifier
    space_id: q.Identifier


class Back(Signature):
    seal_id: NotRequired[q.Identifier]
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


Step = Annotated[HandOver | Release | Admit | Pay, Field(discriminator='action')]


class Together(q.Empty):
    steps: Annotated[list[Step], Field(min_length=2)]


class JointReceipt(r.Receipt):
    event_ids: list[r.ID]


class PromiseQuery(PromiseId, q.ReadOptions):
    pass


class Deliver(PromiseId, NoticeBody):
    pass


class Link(PromiseId, IssueId):
    pass


class PromisePage(q.Page, total=False):
    issue_id: q.Identifier
    space_id: q.Identifier
    subject_promise_id: q.Identifier
    personal: Literal['issued', 'beneficiary', 'review']
    outstanding: q.Flag


class OwnSignatures(q.Page):
    """An explicit cross-board read, never a wider audience for a single board."""
    personal: Literal['issued']
    include_spaces: q.Flag
    outstanding: NotRequired[q.Flag]


class PromiseReceipt(r.Receipt):
    promise_id: r.ID


class Backed(PromiseReceipt):
    seal_id: NotRequired[r.ID]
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
    seal_id: NotRequired[r.ID]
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
    subject_issue_id: r.ID | None
    subject_promise_id: r.ID | None
    clause_revision_id: r.ID | None
    statement: r.Text
    issued_at: r.Time
    completion_id: r.ID | None
    completed_at: r.Time | None
    outcome: Literal['fulfilled', 'withdrawn', 'paid', 'refunded'] | None
    guarantee: NotRequired[Guarantee]
    delivery_id: NotRequired[r.ID]  # Only when reviewing a guarantee with an actual delivery.


class PromiseResult(Declaration, r.Read):
    delivery: NotRequired[r.Text]
