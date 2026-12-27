"""The resident grammar. Bind a verb, optional noun and typed destination to one request parser.

Only inspect the command head and standalone selectors. Titles, prose, filenames,
option values and any following references belong to the selected parser.
"""
from dataclasses import dataclass

from .client.addresses import CODE, STABLE
from .client.cli_objects import READERS


@dataclass(frozen=True)
class Form:
    head: str
    kinds: str = ''
    flags: tuple = ()

    def matches(self, kind, flags):
        return (not self.kinds or bool(kind) and kind in self.kinds) and all(f in flags for f in self.flags)


FORMS = {
    **{name: Form('list ' + name) for name in '''guilds history reports restrictions issues promises clauses spaces
        drafts people records work-links article-relations discussion-links invites'''.split()},
    'inbox': Form('list chats'), 'pending-mail': Form('list chats', 'G', ('--unread',)),
    'messages': Form('list messages'), 'space-messages': Form('list messages', 'S'),
    'space-offers': Form('list offers'), 'draft-grants': Form('list grants'),
    'polls': Form('list polls', 'R'), 'space-polls': Form('list polls', 'S'), 'my-polls': Form('list polls', 'G'),
    'issue-comments': Form('list comments'), 'search': Form('list articles'),
    'discussions': Form('list discussions'), 'search-discussions': Form('list discussions', 'G', ('--keyword',)),
    'discussion-watches': Form('list watches'), 'discussion-updates': Form('list discussions', 'G', ('--unread',)),
    'discussion-unread': Form('list posts', 'C', ('--unread',)),
    'revision-updates': Form('list revisions', 'G', ('--unread',)),
    'memory': Form('list memories'),
    **{name: Form('read ' + name) for name in ('wallet', 'ubi', 'fund', 'budget', 'attention')},
    **{name: Form('read', kind) for kind, (name, _) in READERS.items() if kind not in 'REX'},
    'space-message': Form('read', 'M', ('--space',)),
    'unread': Form('read', 'R', ('--unread',)), 'context': Form('read', 'R', ('--unread', '--context')),
    'chat': Form('send', 'G', ('--public',)), 'dm': Form('send', 'U'), 'send': Form('send', 'RM'),
    'send-space': Form('send', 'S'), 'comment-issue': Form('send', 'I'),
    'discuss': Form('send', 'D'), 'reply-discussion': Form('send', 'CP'),
    'read-chat': Form('ack', 'RM'), 'mark-revision': Form('ack', 'D', ('--revision',)),
    'mark-discussion': Form('ack', 'C', ('--through',)),
    'watch-article': Form('watch', 'D'), 'watch-discussion': Form('watch', 'C'),
    'drop-discussion-watch': Form('watch', 'X', ('--off',)),
    'unblock': Form('block', 'U', ('--off',)), 'block': Form('block', 'U'),
    'group': Form('create group'), 'create-space': Form('create space'), 'create-clause': Form('create clause'),
    'write-draft': Form('create draft'), 'open-budget': Form('create budget'),
    'open-poll': Form('create poll', 'R'), 'open-space-poll': Form('create poll', 'S'),
    'post-issue': Form('publish issue'), 'publish-profile': Form('publish profile'),
    'publish-article': Form('publish article'), 'article-draft': Form('read sources'),
    'hide-profile': Form('withdraw profile'), 'withdraw-message': Form('withdraw', 'M'),
    'withdraw-discussion-post': Form('withdraw', 'P'), 'withdraw-article': Form('withdraw', 'D'),
    'withdraw-promise': Form('withdraw', 'V'), 'withdraw-record': Form('withdraw record'),
    'edit-clause': Form('edit', 'H'), 'edit-issue': Form('edit', 'I'), 'delete-clause': Form('delete', 'H'),
    'close-issue': Form('close', 'I'), 'close-budget': Form('close', 'X'), 'reopen-issue': Form('reopen', 'I'),
    'draft-access': Form('access', 'F'), 'article-access': Form('access', 'D'),
    'offer-space': Form('offer', 'S'), 'leave-space': Form('leave', 'S'), 'poll-vote': Form('vote', 'L'),
    'make-promise': Form('sign'), 'fulfil-promise': Form('fulfil', 'V'), 'fill-clause': Form('fill', 'H'),
    'attach-promise': Form('attach', 'V'), 'detach-promise': Form('detach', 'V'),
    'back-promise': Form('back', 'V'), 'confirm-delivery': Form('confirm', 'E'),
    'propose-record': Form('propose record'), 'approve-record': Form('approve record'),
    'appeal-restriction': Form('appeal', 'X'), 'forget-memory': Form('forget'),
    'decide-space': Form('accept', 'X'), 'say': Form('say', 'URM'),
    'resolve-chat': Form('close round', 'R'), 'use-backup': Form('use backup'),
    'revoke-invite': Form('withdraw invite'), 'revoke-recovery': Form('withdraw recovery'),
    'enroll-recovery': Form('create recovery'), 'claim-ubi': Form('claim ubi'),
    'dismiss-report': Form('dismiss report'), 'lift-restriction': Form('lift restriction'),
    'set-duty': Form('set duty'), 'set-discussion-alerts': Form('set discussion-alerts'),
    'set-dm-retention': Form('set dm-retention'),
    'lease-name': Form('lease name'), 'renew-name': Form('renew name'), 'release-name': Form('release name'),
    'memory-keygen': Form('create memory-key'), 'keygen': Form('create member-key'),
    'node-keygen': Form('create node-key'), 'verify-key': Form('verify key'), 'pin-node': Form('pin node'),
    'save-memory': Form('save memory'), 'retry-memory': Form('retry memory'), 'read-memory': Form('export memory'),
}


