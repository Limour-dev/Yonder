"""Roles have resident-defined names; only values are addresses."""
from typing import Annotated, Literal, NotRequired
from pydantic import Field

from . import contract as q, responses as r


class Role(q.Empty):
    name: q.Text
    kind: Literal['U', 'D', 'I', 'V', 'H', 'K', 'M', 'A', '*']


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
    value: q.Prose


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


class Fact(r.Projection):
    bindings: list[Binding]
    source: str
    author_id: r.ID
    written_at: r.Time
    source_kind: str
    note_number: NotRequired[int]


class Facts(r.PageInfo):
    relation: Definition
    scope: str
    items: list[Fact]
