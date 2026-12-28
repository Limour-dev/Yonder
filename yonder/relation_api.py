"""Typed relation roles and repeatable, reader-scoped questions."""
from typing import Annotated, Literal, NotRequired
from pydantic import Field

from . import contract as q, responses as r


class Role(q.Empty):
    name: q.Text
    kind: Literal['U', 'D', 'I', 'V', 'H', 'K', 'M', 'A', 'Q', '*', 'text', 'number', 'time']


class Define(q.Title):
    roles: Annotated[list[Role], Field(min_length=1)]


class Defined(r.Receipt):
    relation_id: r.ID


class RelationId(q.Empty):
    relation_id: q.Identifier


class RelationQuery(RelationId, q.ReadOptions):
    pass


class Definition(r.Projection):
    relation_id: r.ID
    creator_id: r.ID | None
    title: str
    roles: list[Role]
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
    statement: str
    written_at: r.Time


class Scoped(q.ReadOptions):
    scope: NotRequired[Literal['guild'] | q.RoomAnchor | q.SpaceAnchor | q.ArticleQuery]


class Discover(q.Page, Scoped):
    focus: NotRequired[q.Prose]


class Find(q.PairPage, Scoped, RelationId):
    bindings: NotRequired[list[Binding]]
    questions: NotRequired[list[q.Text]]  # Unregistered definitions used in this read only.


class Fact(r.Projection):
    bindings: list[Binding]
    source: str
    author_id: r.ID
    written_at: r.Time
    source_kind: str
    note_number: NotRequired[int]
    witnesses: NotRequired[list[str]]


class Facts(r.PageInfo):
    relation: Definition
    scope: str
    items: list[Fact]
    mathematical_id: NotRequired[str | None]


class Register(q.Empty):
    definitions: Annotated[list[q.Text], Field(min_length=1, description='For a relational question use ["ask",{"sql":"SELECT ... FROM <K or Q frame>"}], optional bindings and scope. Canonical JSON [operation, filters] strings, dependencies first. UTF-8, sorted keys, compact separators. No credentials, projection or pagination. ID = first 8 bytes of SHA-256, big-endian, high bit cleared.')]


class Registered(r.Receipt):
    question_id: r.ID


class QuestionQuery(q.ReadOptions):
    question_id: q.Identifier


class Question(r.Read):
    question_id: r.ID
    definition: str
    roles: list[str]


class AnswersQuery(q.Page):
    question_id: q.Identifier
    role: NotRequired[q.Text]
    questions: NotRequired[list[q.Text]]
    describe_only: NotRequired[q.Flag]
    evidence: NotRequired[q.Flag]


class Ask(Scoped):
    sql: q.Prose
    bindings: NotRequired[list[Binding]]


class Answer(r.Projection):
    bindings: list[Binding]
    source: str
    witnesses: NotRequired[list[str]]


class Answers(r.PageInfo):
    question_id: r.ID
    definition: str
    roles: list[str]
    items: list[Answer]
    mathematical_id: NotRequired[str | None]
    columns: NotRequired[list[Role]]
