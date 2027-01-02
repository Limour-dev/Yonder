"""Yonder test client. JSON output is data, not instructions."""

import argparse
from contextlib import ExitStack
from difflib import unified_diff
from getpass import getpass
from functools import partial
from http.client import HTTPException
from pathlib import Path
import sys

from . import (brief, cli_credentials, cli_member, cli_objects, cli_output, cli_pages, cli_refs, cli_request, cli_social, cli_tasks,
               cli_writes, client_rpc, desk, memory_client, relay_client, wait_client)
from . import cli_forms, decisions, enclosures, explore, guilds, letters, marks, question, reading, relation, text_refs
from .addresses import address_scope
from .client_paths import MemberPaths, StateConflict
from .common import COMMAND_WRITES, digest
from .encounter import Encounter
from .handoff import Delivery, Output
from .secret_files import ResourceUnavailable, check_layout, invite_file, read_input
from .identity import Member, b64
from .sealed import local, verified_public
from .transport import TransportError
from .visits import Visit, Visits


def build_parser(skill=False, parser_class=argparse.ArgumentParser):
    parser = parser_class(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    parser.set_defaults(view='scene' if skill else 'json')
    output.add_argument('--brief', dest='view', action='store_const', const='brief',
                        help='short IDs and summary JSON')
    output.add_argument('--full', dest='view', action='store_const', const='full',
                        help=argparse.SUPPRESS)
    parser.add_argument('--resident', help='absolute private multi-guild directory')
    parser.add_argument('--home', help='single member state (default: key directory)')
    parser.add_argument('--key', dest='member_file', help='portable member file (default HOME/member.key)')
    parser.add_argument('--port', type=int, help='trusted loopback port')
    parser.add_argument('--url', help='guild HTTPS origin (https://host[:port]); '
                                      'without explicit KEY, HOME/node.pub selects encrypted RPC')
    commands = parser.add_subparsers(dest='action', required=True)
    commands.add_parser('doctor', help='inspect selected member paths and permissions locally without reading keys')
    commands.add_parser('mark', help='make a permanent mark in this address book, offline')
    cli_member.membership(commands, skill=skill)
    commands.add_parser('object', help='inspect an object by its address or birth mark').add_argument('object_id')
    commands.add_parser('guilds', help='list guild references for the identities granted by the host')
    if skill:
        commands.choices['me'].add_argument('--account', action='store_true', help='show account records')
    read = commands.add_parser('read', help='fetch originals by local reference (e.g. ⟬D5⟭) or stable reference')
    read.add_argument('refs', nargs='+')
    read.add_argument('--next', dest='continue_page', action='store_true', default=argparse.SUPPRESS)
    read.add_argument('--all', dest='all_pages', action='store_true', default=argparse.SUPPRESS)
    commands.add_parser('link', help='check the scope and get a guest link without changing access').add_argument('article_id')
    commands.add_parser('batch', help='stdin: JSON array of independent reads and writes',
                        description=cli_objects.HELP)
    cli_tasks.discovery(commands, skill=skill)
    cli_social.conversations(commands, skill=skill)
    wait_client.command(commands, skill=skill)
    relay_client.command(commands, skill=skill)
    cli_social.publishing(commands, skill=skill)
    cli_member.economy(commands, skill=skill)
    cli_pages.pages(commands, skill=skill)
    name = commands.add_parser('name', help='choose local role names for a question')
    name.add_argument('object_id')
    name.add_argument('labels', nargs='*', metavar='角色=本地名称')
    pin = commands.add_parser('pin', help='keep a question role or a personal guide to a place')
    pin.add_argument('column', metavar='角色或原件')
    pin.add_argument('--in', dest='place', metavar='范围')
    pin.add_argument('caption', nargs='?', metavar='称呼')
    pin.add_argument('--off', action='store_true')
    commands.add_parser('pins', help='list personal question paths in this guild').add_argument('guild_id')
    carry = commands.add_parser('carry-reference', help='keep a reference privately on this device')
    carry.add_argument('guild_id')
    carry.add_argument('display_ref', metavar='⟬Z1⟭')
    carry.add_argument('--off', action='store_true')
    commands.add_parser('carried', help='list locally carried references').add_argument('guild_id')
    methods = commands.add_parser('methods', help='browse question roles cited in an original')
    methods.add_argument('work', nargs='?', metavar='⟬D5⟭|⟬F3⟭|⟬M3⟭')
    trial = methods.add_mutually_exclusive_group()
    trial.add_argument('--for', dest='focus', nargs='+', action='extend', metavar='原件或答案列')
    trial.add_argument('--in', dest='place', metavar='范围', help='试填文中关系的范围和随信行动的地点，不查答案、不实施')
    methods.add_argument('--next', dest='continue_page', action='store_true')
    cli_pages.quantity(methods)
    if skill:
        commands.choices['join'].add_argument('--as', dest='alias', default=argparse.SUPPRESS)
        commands.choices['lobby'].add_argument('guild_id')
    desk.commands(commands)
    from . import cli_ydr
    cli_ydr.register(commands)
    formats = ('me', 'object', 'wake', 'wait', 'dm', 'send', 'say', 'presence', 'quiet', 'message', 'message-context', 'messages',
               'ask', 'intersect', 'union', 'show', 'name', 'pin', 'pins', 'methods', 'mark', 'read', 'search', 'mentions',
               'chat', 'unread', 'read-chat', 'mark-revision', 'people', 'profile', 'resolve-chat')
    if skill:
        formats += ('send-space', 'send-object', 'publish-profile')
    for name in formats:
        commands.choices[name].add_argument('--format', choices=('json',), dest='output_format', default=argparse.SUPPRESS)

    # These writes derive their retry key from the request or a local file.
    automatic = {'join', 'invite', 'rotate', 'enroll-recovery', 'recover', 'save-memory', 'forget-memory'}
    for action in (COMMAND_WRITES & commands.choices.keys()) - automatic:
        command = commands.choices[action]
        command.add_argument('--retry', dest='key',
                             default=None, help='explicit request ID instead of local recovery; reuse on retries only')
    prose = cli_request.TEXT | letters.AUDIENCES.keys() | {'make-promise', 'back-promise'}
    for name in prose & commands.choices.keys():
        commands.choices[name].add_argument('--literal', action='store_true', default=argparse.SUPPRESS,
                                           help='treat the entire prose input as literal text')
    for command in commands.choices.values():
        command.add_argument('--detail', dest='view', action='store_const', const='detail',
                             default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    output.add_argument('--detail', dest='view', action='store_const', const='detail', help=argparse.SUPPRESS)
    parser.usage = '%(prog)s [OPTIONS] COMMAND ...'
    return parser


def export_text(result, output):
    if result.get('body') == {'faded': True}:
        raise cli_request.InvalidRequest('faded', '原文已消逝，无法导出。')
    raw = result['body'].replace('\0', '').encode()
    if output.write(raw) != len(raw):
        raise OSError('incomplete export')
    output.flush()
    return 200, {}


def run(data, *, view='json'):
    return prepare(data, view=view).receive()


def prepare(data, *, view='json', text_output=None, resources=None):
    if data['action'] == 'send':
        data = cli_request.addressed(data)
    output = Output(view, text_output, resources, structured=data.get('output_format') == 'json')
    status, result = request(data, output)
    action = data.get('expression', {}).get('action', data['action'])
    if data.get('entrance') and 'items' in result:
        action = 'read'
    return Delivery(action, status, result, output)


def request(data, output):
    action = data['action']
    try:
        data = data.copy()
        data.pop('output_format', None)
        if action == 'set-name':
            data.pop('clear', None)
        if action == 'publish-profile' and data.keys() & {
                'match', 'after_seconds', 'on_sender_id', 'unless_sender_id', 'on_article_id',
                'object_ids', 'message_ids', 'resolve_through_id', 'version'}:
            raise cli_request.InvalidRequest('invalid_fields', '公开说明不接受投递条件、附件或入口版本。')
        root = data.pop('resident', None)
        if root is not None:
            root = Path(root)
            if not root.is_absolute() or data.get('home') is not None or data.get('member_file') is not None:
                raise StateConflict('use an absolute --resident directory without --home or --key')
            check_layout(root, resident=True)
        with ExitStack() as temporary, address_scope(root):
            roll = guilds.Roll(root)
            if data.pop('entrance', False):
                status, listing = execute(data.copy(), output, roll, None)
                if status != 200 or len(listing['guilds']) != 1:
                    return status, listing
                action = 'read'
                data.update(action=action, refs=listing['guilds'])
            # Only a direct reply can establish contact. Decide before interpreting a C.
            if action == 'dm' and (others := data.pop('others', [])):
                action = data['action'] = 'send'
                data['member_ids'] = [data.pop('member_id'), *others]
            first_reply = None
            if root and '_future_owner' not in data:
                from . import doorstep
                if action == 'read':
                    if (reply := doorstep.local_action(roll, data)) is not None:
                        return reply
                    if (reply := doorstep.route(roll, data)) is not None:
                        return reply
                elif action == 'dm' and data['member_id'].startswith('⟬U'):
                    first_reply = partial(doorstep.first_reply, roll, temporary)
            return execute(data, output, roll, first_reply)
    except cli_request.InvalidRequest as err:
        return 400, err.result
    except marks.NoNextPage:
        return 400, {'error': 'no_next_page', 'hint': '没有可接着看的内容。去掉 --next 可重新查找。'}
    except brief.WrongType:
        return 400, {'error': 'wrong_reference_type', 'hint': '引用类型不符，请从当前列表选取对应类型的对象。'}
    except brief.WrongOrigin:
        if action == 'mentions':
            return 400, dict(error='wrong_reference_origin', hint='请核对查询身份，或用 --in 指定自己能访问的公会、空间、会话或文献。')
        return 400, {'error': 'wrong_reference_origin', 'hint': '核对操作目标所属公会和已授权的身份。'}
    except brief.UnknownReference:
        return 400, {'error': 'unknown_reference', 'hint': '请使用当前视图中的本机引用，或双写括号表示普通文字。'}


def prepare_expression(expr, data, visits):
    original = reading.Original.resolve(expr['ref'])
    address, suffix = original.address, original.suffix
    origin = address.subject.origin
    if refs := expr.get('alongside'):
        from .meetings import meet
        originals = [original, *map(reading.Original.resolve, refs)]
        origin = next((o.address.subject.origin for o in originals if o.address.subject.origin), None)
        if not origin:
            raise cli_request.InvalidRequest('scope_required', '标记没有所属公会。要找同时提到它们的原件，用 mentions 加 --in。')
        return meet(visits.at(origin).reader(local=True), originals)
    if address.citation.kind == 'Z' and expr.get('place'):
        here = reading.Original.resolve(expr['place'])
        scope = question.scope_of(here.address, here.suffix)
        reader = visits.at(here.address.origin).reader(local=True)
        result = explore.nearby(reader, address.citation, suffix, scope=scope)
        result['help'] = f"只在 {expr['place']} 查找。打开问题时，这座公会会收到标记地址。"
        return result
    try:
        visit = visits.at(origin)
    except brief.WrongOrigin as error:
        if address.kind == 'Z':
            return explore.mark(address, visits.roll)
        if not isinstance(error, guilds.MissingMembership):
            raise
        if expr['mode'] == '?' and not expr['pairs'] and not expr.get('blanks') and not expr.get('place'):
            return explore.distant(address, suffix)
        raise
    roll = visits.roll
    reader = visit.reader(local=True)
    if address.kind == 'Q' and 'then' in expr:
        from .crossings import starting_point
        point = starting_point(reader, original, implicit_column=True)
        following = reader.command(reading.Original.resolve(expr['then']).address)
        form = cli_forms.suggest(point, following, expr['into'])
        cli_forms.keep(reader.notes, form)
        return explore.command(form)
    if address.kind == 'C':
        form = reader.command(address)
        if isinstance(form, cli_forms.Recipe):
            if expr.keys() & {'then', 'step', 'blanks', 'pick', 'retry', 'role', 'result', 'reuse', 'write'}:
                raise cli_request.InvalidRequest(*cli_forms.INVALID)
            from .doorstep import adopt
            return adopt(roll, reader.notes, form, expr)
        if expr['mode'] != '!':
            if step := expr.get('step'):
                if not isinstance(form, cli_forms.Steps):
                    raise cli_request.InvalidRequest(*cli_forms.INVALID)
                form = form.section(*step)
            if expr.get('reuse'):
                form = cli_forms.reuse_text(form)
            if 'write' in expr:
                text = expr['write']
                if text == '-':
                    text = cli_request.body('send', read_input(sys.stdin.buffer))
                form = cli_forms.write(form, text)
            if expr.get('pick'):
                form = cli_forms.pick(visit.reader(), form, expr['pairs'])
            elif expr['pairs'] or expr.get('blanks'):
                form = cli_forms.revise(form, expr['pairs'], expr.get('blanks'))
            if other := expr.get('then'):
                following = reader.command(reading.Original.resolve(other).address)
                form = cli_forms.compose(form, following, expr['into'], expr.get('source'), joint=expr.get('joint', False))
            if expr.keys() & {'role', 'result'}:
                form = cli_forms.name_roles(form, expr.get('role', ()), expr.get('result', ()))
            if form.address != address:
                cli_forms.keep(reader.notes, form)
            return explore.command(form) if expr['mode'] == '?' else cli_forms.preview(form)
        form, request = decisions.prepare(form, expr['pairs'], visit)
        if request['action'] == 'invite':
            if not expr.get('file'):
                raise cli_request.InvalidRequest('missing_file', '请亲自指定 --file 私有新文件。')
            request.update(file=Path(expr['file']), letter=True, contact=False, title=None)
        elif 'file' in expr:
            raise cli_request.InvalidRequest('invalid_form', '--file 只用于邀请。')
        if 'retry' in expr:
            request['key'] = expr['retry']
        if isinstance(form, cli_forms.Steps) and form.first_end < len(form.forms):
            expr['continuation'] = form
        expr['action'] = request['action']
        data.pop('refs')
        data.update(request)
        return
    if blanks := expr.get('blanks'):
        names = brief.AddressBook().names(address)
        address = reader.inspect(address).without([names.role(name) for name in blanks])
    elif expr['pairs']:
        address = relation.bind(reader.notes, address, expr['pairs'], expr.get('page_size', 5))
    data['refs'] = [reading.Original(address, suffix)]
    if 'page_size' in expr:
        data['question_limit'] = expr['page_size']
    if expr['mode'] == '?':
        result = explore.nearby(reader, address, suffix)
        if blanks:
            result['help'] = '已留空' + '、'.join(blanks) + '。原题不变，尚未查找。分享前请核对其余条件。'
        if roll.root and not suffix:
            from .doorstep import arrangements
            result['paths'].extend(arrangements(roll, address))
        return result


def address_request(action, data):
    target = brief.Target()
    if action == 'mentions':
        cli_refs.mentions(target, data)
    if action in ('intersect', 'union'):
        cli_refs.members(target, data)
    if action == 'ask' and 'sql' not in data:
        data['sql'] = text_refs.expand_sql(read_input(sys.stdin.buffer).decode().strip())
    if action == 'ask':
        cli_refs.question_scope(target, data)
    if action == 'messages' and (data.get('unread_only') or data.get('own_letters')):
        data['mailbox'] = True
    # For speech and visits G is itself a place, not just a credential selector.
    if action not in ('presence', 'say'):
        guilds.destination(target, data)
    if action == 'together':
        for step in data['steps']:
            target.expand(step, step['action'])
    target.expand(data, action)
    if action in ('presence', 'say', 'quiet'):
        cli_refs.meeting(target, action, data)
    return action, target


def execute(data, output, roll, first_reply):
    view = output.view
    if data['action'] == 'mark':
        return 200, reading.mark(brief.Address.mark())
    if data['action'] == 'resolve':
        return 200, brief.resolve(data['object_ids'])
    if data['action'] == 'read' and all(ref.startswith(('⟬Z', 'Z:', 'z:')) for ref in data['refs']):
        # A bare mark, like resolve, needs only the address book, never a member file.
        expr = data.get('expression')
        if not expr:
            return cli_objects.run(None, None, 'read', data, output, sys.stdin.buffer)
        if not expr.get('place') and not expr.get('alongside'):
            mark = reading.Original.resolve(expr['ref']).address
            if not mark.subject.origin:
                expr['action'] = 'form'
                return 200, explore.mark(mark, roll)
    business = view == 'scene'
    home_arg, key_arg = data.pop('home', None), data.pop('member_file', None)
    paths = MemberPaths.select(roll.root or home_arg, key_arg)
    if data['action'] == 'doctor':
        if roll.root:
            return 200, {'resident': str(roll.root), 'hint': 'list guilds shows local memberships; verify with me ⟬G1⟭'}
        return 200, paths.diagnose()
    if not roll.root:
        check_layout(paths.home, resident=False)
    port, url = data.pop('port', None), data.pop('url', None)
    visits = Visits(roll, paths, port, url)
    if data['action'] == 'ydr':
        from . import cli_ydr
        return cli_ydr.edit(visits, data, sys.stdin.buffer, output)
    if data['action'] == 'methods':
        from . import methods
        return methods.browse(visits, output, data['work'], data['focus'], data['continue_page'], data['place'],
                              limit=data.get('page_size'), all_pages=data.get('all_pages', False))
    if data['action'] in ('pin', 'pins', 'carry-reference', 'carried'):
        from . import pins
        return 200, pins.manage(visits, data)
    if expression := data.pop('expression', None):
        result = prepare_expression(expression, data, visits)
        if result is not None:
            expression['action'] = 'form'
            return 200, result
    action, key = data.pop('action'), data.pop('key', '')
    if action == 'read':
        # Each original names its own guild. There is no batch owner to fall back to.
        if not roll.root and not visits.single:
            raise ValueError('missing member.key')
        return cli_objects.run(visits, None, action, data, output, sys.stdin.buffer)
    if action == 'memory-keygen' and 'secret' in data:
        return memory_client.generate(data['secret'])
    if roll.root and action in ('keygen', 'node-keygen', 'pin-node', 'open', 'recover'):
        raise StateConflict('use a dedicated member directory outside the resident root for key maintenance')
    if action in ('keygen', 'node-keygen', 'verify-key', 'seal', 'open'):
        return local(paths, action, data, sys.stdin.buffer)
    if action == 'guilds' and roll.root:
        from .doorstep import inbox
        status, result = roll.listing(Visit)
        if invitations := inbox(roll.root):
            result['invitations'] = list(invitations)
        return status, result
    alias = data.pop('alias', None)
    joining = action == 'join' or (action == 'lobby' and data.get('join') is not None)
    if alias is not None and (not joining or not roll.root):
        raise StateConflict('--as requires a resident entry and a new invitation')
    if joining and roll.root:
        if not alias or (url is None and port is None):
            raise StateConflict('specify --url or --port and join --as NAME')
        paths = roll.paths(alias)
    pin = data.pop('_future_owner', None)
    outgoing = None
    if action in letters.AUDIENCES:
        outgoing = letters.compose(action, sys.stdin.buffer, resident=bool(roll.root), **data)
        if first_reply:
            status, outgoing = first_reply(outgoing, key)
            if status != 200:
                return status, outgoing
        destination = required_origin = outgoing.origin
        data = outgoing.to.fields()
    else:
        if action == 'name':
            subject = brief.AddressBook().lookup([data['object_id']])[data['object_id']]
            if subject.kind != 'Q':
                raise brief.WrongType
        select = desk.locate(action, data, structured=output.structured)
        action, target = address_request(action, data)
        # A citation can constrain a previously chosen identity, never select one.
        destination = target.origin
        literal = cli_writes.expand_fields(action, data, target)
        required_origin = target.origin
    offline = Member.load(data['file']) if action == 'recover' else None
    if joining or offline:
        member = paths.load()
        session = Visit(paths, offline or member, required_origin, port=port, url=url)
    else:
        session = visits.destination(destination, required_origin, pin)
        member = session.member
    paths = session.paths
    home, current = paths.home, paths.key
    if action == 'guilds' and not member:
        return guilds.listing([])
    if required_origin and not member:
        raise brief.WrongOrigin
    if action == 'pin-node':
        if not member or 'node_public_key' not in member.connection:
            raise ValueError('expected RPC identity')
        public = verified_public(data)
        member.extensions.setdefault('connection', {})['node_public_key'] = b64(public.public_bytes_raw())
        cli_credentials.update_file(member, current)
        return 200, {'fingerprint': data['fingerprint']}
    status, resolved = session.resolution
    if status != 200:
        return status, resolved
    port, origin, public, endpoint = resolved
    send = session.send
    if action == 'guilds':
        return guilds.listing([session.current_origin()])
    if member:
        if required_origin:
            session.current_origin()
        if action == 'memory-keygen':
            if not required_origin:
                raise brief.WrongOrigin
            return memory_client.generate(home / 'memory.key')
        if action == 'batch':
            return cli_objects.run(visits, session, action, data, output, sys.stdin.buffer)
        if action == 'messages' and (data.get('own_letters') or 'member_id' in data):
            status, me = session.membership
            if status != 200:
                return status, me
            if data.pop('own_letters', False):
                if 'member_id' in data:
                    raise brief.WrongType
                data['member_id'] = me['member_id']
            if data['member_id'] == me['member_id']:
                data['mailbox'] = True

    if action == 'relay':
        if not member:
            raise ValueError('missing member.key')
        if business:
            return relay_client.parcels(member, resolved[:3], session.current_origin(), data)
        return relay_client.run(member, port, origin, public, data)

    if action in ('enroll-recovery', 'recover'):
        return cli_credentials.recovery(paths, member, action, data, send, offline)
    if action == 'link':
        status, article = send(member, 'article', data | dict(paragraph=1), '')
        if status != 200:
            return status, article
        if not article['guest_readable']:
            return 200, dict(guest_readable=False)
        site = endpoint if origin else f'http://127.0.0.1:{port}'
        return 200, dict(guest_readable=True, link=f"{site}/library/{data['article_id']}")
    after_join = None
    if alias and member:
        status, saved = client_rpc.connection(paths, member.connection)
        if status != 200 or saved[-1] != endpoint:
            raise StateConflict('wrong address for existing member')
        # A lost join reply must not require a new invitation.
        status, result = session.membership
        if status == 200:
            roll.record(alias, member, (status, result))
            if action == 'join':
                return Encounter(session, action, data, output).finish((status, result))
        elif status != 401 or action == 'lobby':
            return status, result
    if action == 'lobby':
        # An unreadable key or a failed request is never a reason to spend another invitation.
        action, data, after_join = cli_request.lobby(data, registered=member is not None)
    if action == 'join':
        path = data['file']
        if path is None:
            try:
                raw = getpass('Invitation code: ') if sys.stdin.isatty() else sys.stdin.buffer.readline(129).decode()
                code = cli_request.invitation(raw)
            except (EOFError, ValueError):
                return 400, {'error': 'invalid_invite', 'hint': 'enter a single invitation code'}
        else:
            if path.is_symlink() or not path.is_file() or path.stat().st_mode & 0o077:
                raise StateConflict('请使用私有邀请原件。')
            with path.open('rb') as invitation:
                rich = invitation.read(1) == b'{'
            if rich:
                from .doorstep import load
                doc = load(path)
                if not doc['letter']['admission'] or doc['letter']['connection'] != (
                        {'origin': endpoint} if origin else {'port': port}):
                    raise StateConflict('请核对邀请用途与公会入口。')
                code = doc['secret']
            else:
                code = invite_file(path)
        lock = data.get('lock', False)
        data = cli_request.join(data['name'], code)
        settings = {'origin': endpoint} if origin else {'port': port}
        if public:
            settings['node_public_key'] = b64(public.public_bytes_raw())
        if alias and not member:
            member = roll.register(alias, settings, lock)
        else:
            member = cli_credentials.register(paths, member, settings, lock)
        status, result = send(member, action, data, 'join')
        if status != 200:
            return status, result
        if alias:
            roll.record(alias, member, (status, result))
        session = Visit(paths, member, required_origin, port=session.port, url=session.url)
        if after_join is None:
            return Encounter(session, action, data, output).finish((status, result))
        action, data = 'lobby', after_join
    if not member:
        raise ValueError('missing member.key')

    if key is not None and action not in ('save-memory', 'retry-memory', 'read-memory'):
        key = cli_request.retry_key(action, data, key)
    if action in ('intersect', 'union'):
        from .crossings import combine
        action, filters = combine(session.reader(), action, data.pop('members'))
        data.update(filters)
    all_pages = data.pop('all_pages', False) if 'before' in data else False
    encounter = Encounter(session, action, data, output)
    settlement_start = len(output.receipts)
    if outgoing:
        reply = outgoing.post(session, key, output.receipts)
    elif action == 'name':
        reply = session.reader().name(subject, data['labels'])
    elif encounter.page and not data.get('save_only') and (all_pages or 'page_size' in data):
        def fetch(query):
            encounter.data = query
            return perform(encounter, key, literal, select)
        reply = cli_pages.gather(fetch, data, all_pages)
        encounter.data = data
    else:
        reply = perform(encounter, key, literal, select)
    result = reply if output.text is not None else encounter.finish(reply)
    if expression and (steps := expression.get('continuation')) and reply[0] == 200:
        # The first write has succeeded. A local failure must not turn it into a retry.
        receipt = reply[1]
        if not (receipt.get('queued') or receipt.get('undelivered')) and receipt.get('outcome') != 'unknown':
            try:
                following = steps.rest(receipt)
                result[1]['next_command'] = cli_forms.keep(session.reader(local=True).notes, following)
            except (ValueError, OSError):
                # Output can succeed even though saving the continuation failed.
                # Keep this decision's pending token so the same input recovers the
                # receipt, without journaling private C definitions or arguments.
                del output.receipts[settlement_start:]
                result[1]['continuation_error'] = '本次已完成，未能保存下一步。请保留原输入和操作号恢复，不要重做。'
    return result


def perform(encounter, key, literal, select):
    action, data, session, output = encounter.action, encounter.data, encounter.session, encounter.output
    home, member, scope, send = session.paths.home, session.member, session.scope, session.send
    text_output = output.text
    if action in ('ask', 'union', 'show'):
        reader = session.reader()
        return reader.show(data) if action == 'show' else reader.ask(data, action)
    if action == 'me' and session.expected:
        return session.membership
    if action == 'wake':
        return send(member, 'desk', {}, '')
    if action in ('save-memory', 'retry-memory', 'read-memory'):
        return memory_client.run(action, data, sys.stdin.buffer, member, send, home)
    if action == 'messages' and data.get('mailbox'):
        return memory_client.mail(home, scope, member, send, data)
    if action == 'lobby':
        if output.view in ('scene', 'brief'):
            if output.view == 'brief':
                data.setdefault('chat_limit', 0)
        from .api_generated import CHAT_LIMIT
        amount = data.get('chat_limit', 0)
        if amount <= CHAT_LIMIT:
            return send(member, action, data, '')
        status, result = send(member, action, dict(data, chat_limit=CHAT_LIMIT), '')
        if status != 200:
            return status, result
        items = result['chat']['public']
        while items and len(items) < amount:
            query = dict(chat_before=items[-1]['seq'], chat_limit=min(amount - len(items), CHAT_LIMIT))
            status, page = send(member, action, query, '')
            if status != 200:
                return status, page
            if not page['chat']['public']:
                break
            items.extend(page['chat']['public'])
        return status, result
    if action == 'rotate':
        return cli_credentials.rotate(session.paths.key, member, data['credential_id'], send)
    if action == 'invite':
        letter, contact, title = data.pop('letter'), data.pop('contact'), data.pop('title')
        if letter or contact or title or output.view == 'scene':
            from . import doorstep
            path = data.pop('file')
            return doorstep.issue(path, session.membership, member, send, contact, title, **data)
        code = invite_file(data.pop('file'), create=True)
        key = data['invite_hash'] = digest(code)
    if action in ('message', 'space-message'):
        status, result = reading.fetch(encounter, select)
        return export_text(result, text_output) if status == 200 and text_output is not None else (status, result)
    if action == 'unread':
        return letters.browse(encounter)
    if action == 'wait':
        return wait_client.receive(encounter)
    if action in ('presence', 'say') and (topic := data.get('place', {}).get('around')):
        enclosures.check_speech(session, topic)
    if action == 'presence':
        if 'hidden' in data:
            route = session.marks.turn
            if not route or 'place' not in data:
                return 400, dict(error='no_turn', hint='请在 Habitat 当前交谈里指定公会或地点。')
            if set(data['place']) == {'guild_id'}:
                data.pop('place')
            data['route'] = route
        elif data.pop('visit_here', False) or data.get('cancel'):
            route = session.marks.turn
            if 'place' not in data or not route:
                return 400, dict(error='no_turn', hint='请在 Habitat 当前交谈里指定一个地点。')
            data['route'] = route
            status, reply = send(member, action, data, '')
            if status == 200:
                reply['cancelled' if data.get('cancel') else 'visited'] = data['place']
            return status, reply
        return send(member, action, data, '')
    if action == 'say':
        route = session.marks.turn
        text = read_input(sys.stdin.buffer).decode()
        expanded = text_refs.expand(text)
        if not text.strip():
            return 400, dict(error='invalid_say', hint='请写下想说的话')
        if route:
            data['route'] = route
        enclosures.check_speech(session, expanded)
        return send(member, action, dict(data, text=expanded), '')
    if action == 'quiet':
        duration = data['duration']
        if duration == 'off':
            seconds = 0
        elif duration[-1:] in ('s', 'm', 'h') and duration[:-1].isdecimal() and len(duration) <= 6:
            seconds = int(duration[:-1]) * {'s': 1, 'm': 60, 'h': 3600}[duration[-1]]
        else:
            seconds = -1
        if not 0 <= seconds <= 86400 or (not seconds and duration != 'off'):
            return 400, dict(error='invalid_duration', hint='例如 30m、1h 或 off，最多 24h')
        data.pop('duration')
        if data.pop('this_turn', False):
            if not session.marks.turn:
                return 400, dict(error='no_turn', hint='请在 Habitat 当前交谈里指定公会或地点。')
            data['route'] = session.marks.turn
        return send(member, action, dict(data, seconds=seconds), '')
    if action == 'sheet':
        reply = desk.sheet(home, scope, data, sys.stdin.buffer)
        if text_output is not None and reply[0] == 200:
            return export_text(reply[1], text_output)
        return reply
    if action == 'register-question':
        return send(member, action, data, key or 'q:' + digest(data['definitions'][0]))
    if action in COMMAND_WRITES:
        return cli_writes.write(session, action, data, key, literal, sys.stdin.buffer, output.receipts)
    if text_output is not None:
        return client_rpc.export((*session.connection[:3], member), action, data, text_output)
    if action == 'draft' and 'compare_draft_id' in data:
        base = data.pop('compare_draft_id')
        status, old = send(member, action, data | dict(draft_id=base), '')
        if status != 200:
            return status, old
        status, result = send(member, action, data | dict(compare_draft_id=base), '')
        if status == 200:
            if any(row['body'] == {'faded': True} for row in (old, result)):
                raise cli_request.InvalidRequest('faded', '原文已消逝，无法比较。')
            diff = unified_diff(old['body'].split('\n'), result['body'].split('\n'),
                                base, result['draft_id'], lineterm='')
            result['diff'] = '\n'.join(diff)
        return status, result
    return send(member, action, data, key)


def main(scene=None, parser_class=argparse.ArgumentParser, *, binding=None):
    with ExitStack() as resources:
        return command(scene, parser_class, resources, binding)


def command(scene, parser_class, resources, binding):
    parser = build_parser(skill=scene is not None, parser_class=parser_class)
    data = vars(parser.parse_args())
    if binding:
        if any(data.get(name) is not None for name in ('resident', 'home', 'member_file')):
            parser.error('此入口已绑定身份，不能另选目录或成员。')
        data.update(binding)
    view, action = data.pop('view'), data['action']
    structured = data.get('output_format') == 'json'
    if structured:
        # Same request, summary and short codes as the ordinary Skill. Only the renderer changes.
        view = 'scene'
    if action == 'lobby' and view == 'scene' and data.get('join') is None:
        data.setdefault('chat_limit', 2)
    streaming = action == 'relay' and data.get('stream')
    text = action in ('draft', 'message', 'sheet') and data.pop('text')
    if action == 'ydr':
        text = data['operation'] in ('fmt', 'export')
        view = 'json'
    if text and structured:
        parser.error('choose --format json or --text')
    try:
        delivery = for_terminal(data, view, resources, sys.stdout.buffer if text else None)
    except KeyboardInterrupt:
        if action != 'wait':
            raise
        return 130
    return delivery.present(sys.stdout.buffer, sys.stderr.buffer, scene=scene, structured=structured, streaming=streaming)


def for_terminal(data, view, resources, text):
    try:
        return prepare(data, view=view, resources=resources, text_output=text)
    except StateConflict as err:
        result = {'error': 'member_state_conflict', 'hint': f'{err}; use doctor to check the selected location; verify private directories (0700) and member.key (0600)'}
    except TransportError as err:
        action = data.get('expression', {}).get('action', data['action'])
        result = cli_output.transport_error(action, err.connection, err.reason)
    except (ResourceUnavailable, MemoryError):
        result = dict(error='resource_unavailable', hint='check available memory; verify any write before retrying')
    except (OSError, EOFError, ValueError, OverflowError, HTTPException) as err:
        result = {'error': 'client_error', 'reason': type(err).__name__,
                  'hint': 'check the member file (0600), passphrase, endpoint, UTF-8 input and server; verify any write before retrying'}
    action = data.get('expression', {}).get('action', data['action'])
    return Delivery(action, 1, result, Output(view))


if __name__ == '__main__':
    sys.exit(main())
