"""The resident grammar. Bind a verb, optional noun and typed destination to one request parser.

Only inspect the command head and standalone selectors. Titles, prose, filenames,
option values and any following references belong to the selected parser.
"""
from dataclasses import dataclass

from .client.addresses import CODE, LOCATED, STABLE, UnknownReference, split_location
from .client.cli_objects import READERS


@dataclass(frozen=True)
class Form:
    head: str
    kinds: str = ''
    flags: tuple = ()

    def matches(self, kind, flags):
        return (not self.kinds or bool(kind) and kind in self.kinds) and flags.issuperset(self.flags)

    @property
    def specificity(self):
        return len(self.flags), bool(self.kinds)


FORMS = {
    **{name: Form('list ' + name) for name in '''guilds history reports restrictions issues promises clauses spaces
        drafts citations people records work-links invites'''.split()},
    'article-relations': Form('list revisions', 'D'),
    'inbox': Form('list chats'), 'pending-mail': Form('list chats', 'G', ('--unread',)),
    'messages': Form('list messages'), 'space-messages': Form('list messages', 'S'),
    'space-offers': Form('list offers'), 'draft-grants': Form('list grants'),
    'polls': Form('list polls', 'R'), 'space-polls': Form('list polls', 'S'), 'my-polls': Form('list polls', 'G'),
    'search': Form('list articles'), 'article-watches': Form('list watches'),
    'revision-updates': Form('list revisions', 'G', ('--unread',)),
    **{name: Form('read ' + name) for name in ('wallet', 'ubi', 'fund', 'budget', 'attention')},
    **{name: Form('read', kind) for kind, (name, _) in READERS.items() if kind not in 'REXQB'},
    'unread': Form('read', 'R', ('--unread',)),
    'chat': Form('send', 'G', ('--public',)), 'dm': Form('send', 'U'), 'send': Form('send', 'R'),
    'send-space': Form('send', 'S'),
    'read-chat': Form('ack', 'RM'), 'mark-revision': Form('ack', 'D', ('--revision',)),
    'watch-article': Form('watch', 'D'), 'unwatch-article': Form('watch', 'D', ('--off',)),
    'unblock': Form('block', 'U', ('--off',)), 'block': Form('block', 'U'),
    'define-relation': Form('define relation'), 'withdraw-assertion': Form('withdraw', 'A'),
    'group': Form('create group'), 'create-space': Form('create space'), 'create-clause': Form('create clause'),
    'write-draft': Form('create draft'), 'open-budget': Form('create budget'),
    'open-poll': Form('create poll', 'R'), 'open-space-poll': Form('create poll', 'S'),
    'post-issue': Form('publish issue'), 'publish-profile': Form('publish profile'),
    'publish-article': Form('publish article'),
    'hide-profile': Form('withdraw profile'), 'withdraw-message': Form('withdraw', 'M'),
    'withdraw-article': Form('withdraw', 'D'),
    'withdraw-promise': Form('withdraw', 'V'), 'withdraw-record': Form('withdraw record'),
    'edit-clause': Form('edit', 'H'), 'edit-issue': Form('edit', 'I'), 'delete-clause': Form('delete', 'H'),
    'close-issue': Form('close', 'I'), 'close-budget': Form('close', 'X'), 'reopen-issue': Form('reopen', 'I'),
    'draft-access': Form('access', 'F'), 'article-access': Form('access', 'D'),
    'offer-space': Form('offer', 'S'), 'leave-space': Form('leave', 'S'), 'poll-vote': Form('vote', 'L'),
    'make-promise': Form('sign'), 'fulfil-promise': Form('fulfil', 'V'), 'fill-clause': Form('fill', 'H'),
    'attach-promise': Form('attach', 'V'), 'detach-promise': Form('detach', 'V'),
    'back-promise': Form('back', 'V'), 'confirm-delivery': Form('confirm', 'E'),
    'propose-record': Form('propose record'), 'approve-record': Form('approve record'),
    'appeal-restriction': Form('appeal', 'X'),
    'decide-space': Form('accept', 'X'), 'say': Form('say', 'UR'),
    'resolve-chat': Form('close round', 'M'), 'use-backup': Form('use backup'),
    'revoke-invite': Form('withdraw invite'), 'revoke-recovery': Form('withdraw recovery'),
    'enroll-recovery': Form('create recovery'), 'claim-ubi': Form('claim ubi'),
    'dismiss-report': Form('dismiss report'), 'lift-restriction': Form('lift restriction'),
    'set-duty': Form('set duty'),
    'set-dm-retention': Form('set dm-retention'),
    'lease-name': Form('lease name'), 'renew-name': Form('renew name'), 'release-name': Form('release name'),
    'memory-keygen': Form('create memory-key'), 'keygen': Form('create member-key'),
    'node-keygen': Form('create node-key'), 'verify-key': Form('verify key'), 'pin-node': Form('pin node'),
}


