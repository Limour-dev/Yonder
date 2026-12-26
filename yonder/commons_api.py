"""Wire vocabulary for notices, reusable declarations and independent signatures."""
from typing import Literal, NotRequired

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


class EditIssue(IssueId, q.Title, NoticeBody):
    revision_id: q.Identifier


class Comment(IssueId, NoticeBody):
    article_id: NotRequired[q.Identifier]


class Thread(IssueId, q.Page):
    pass


class IssueReceipt(r.Receipt):
    issue_id: r.ID




class IssueDetail(r.Notice, r.Read):
    body: r.Text


class Note(r.Projection):
    note_id: r.ID
    author: r.ID
    article_id: r.ID | None
    created_at: r.Time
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


class Signature(q.Empty):
    statement: q.Prose
    clause: NotRequired[Edition]
    fields: NotRequired[list[Blank]]


class Declare(Signature, total=False):
    issue_id: q.Identifier
    subject_promise_id: q.Identifier
    space_id: q.Identifier


class Back(Signature):
    work_id: q.Identifier
    recipient_id: q.Identifier
    reviewer_ids: q.Identifiers
    amount_g: q.Version
    duration_seconds: q.Duration


class Confirm(q.Empty):
    delivery_id: q.Identifier
    promise_ids: q.Identifiers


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
    statement: str
    issued_at: r.Time
    completion_id: r.ID | None
    completed_at: r.Time | None
    outcome: Literal['fulfilled', 'withdrawn', 'paid', 'refunded'] | None
    guarantee: NotRequired[Guarantee]


class PromiseResult(Declaration, r.Read):
    delivery: NotRequired[r.Text]
