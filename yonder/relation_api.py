"""Typed relation roles and repeatable, reader-scoped questions."""
from typing import Annotated, Literal, NotRequired
from pydantic import Field

from . import contract as q, responses as r


class Column(q.Empty):
    name: q.Text
    kind: q.RoleKind | Literal['value']


class Define(q.Title):
    roles: q.Roles


class Defined(r.Receipt):
    relation_id: r.ID


class RelationId(q.Empty):
    relation_id: q.Identifier


class DraftScope(q.Empty):
    draft_id: q.Identifier


class Scoped(q.ReadOptions):
    scope: NotRequired[Literal['guild'] | q.RoomAnchor | q.SpaceAnchor | q.ArticleQuery | DraftScope]


class RelationQuery(RelationId, Scoped):
    pass


class Definition(r.Projection):
    relation_id: r.ID
    kind: Literal['K', 'D', 'M']
    creator_id: r.ID | None
    title: str
    roles: list[q.Role]
    occupied: NotRequired[list[str]]


class Discoveries(r.PageInfo):
    items: list[Definition]
    focus: NotRequired[str]
    scope: NotRequired[str]


class Detail(Definition, r.Read):
    pass


class Binding(q.Empty):
    name: q.Text
    value: Annotated[q.Prose, Field(description="An object frame or a typed SQL literal: 'text' (double apostrophes), decimal number, TIMESTAMP 'ISO-8601 with offset'.")]


class Relate(RelationId):
    bindings: list[Binding]
    evidence: NotRequired[q.Prose]


class AssertionId(q.Empty):
    assertion_id: q.Identifier


class AssertionQuery(AssertionId, q.ReadOptions):
    pass


class Claimed(r.Receipt):
    assertion_id: r.ID


class Statement(r.Read):
    assertion_id: r.ID
    author_id: r.ID
    statement: str | r.Faded
    written_at: r.Time


class Discover(q.Page, Scoped):
    focus: NotRequired[q.Prose]


class Expression(r.Projection):
    """One stage, dependencies first; the last is the question. Sources are opaque scoped
    predicates or zero-based earlier expression indices. Concatenate source columns in
    order, numbering from zero. Terms are column numbers or canonical literal strings.
    Equalities unify terms. Parts are ordered (located value, whole-or-exact pattern).
    Head and kinds give the ordered result columns and types.
    At a count stage, group_by lists input columns. Append one number column per
    counts entry: null counts matches, an index counts distinct values of that
    input. The next stage can bind and project the result like any other source.
    """
    sources: list[str | int]
    widths: list[int]
    equal: list[list[int | str]]
    parts: list[list[int | str]]
    head: list[int]
    kinds: list[str]
    group_by: NotRequired[list[int]]
    counts: NotRequired[list[int | None]]


class Planning(q.Empty):
    describe_only: NotRequired[q.Flag]
    reductions: NotRequired[Annotated[list[list[int]], Field(description=(
        'Optional retractions in outline order. Inline reduced dependencies with fresh variables, keeping source order. '
        'For each expression use [] for identity or one zero-based surviving leaf index per leaf. '
        'Keep survivors (including leaf zero) fixed. Preserve predicates, outputs, equalities and parts. '
        'Evidence enumeration always uses the original expression. Programs with counts cannot be reduced or merged.'))]]


class Find(q.PairPage, Scoped, RelationId, Planning):
    bindings: NotRequired[list[Binding]]
    questions: NotRequired[list[q.Text]]  # Unregistered definitions used in this read only.


class Claim(r.Projection):
    """One resident declaration, not a guild-certified fact. `at` is the exact
    source frame (visible event and compact byte offset); `source` its context.
    `record` is the SQL literal for bindings.记录. Only at public or otherwise
    mentionable sources may `at` itself be quoted in prose.
    """
    at: str
    source: str
    record: str
    relation_id: r.ID
    author_id: r.ID
    written_at: r.Time


class Fact(r.Projection):
    bindings: list[Binding]
    source: str
    author_id: r.ID
    written_at: r.Time
    source_kind: str
    note_number: NotRequired[int]
    witnesses: NotRequired[list[str]]
    claims: NotRequired[list[Claim]]


class Facts(r.PageInfo):
    relation: Definition
    scope: str
    items: list[Fact]
    outline: NotRequired[list[Expression]]


class Fold(q.Empty):
    question_id: q.Identifier
    reductions: Annotated[list[list[int]], Field(description=(
        'As for answers; only the final retraction may move leaf zero. No results or local definitions.'))]
    order: Annotated[list[int], Field(description=(
        'Permutation of surviving leaves (renumbered from zero) aligning both reduced bodies.'))]


class Register(q.Empty):
    definitions: NotRequired[Annotated[list[q.Text], Field(min_length=1, description='For a relational question use ["ask",{"sql":"SELECT ... FROM <D, K or Q frame>"}], optional bindings and scope. Canonical JSON [operation, filters] strings, dependencies first. UTF-8, sorted keys, compact separators. No credentials, projection or pagination. ID = first 8 bytes of SHA-256, big-endian, high bit cleared.')]]
    proof: NotRequired[Annotated[list[Fold], Field(min_length=2, max_length=2, description=(
        'Instead of definitions, prove two registered questions equivalent. Retractions must yield identical '
        'scoped leaves, equality classes, directed parts and ordered named typed outputs under the given orders. '
        'The returned question_id is canonical. Retired IDs remain valid inputs.'))]]


class Registered(r.Receipt):
    question_id: r.ID


class QuestionQuery(q.ReadOptions):
    question_id: q.Identifier
    with_dependencies: NotRequired[Annotated[q.Flag, Field(description=(
        'Also return the exact definitions of all locally referenced Q and C, dependencies first, once per ID. '
        'No answers or authority. Foreign addresses remain assertions.'))]]


class Question(r.Read):
    question_id: r.ID
    definition: str
    roles: list[str]
    enclosed: NotRequired[bool]
    dependencies: NotRequired[list[str]]


class AnswersQuery(q.Page, Planning):
    question_id: q.Identifier
    role: NotRequired[q.Text]
    questions: NotRequired[list[q.Text]]
    evidence: NotRequired[Annotated[q.Flag, Field(description=(
        'Enumerate proofs instead of distinct answers. A count is one derived fact per result tuple, '
        'citing its Q, not a representative original. Inspect the inputs separately for individual records.'))]]


class Ask(Scoped):
    sql: q.Prose
    bindings: NotRequired[list[Binding]]


class Answer(r.Projection):
    bindings: list[Binding]
    source: str
    witnesses: NotRequired[list[str]]
    claims: NotRequired[list[Claim]]


class Answers(r.PageInfo):
    question_id: r.ID
    registered: bool
    definition: str
    roles: list[str]
    items: list[Answer]
    outline: NotRequired[list[Expression]]
    columns: NotRequired[list[Column]]
