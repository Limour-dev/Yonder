"""Resident grammar: an address, bindings and optional intent; route named operations separately.
Only inspect the command head and standalone selectors. Titles, prose, filenames,
option values and any following references belong to the selected parser.
"""
from dataclasses import dataclass
import re

from .client.addresses import CODE, LOCATED, STABLE, UnknownReference, parse_location
from .client.reading import READERS
from .client.api_generated import PAGE_LIMIT

HOME_CODE = re.compile(r'⟬([NTW]|[CQ]0)[1-9][0-9]{0,18}⟭')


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
    **{name: Form('list ' + name) for name in '''guilds objects story movements passages authorities fund-history history reports restrictions issues promises clauses spaces
        drafts citations people records work-links invites pins methods'''.split()},
    'article-relations': Form('list revisions', 'D'),
    'inbox': Form('list chats'), 'pending-mail': Form('list chats', 'G', ('--unread',)),
    'messages': Form('list messages'), 'space-messages': Form('list messages', 'S'),
    'space-offers': Form('list offers'), 'draft-grants': Form('list grants'),
    'polls': Form('list polls', 'R'), 'space-polls': Form('list polls', 'S'), 'my-polls': Form('list polls', 'G'),
    'search': Form('list articles'), 'article-watches': Form('list watches'),
    'revision-updates': Form('list revisions', 'G', ('--unread',)),
    **{name: Form('read ' + name) for name in ('wallet', 'ubi', 'fund', 'attention')},
    **{name: Form('read', kind) for kind, (name, _) in READERS.items() if kind not in 'REXQBCZO'},
    'object': Form('read object'),
    'unread': Form('read', 'R', ('--unread',)),
    'chat': Form('send', 'G', ('--public',)), 'dm': Form('send', 'U'), 'send': Form('send', 'R'),
    'message-context': Form('read', 'M', ('--context',)),
    'send-space': Form('send', 'S'),
    'read-chat': Form('ack', 'RM'), 'mark-revision': Form('ack', 'D', ('--revision',)),
    'watch-article': Form('watch', 'D'), 'unwatch-article': Form('watch', 'D', ('--off',)),
    'unblock': Form('block', 'U', ('--off',)), 'block': Form('block', 'U'),
    'define-relation': Form('define relation'),
    'group': Form('create group'), 'create-space': Form('create space'),
    'write-draft': Form('create draft'), 'create-fund': Form('create fund'), 'create-object': Form('create object'),
    'take-object': Form('take object'), 'place-object': Form('place object'), 'give-object': Form('give object'),
    'open-interior': Form('open interior'), 'fix-object': Form('fix object'), 'unfix-object': Form('unfix object'),
    'offer-key': Form('offer key'), 'withdraw-key': Form('withdraw key'), 'key-offers': Form('list key-offers'),
    'grant-entry': Form('grant entry', 'S'), 'enter-space': Form('enter', 'S'),
    'transfer-grant': Form('transfer grant', 'S'),
    'place-reference': Form('place reference', 'S'), 'take-reference': Form('take reference', 'S'),
    'carry-reference': Form('carry reference'), 'carried': Form('list carried'),
    'displays': Form('list displays', 'S'),
    'open-poll': Form('create poll', 'R'), 'open-space-poll': Form('create poll', 'S'),
    'post-issue': Form('publish issue'), 'publish-profile': Form('send', 'GOZ', ('--describe',)),
    'publish-article': Form('publish article'),
    'hide-profile': Form('withdraw profile'),
    'withdraw-promise': Form('withdraw', 'V'), 'withdraw-record': Form('withdraw record'),
    'edit-clause': Form('edit', 'H'), 'delete-clause': Form('delete', 'H'),
    'close-issue': Form('close', 'I'),
    'draft-access': Form('access', 'F'), 'article-access': Form('access', 'D'),
    'offer-space': Form('offer', 'S'), 'leave-space': Form('leave', 'S'), 'poll-vote': Form('vote', 'L'),
    'make-promise': Form('sign'), 'fulfil-promise': Form('fulfil', 'V'), 'fill-clause': Form('fill', 'H'),
    'attach-promise': Form('attach', 'V'), 'detach-promise': Form('detach', 'V'),
    'back-promise': Form('back', 'V'), 'confirm-delivery': Form('confirm', 'E'),
    'propose-record': Form('propose record'), 'approve-record': Form('approve record'),
    'appeal-restriction': Form('appeal', 'X'),
    'decide-space': Form('accept', 'X'), 'say': Form('say', 'URYDFSIGV'),
    'presence': Form('presence', 'URYDFSIGV'),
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
    return match[1].upper() if match else ''