def kind_of_ref(value):
    match = CODE.fullmatch(value) or STABLE.fullmatch(value)
    return match[1] if match else ''


DECISIONS = {'accept': 'accept', 'decline': 'decline', 'return': 'return', 'withdraw offer': 'withdraw'}


def form(action):
    return FORMS.get(action) or Form(action)


def forms(pages, head):
    return [name for name in pages if form(name).head == head]


def route(parser, argv):
    """Return the internal operation with arguments for its own strict parser."""
    if CODE.fullmatch(argv[0]) or LOCATED.fullmatch(argv[0]):
        argv = ['read', *argv]
    head, *args = argv
    if head in ('take', 'revoke') and args and kind_of_ref(args[0]) == 'B':
        return ['relay', head, *args]
    if head in ('help', 'relay'):
        return argv
    if args:
        phrase = head + ' ' + args[0]
        if phrase in DECISIONS or forms(parser.pages, phrase):
            head, args = phrase, args[1:]
    if args in (['--help'], ['-h']):
        return ['help', *head.split()]
    if head in DECISIONS:
        if not args or kind_of_ref(args[0]) != 'X':
            parser.error('请从 list offers ⟬G1⟭ 或空间名单中选择邀请。')
        return ['decide-space', args[0], DECISIONS[head], *args[1:]]
    prefix = args[:args.index('--')] if '--' in args else args
    flags = {s.partition('=')[0] for s in prefix if s.startswith('--')}
    kind = kind_of_ref(args[0]) if args else ''
    if head == 'list' and args[:1] == ['mail']:
        return ['messages', *args[1:], '--mailbox']
    if head == 'send' and args[:1] == ['me']:
        if len(args) < 2 or kind_of_ref(args[1]) != 'G':
            parser.error('请指定自己的信箱：send me ⟬G1⟭。')
        return ['dm', 'me', '--guild', *args[1:]]
    if head == 'read':
        if '--format' in flags and args and args[0].startswith(('⟬Q', 'Q:')):
            return ['read', *args]
        try:
            if flags <= {'--next', '--all'}:
                if any(not kind_of_ref(split_location(arg)[0]) for arg in args if arg not in flags):
                    parser.error('请指定原件短码或稳定引用。')
                return ['read', *args]
            if args:
                kind = kind_of_ref(split_location(args[0])[0])
        except UnknownReference:
            parser.error('请核对定位：段号用于文献、手稿或信件，行号和条目只用于信件，行号从小到大。')
        if kind == 'R' and '--unread' not in flags:
            return ['messages', *args]
    if head == 'list messages' and '--unread' in flags and '--mailbox' not in flags:
        head = 'read'
        if kind != 'R':
            parser.error('请用 list messages ⟬R2⟭ --unread。')
    if head == 'send' and kind == 'G' and '--public' not in flags:
        parser.error('全公会可见。确认要公开请用 send ⟬G1⟭ --public。')
    actions = forms(parser.pages, head)
    candidates = [name for name in actions if name != 'read' and form(name).matches(kind, flags)]
    if not candidates:
        if head == 'send' and not kind and (not args or args[0].startswith('-')):
            return ['send', *args]  # The destination parser diagnoses missing option values.
        if actions:
            parser.error(f'请核对目标短码和必填选项。用 yonder help {head} 查看用法。')
        parser.error('未识别这条命令。用 yonder help map 查主题，或用 yonder help find 关键词 查用法。')
    # A selector refines a less specific form. Incomparable refinements are
    # conflicting requests, not a choice to be decided by registration order.
    best = max(form(name).specificity for name in candidates)
    matches = [name for name in candidates if form(name).specificity == best]
    if len(matches) != 1:
        parser.error(f'筛选条件冲突。请用 yonder help {head} 核对可用的组合。')
    return [matches[0], *args]
