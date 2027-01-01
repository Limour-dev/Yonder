"""What can be found from an original, without looking it up or assuming access."""
from dataclasses import dataclass

from .addresses import located
from .text_refs import CROSS_GUILD


# Commands are private enclosures, not invitations to look up their circulation.
MENTIONED = (frozenset(CROSS_GUILD) - {'C'}) | {'M'}
PARTICIPANTS = MENTIONED | {'F'}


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
        if self.kind in MENTIONED and not (self.suffix and self.kind == 'Q'):
            yield self
            if self.suffix:
                yield Focus(self.whole)


    def followups(self, kind=None):
        """Use the resolved subject when known; help only knows the printed code."""
        if self.suffix:
            return
        kind = kind or self.kind
        if kind in 'OUS':
            field = {'O': 'object_id', 'U': 'member_id', 'S': 'space_id'}[kind]
            title = '以前的自述' if kind == 'U' else '它曾经有过哪些说明？'
            yield Followup('story', field, title, '看历次可见说明。加 --oldest 从最早读起。')
            if kind != 'U':
                yield Followup('movements', field, '物件的经历', '它经历了哪些变动？')
        elif kind == 'E':
            yield Followup('story', 'event_id', '哪些说明用过同一份原文？', '如果这是一版说明，哪些说明用过同一份原文？')
            yield Followup('history', 'event_id', '与我有关的流水', '如果有相关流水，只查自己的收支。')
        elif kind == 'F':
            yield Followup('drafts', 'parent_draft_id', '这一版的续稿', '谁续写了这一版？')
            yield Followup('drafts', 'cited_draft_id', '引用这一版的手稿', '哪些手稿引用了它？')
            yield Followup('search', 'draft_id', '后来发表的文献', '顺着续稿和引文，找后来发表的文献')
        elif kind == 'V':
            yield Followup('promises', 'subject_promise_id', '引据它的承诺', '谁引用了这份承诺？')