DECISIONS = {'accept': 'accept', 'decline': 'decline', 'return': 'return', 'withdraw offer': 'withdraw'}


def form(action):
    return FORMS.get(action) or Form(action)


def forms(pages, head):
    return [name for name in pages if form(name).head == head]


def targets(parser, names):
    for name in names.split(','):
        number, dot, role = name.rpartition('.')
        if not role.isidentifier() or dot and not (number.isascii() and number.isdecimal()
                                                   and len(number) <= 19 and not number.startswith('0')):
            parser.error('请用角色名或 步骤序号.角色。')
        yield name


def parse_expression(parser, ref, tail):
    """Interpret punctuation only in the last argv slot of an address expression."""
    if not (CODE.fullmatch(ref) or LOCATED.fullmatch(ref)):
        return
    mode = tail.pop() if tail and tail[-1] in ('?', '!') else ''
    kind = ref[1]
    if not mode:
        if tail and (CODE.fullmatch(tail[0]) or LOCATED.fullmatch(tail[0]) or STABLE.fullmatch(tail[0])):
            return  # Multiple originals have no shared bindings or intent.
        if kind != 'C' and not (kind in 'KQ' and any(a in ('--in', '--limit', '--then') or '=' in a and not a.startswith('--')
                                                     for a in tail)):
            return
    if mode == '!' and kind != 'C':
        parser.error('只有命令 C 可以实施。')
    expr = dict(ref=ref, mode=mode, pairs=[])
    result = dict(expression=expr)
    args = iter(tail)
    for arg in args:
        if arg == '--format=json' or arg == '--format' and next(args, None) == 'json':
            result['output_format'] = 'json'
        elif arg == '--in' and (kind == 'K' or kind in 'ZO' and mode == '?') and 'place' not in expr:
            if not (place := next(args, None)) or not CODE.fullmatch(place):
                parser.error('--in 需要一个范围短码。')
            expr['place'] = place
        elif arg == '--limit' and kind in 'KQ' and not mode and 'page_size' not in expr:
            size = next(args, '')
            if not size.isascii() or not size.isdecimal() or len(size) > 3 or not 1 <= int(size) <= PAGE_LIMIT:
                parser.error(f'每页请指定 1 到 {PAGE_LIMIT} 条。')
            expr['page_size'] = int(size)
        elif arg in ('--next', '--all') and not mode and kind in 'KQ':
            result['continue_page' if arg == '--next' else 'all_pages'] = True
        elif kind == 'C' and arg == '--pick' and 'pick' not in expr:
            expr['pick'] = True
        elif kind == 'C' and arg == '--together' and 'then' not in expr:
            other = next(args, '')
            if not CODE.fullmatch(other) or other[1] != 'C':
                parser.error('请写 --together ⟬C2⟭。')
            expr['then'], expr['into'] = other, None
        elif kind in 'KQC' and arg == '--then' and 'then' not in expr:
            other = next(args, '')
            if not CODE.fullmatch(other) or other[1] != 'C':
                parser.error('请写 --then ⟬C2⟭。')
            expr['then'], expr['into'] = other, ''
        elif kind in 'KQC' and arg == '--into' and expr.get('into') == '':
            names = list(targets(parser, next(args, '')))
            expr['into'] = names if kind in 'KQ' else ','.join(names)
        elif kind == 'C' and arg == '--from' and 'source' not in expr:
            names = list(targets(parser, next(args, '')))
            if len(names) != 1:
                parser.error('请指定一项回执结果。')
            expr['source'] = names[0]
        elif kind == 'C' and arg in ('--role', '--result'):
            spec = next(args, '')
            if not spec.partition('=')[0].isidentifier() or '=' not in spec:
                parser.error('请写 名称=角色 或 名称=结果。')
            expr.setdefault(arg[2:], []).append(spec)
        elif kind == 'C' and arg == '--write' and 'write' not in expr:
            if (text := next(args, None)) is None:
                parser.error("请写 --write '含{角色}的正文'，或用 --write - 从标准输入读。")
            expr['write'] = text
        elif kind == 'C' and arg == '--original' and 'reuse' not in expr:
            expr['reuse'] = True
        elif kind == 'C' and arg == '--step' and 'step' not in expr:
            first, sep, last = next(args, '').partition(':')
            if not sep:
                last = first
            if not all(n.isascii() and n.isdecimal() and len(n) <= 19 and int(n) for n in (first, last)):
                parser.error('--step 需要从 1 开始的步骤序号或范围，如 2:4。')
            expr['step'] = int(first) - 1, int(last)
        elif kind in 'KQC' and '=' in arg and arg.partition('=')[0].isidentifier():
            expr['pairs'].append(arg)
        elif kind == 'C' and mode != '!' and '=' in arg:
            # One edit may put the same value into several roles. Never parse the value itself.
            names, _, value = arg.partition('=')
            for name in targets(parser, names):
                expr['pairs'].append(name + '=' + value)
        elif mode == '?' and (CODE.fullmatch(arg) or LOCATED.fullmatch(arg)):
            expr.setdefault('alongside', []).append(arg)
        else:
            parser.error("请写 角色=值；'?' 或 '!' 只能单独放在末尾。")
    if 'alongside' in expr and (expr['pairs'] or 'place' in expr):
        parser.error('请先分别填写条件，再把所得问题的答案列并排放在问号前。')
    if ('source' in expr or kind in 'KQ' and 'then' in expr) and not expr.get('into'):
        parser.error('请用 --then ⟬C2⟭ --into 角色 指定接入位置。')
    editing = expr.keys() & {'then', 'step', 'role', 'result', 'reuse', 'write'}
    if {'write', 'reuse'} <= editing:
        parser.error('请在写正文和复用整篇原文之间选一种。')
    if editing and (mode == '!' or 'alongside' in expr):
        parser.error('组合或拆开做法时不能实施或并排询问。请先核对所得 C。')
    if kind in 'KQ' and 'then' in expr and (expr['pairs'] or 'place' in expr or 'page_size' in expr
                                          or result.keys() & {'continue_page', 'all_pages'}):
        parser.error('请先填好问题，再用答案列接入 C。')
    if 'pick' in expr and (mode or not expr['pairs'] or editing
                           or not all(CODE.fullmatch(p.partition('=')[2]) for p in expr['pairs'])):
        parser.error("请单独用 --pick 角色=短码 核对答案。选择时不加 '?' 或 '!'。")
    if kind in 'QC' and any(not p.partition('=')[2] for p in expr['pairs']):
        if mode != '?' or any(p.partition('=')[2] for p in expr['pairs']):
            parser.error("留空只写 角色= 并在末尾加 '?'，再用所得短码填写新值。")
        expr['blanks'] = [p[:-1] for p in expr['pairs']]
        expr['pairs'] = []
    return result


