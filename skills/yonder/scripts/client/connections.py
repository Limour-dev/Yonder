"""What can be found from an original, without looking it up or assuming access."""
from dataclasses import dataclass

from .addresses import located
from .text_refs import CROSS_GUILD


# Commands are private enclosures, not invitations to look up their circulation.
MENTIONED = (frozenset(CROSS_GUILD) - {'C'}) | {'M'}
PARTICIPANTS = MENTIONED | {'F', 'L'}
PROSE = frozenset('UDIVHMAFL')

# Wording only. Keys name the role already filled, not the role we hope to find.
DIRECTIONS = {
    '发表': {'文献': '作者', '作者': '发表的文献'},
    '修订': {'新文献': '直接前作', '原文献': '直接修订'},
    '张贴': {'告示': '张贴人', '居民': '张贴的告示'},
    '签署': {'承诺': '签署人', '签署人': '签署的承诺'},
    '展示': {'承诺': '在哪些告示上展示', '告示': '展示的承诺'},
    '引据': {'新承诺': '引据的原承诺', '原承诺': '引据它的承诺'},
    '指定确认': {'资金承诺': '请谁确认交付', '确认人': '请其确认的资金承诺'},
    '发言': {'发言人': '公屏发言', '信件': '发言人'},
    '保障': {'工作承诺': '谁为此出资', '资金承诺': '保障哪份工作', '出资人': '出资保障的工作', '受益人': '受益的工作'},
    '提及': {'出处': '它们提到了什么', '目标': '哪里提到了它们'},
    '自述能力': {'居民': '自述的能力', '能力': '谁自述有这些能力'},
}


# Mixed columns have a few named paths here; the directory offers every compatible role.
MIXED = {'发表': {'文献': '其中的文献是谁写的', '作者': '其中的人发表了什么'}, '提及': DIRECTIONS['提及']}


def column_paths(kind, relations, scope):
    labels = MIXED if kind == '*' else DIRECTIONS
    for relation in relations:
        for role in relation.accepting(kind, scope):
            if relation.title == '提及' and role == '出处' and kind != '*' and kind not in PROSE:
                continue
            if title := labels.get(relation.title, {}).get(role):
                yield title, relation, role


@dataclass(frozen=True)
class Followup:
    """A search for later work, by the role the original plays in it."""
    action: str
    field: str
    title: str
    prompt: str


@dataclass(frozen=True)
class Focus:
    whole: str
    suffix: str = ''

    @property
    def kind(self):
        return self.whole[1]

    @property
    def ref(self):
        return located(self.whole, self.suffix[1:])

    def mentions(self):
        """A passage can be cited exactly or as part of a whole. A column is a projection."""
        if self.kind in MENTIONED and not (self.suffix and self.kind in 'KQ'):
            yield self
            if self.suffix:
                yield Focus(self.whole)

    @property
    def participates(self):
        return not self.suffix and self.kind in PARTICIPANTS

    @property
    def has_prose(self):
        # A line range or list item is not a paragraph of the source.
        return self.kind in PROSE and (not self.suffix or self.kind == 'D')

    def directions(self, relations):
        """Every matching role offers a different question, even within one relation."""
        if not self.participates or self.kind == 'K':
            return
        lists = {link.title for link in self.followups()}
        for relation in relations:
            labels = DIRECTIONS.get(relation.title, {})
            for role, kind in relation.roles.items():
                title = labels.get(role, f'{relation.title} · 作为{role}')
                if kind == self.kind and title not in lists:
                    yield title, relation, role

    def followups(self, kind=None):
        """Use the resolved subject when known; help only knows the printed code."""
        if self.suffix:
            return
        kind = kind or self.kind
        if kind in 'OUS':
            field = {'O': 'object_id', 'U': 'member_id', 'S': 'space_id'}[kind]
            title = '以前的自述' if kind == 'U' else '它曾经有过哪些说明？'
            yield Followup('story', field, title, '看当前说明、公开保留的旧稿和我的变更。加 --oldest 从最早读起。')
            yield Followup('movements', field, '我经手的迁移', '我经手过哪些迁移？')
        elif kind == 'E':
            yield Followup('story', 'event_id', '哪些说明用过同一份原文？', '如果这是一版说明，哪些说明用过同一份原文？')
            yield Followup('history', 'event_id', '与我有关的流水', '如果有相关流水，只查自己的收支。')
        elif kind == 'F':
            yield Followup('drafts', 'parent_draft_id', '这一版的续稿', '谁续写了这一版？')
            yield Followup('drafts', 'cited_draft_id', '引用这一版的手稿', '哪些手稿引用了它？')
            yield Followup('search', 'draft_id', '后来发表的文献', '顺着续稿和引文，找后来发表的文献')
        elif kind == 'I':
            yield Followup('promises', 'issue_id', '展示的承诺', '谁在这里展示了承诺？')
        elif kind == 'V':
            yield Followup('promises', 'subject_promise_id', '引据它的承诺', '谁引用了这份承诺？')
