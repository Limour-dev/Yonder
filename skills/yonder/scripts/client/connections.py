"""What can be found from an original, without looking it up or assuming access."""
from dataclasses import dataclass

from .addresses import located
from .text_refs import CROSS_GUILD


# Commands are private enclosures, not invitations to look up their circulation.
MENTIONED = (frozenset(CROSS_GUILD) - {'C'}) | {'M'}
PARTICIPANTS = MENTIONED | {'F', 'L'}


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

    def followups(self):
        """Which later works refer back to this particular original, and how?"""
        if self.suffix:
            return
        if self.kind == 'F':
            yield Followup('drafts', 'parent_draft_id', '这一版的续稿', '谁续写了这一版？')
            yield Followup('drafts', 'cited_draft_id', '引用这一版的手稿', '哪些手稿引用了它？')
            yield Followup('search', 'draft_id', '后来发表的文献', '顺着续稿和引文，找后来发表的文献')
        elif self.kind == 'I':
            yield Followup('promises', 'issue_id', '展示的承诺', '谁在这里展示了承诺？')
        elif self.kind == 'V':
            yield Followup('promises', 'subject_promise_id', '引据它的承诺', '谁引用了这份承诺？')