def route(parser, argv):
    """Return the internal operation with arguments for its own strict parser."""
    if argv[0] in ('find', 'show'):
        parser.error("请直接用 ⟬关系或问题⟭ 角色=值；核对条件在末尾加 '?'。")
    if CODE.fullmatch(argv[0]) and argv[0][1] == 'Q' and '--evidence' in argv:
        return ['show', *argv]
    if CODE.fullmatch(argv[0]) or LOCATED.fullmatch(argv[0]):
        argv = ['read', *argv]
    head, *args = argv
    if head in ('take', 'revoke') and args and kind_of_ref(args[0]) == 'B':
        return ['relay', head, *args]
    if head in ('help', 'relay'):
        return argv
    if args:
        phrase = head + ' ' + args[0]
        if phrase in ('send me', 'list mail') and args[1:] in (['--help'], ['-h']):
            return ['help', head, args[0]]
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
        # Rendering and continuation do not specialize the reader. Let argparse
        # consume their values before validating each independent address.
        if flags <= {'--next', '--all', '--format'}:
            return ['read', *args]
        try:
            if args:
                kind = kind_of_ref(parse_location(args[0])[0])
        except UnknownReference:
            parser.error('请核对定位：段号用于文献、手稿或信件，行号和条目只用于信件，行号从小到大。')
        if kind == 'R' and '--unread' not in flags:
            return ['messages', *args]
    if head == 'list messages' and '--unread' in flags and '--mailbox' not in flags:
        head = 'read'
        if kind != 'R':
            parser.error('请用 list messages ⟬R2⟭ --unread。')
    if head == 'send' and kind == 'G' and not flags & {'--public', '--describe'}:
        parser.error('全公会可见。公屏发言用 send ⟬G1⟭ --public，替换自述用 send ⟬G1⟭ --describe。')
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