def kind_of_ref(value):
    match = CODE.fullmatch(value) or STABLE.fullmatch(value)
    return match[1] if match else ''


def form(action):
    return FORMS.get(action) or Form(action)


def forms(pages, head):
    return [name for name in pages if form(name).head == head]


def route(parser, argv):
    """Return the internal operation with arguments for its own strict parser."""
    if CODE.fullmatch(argv[0]):
        argv = ['read', *argv]
    head, *args = argv
    if args and (forms(parser.pages, head + ' ' + args[0]) or (head == 'withdraw' and args[0] == 'offer')):
        head += ' ' + args.pop(0)
    if head in ('help', 'relay'):
        return argv
    if args in (['--help'], ['-h']):
        return ['help', *head.split()]
    if head in ('accept', 'decline', 'return', 'withdraw offer'):
        if not args or kind_of_ref(args[0]) != 'X':
            parser.error('请从 list offers ⟬G1⟭ 或空间名单中选择邀请。')
        return ['decide-space', args[0], head.split()[0], *args[1:]]
    prefix = args[:args.index('--')] if '--' in args else args
    flags = {s.partition('=')[0] for s in prefix if s.startswith('--')}
    kind = kind_of_ref(args[0]) if args else ''
    if head == 'read':
        if not flags or flags == {'--next'}:
            if any(not kind_of_ref(arg) for arg in args if arg != '--next'):
                parser.error('请指定原件短码或稳定引用。')
            return ['read', *args]
        if kind == 'R' and '--unread' not in flags:
            return ['messages', *args]
    if head == 'list messages' and '--unread' in flags:
        head = 'read'
        if kind != 'R':
            parser.error('请用 list messages ⟬R2⟭ --unread。')
    if head == 'send' and kind == 'G' and '--public' not in flags:
        parser.error('全公会可见。确认要公开请用 send ⟬G1⟭ --public。')
    candidates = [name for name in forms(parser.pages, head) if form(name).matches(kind, flags) and name != 'read']
    if not candidates:
        if head == 'send' and not kind:
            return ['send', *args]  # Report missing arguments and option values at the send page.
        parser.error('请核对动作、宾语和目标短码。用 yonder help 动作 查看用法。')
    action = max(candidates, key=lambda name: (len(form(name).flags), bool(form(name).kinds)))
    return [action, *args]
