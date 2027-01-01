"""Typed relation roles and repeatable, reader-scoped questions."""
from typing import Annotated, Literal, NotRequired
from pydantic import Field

from . import contract as q, responses as r


Column = q.shape('Column', name=q.Text, kind=q.RoleKind | Literal['value', 'O', 'S'])
DraftScope = q.shape('DraftScope', q.DraftAccess)
Scoped = q.shape('Scoped', q.ReadOptions, scope=NotRequired[Literal['guild'] | q.RoomAnchor | q.SpaceAnchor | q.ArticleQuery | DraftScope])
Binding = q.shape('Binding', name=q.Text, value=Annotated[q.Prose, Field(description=(
    "An object frame or a typed SQL literal: 'text' (double apostrophes), decimal number, TIMESTAMP 'ISO-8601 with offset'."))])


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
    extrema: NotRequired[list[list[int | str]]]
    comparisons: NotRequired[list[list[int | str]]]
    order: NotRequired[list[list[int | str]]]
    top: NotRequired[int | None]


class Planning(q.Empty):
    describe_only: NotRequired[q.Flag]
    reductions: NotRequired[Annotated[list[list[int]], Field(description=(
        'Optional retractions in outline order. Inline reduced dependencies with fresh variables, keeping source order. '
        'For each expression use [] for identity or one zero-based surviving leaf index per leaf. '
        'Keep survivors (including leaf zero) fixed. Preserve predicates, outputs, equalities and parts. '
        'Evidence enumeration always uses the original expression. Programs with aggregates, ordering or comparisons cannot be reduced or merged.'))]]


class Claim(r.Projection):
    """One resident declaration, not a guild-certified fact. `at` is the exact
    source frame (visible event and compact byte offset); `source` its context.
    `record` is the SQL literal for bindings.记录. Only at public or otherwise
    mentionable sources may `at` itself be quoted in prose.
    """
    at: str
    source: str
    record: str
    definition: Annotated[str, Field(description='The whole D or M frame carrying the role signature.')]
    author_id: r.ID
    written_at: r.Time


class Fold(q.Empty):
    question_id: q.Identifier
    reductions: Annotated[list[list[int]], Field(description=(
        'As for answers; only the final retraction may move leaf zero. No results or local definitions.'))]
    order: Annotated[list[int], Field(description=(
        'Permutation of surviving leaves (renumbered from zero) aligning both reduced bodies.'))]


UNION = ('For set union use ["union",{"members":[...]}]. Supply distinct local Q frames sorted by full address '
         'then original role (Unicode order). Either all whole questions with identical named types, or all '
         'Q:role selections of one type, projected as 合并. Reuse a lone whole Q. Each union is an opaque '
         'predicate in the outline, not a join of its members. ')


class Register(q.Empty):
    definitions: NotRequired[Annotated[list[q.Text], Field(min_length=1, description=UNION + 'For a relational question use ["ask",{"sql":"SELECT ... FROM <named source or D, M or Q frame>"}], optional bindings and scope. Canonical JSON [operation, filters] strings, dependencies first. UTF-8, sorted keys, compact separators. No credentials, projection or pagination. ID = first 8 bytes of SHA-256, big-endian, high bit cleared.')]]
    proof: NotRequired[Annotated[list[Fold], Field(min_length=2, max_length=2, description=(
        'Instead of definitions, prove two registered questions equivalent. Retractions must yield identical '
        'scoped leaves, equality classes, directed parts and ordered named typed outputs under the given orders. '
        'The returned question_id is canonical. Retired IDs remain valid inputs.'))]]


Registered = r.shape('Registered', r.Receipt, question_id=r.ID)
QuestionQuery = q.shape('QuestionQuery', q.ReadOptions, question_id=q.Identifier,
    with_source=NotRequired[Annotated[q.Flag, Field(description=(
        'Export editable .ydr source with the same authorized dependency closure. '
        'Includes private conditions, never answers, credentials or consent.'))]],
    with_dependencies=NotRequired[Annotated[q.Flag, Field(description=(
        'Also return the exact definitions of all locally referenced Q and C, dependencies first, once per ID. '
        'No answers or authority. Foreign addresses remain unverified.'))]])
Question = r.shape('Question', r.Read, question_id=r.ID, definition=str, roles=list[str], enclosed=NotRequired[bool],
                   dependencies=NotRequired[list[str]], source=NotRequired[str])
WaitQuery = q.shape('WaitQuery', Scoped, question_id=q.Identifier, questions=NotRequired[list[q.Text]],
                    role=NotRequired[q.Text], state=NotRequired[q.Digest], timeout_seconds=Annotated[int, Field(ge=0, le=60)])
Observation = r.shape('Observation', r.Origin, member_id=r.ID, state=q.Digest, status=Literal['changed', 'timeout'], count=int)


class AnswersQuery(q.Page, Planning):
    question_id: q.Identifier
    role: NotRequired[q.Text]
    questions: NotRequired[Annotated[list[q.Text], Field(description=UNION + 'Canonical local definitions, as for register-question.')]]
    evidence: NotRequired[Annotated[q.Flag, Field(description=(
        'Enumerate proofs instead of distinct answers. For a union, one proof per supporting direct member '
        '(source Q or Q:role); follow it for deeper evidence. A count is one derived fact per result tuple, '
        'citing its Q, not a representative original. Inspect the inputs separately for individual records.'))]]


Ask = q.shape('Ask', Scoped, sql=q.Prose, bindings=NotRequired[list[Binding]])
Union = q.shape('Union', members=Annotated[list[q.Prose], Field(min_length=1)])
Answer = r.shape('Answer', bindings=list[Binding], source=str, witnesses=NotRequired[list[str]], claims=NotRequired[list[Claim]])
Answers = r.shape('Answers', r.PageInfo, question_id=r.ID, registered=bool, definition=str, roles=list[str],
                  items=list[Answer], outline=NotRequired[list[Expression]], columns=NotRequired[list[Column]])
