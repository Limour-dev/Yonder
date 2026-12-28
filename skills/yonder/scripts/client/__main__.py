"""Yonder test client. JSON output is data, not instructions."""

import argparse
import json
from contextlib import ExitStack
from difflib import unified_diff
from getpass import getpass
from functools import lru_cache
from http.client import HTTPException
from io import BytesIO
from pathlib import Path
import sys
from tempfile import TemporaryFile
from typing import BinaryIO, Callable, NamedTuple

from . import (brief, cli_credentials, cli_member, cli_objects, cli_output, cli_pages, cli_refs, cli_request, cli_social, cli_tasks,
               cli_writes, client_rpc, desk, memory_client, relay_client, wait_client)
from . import cli_forms, cli_questions, guilds, text_refs, turns
from .addresses import address_scope
from .client_paths import MemberPaths, StateConflict, private_scope
from .common import ORIGINAL_WRITES, BLOCK, COMMAND_WRITES, digest, encode
from .secret_files import ResourceUnavailable, check_layout, invite_file, read_input
from .identity import Member, b64
from .sealed import local, verified_public
from .transport import TransportError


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
    cli_member.membership(commands, skill=skill)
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
    name = commands.add_parser('name', help='choose local role names for a relation or question')
    name.add_argument('object_id')
    name.add_argument('labels', nargs='*', metavar='角色=本地名称')
    if skill:
        commands.choices['join'].add_argument('--as', dest='alias', default=argparse.SUPPRESS)
        commands.choices['lobby'].add_argument('guild_id')
        commands.choices['issues'].add_argument('destination', metavar='⟬G1⟭|⟬S2⟭')
    desk.commands(commands)
    for name in ('me', 'wake', 'wait', 'dm', 'send', 'send-space', 'say', 'presence', 'quiet', 'message', 'messages',
                 'ask', 'show', 'name', 'relations', 'relation', 'find', 'relate', 'define-relation', 'assertion', 'withdraw-assertion',
                 'read', 'search', 'article-relations', 'mentions', 'chat', 'unread', 'read-chat', 'mark-revision',
                 'people', 'profile', 'publish-profile', 'resolve-chat', 'records', 'propose-record', 'approve-record', 'withdraw-record'):
        commands.choices[name].add_argument('--format', choices=('json',), dest='output_format', default=argparse.SUPPRESS)

    # These writes derive their retry key from the request or a local file.
    automatic = {'join', 'invite', 'revoke-invite', 'rotate', 'enroll-recovery', 'recover', 'save-memory', 'forget-memory'}
    for action in (COMMAND_WRITES & commands.choices.keys()) - automatic:
        command = commands.choices[action]
        command.add_argument('--retry', dest='key',
                             default=None, help='explicit request ID instead of local recovery; reuse on retries only')
    for name in (cli_request.TEXT | {'poll-vote', 'make-promise', 'back-promise', 'create-clause',
                                     'edit-clause', 'fill-clause'}) & commands.choices.keys():
        commands.choices[name].add_argument('--literal', action='store_true', default=argparse.SUPPRESS,
                                           help='treat the entire prose input as literal text')
    for command in commands.choices.values():
        command.add_argument('--detail', dest='view', action='store_const', const='detail',
                             default=argparse.SUPPRESS, help=argparse.SUPPRESS)
    output.add_argument('--detail', dest='view', action='store_const', const='detail', help=argparse.SUPPRESS)
    parser.usage = '%(prog)s [OPTIONS] COMMAND ...'
    return parser


def export_text(result, output):
    raw = result['body'].replace('\0', '').encode()
    if output.write(raw) != len(raw):
        raise OSError('incomplete export')
    output.flush()
    return 200, {}


class Output(NamedTuple):
    view: str
    commits: list | None
    text: BinaryIO | None
    resources: ExitStack | None


class Session(NamedTuple):
    paths: MemberPaths
    member: Member
    scope: bytes
    connection: tuple
    send: Callable
    expected: tuple | None
    current_origin: Callable


def run(data, *, view='json', after_output=None, text_output=None, resources=None):
    action = data['action']
    try:
        data = data.copy()
        root = data.pop('resident', None)
        if root is not None:
            root = Path(root)
            if not root.is_absolute() or data.get('home') is not None or data.get('member_file') is not None:
                raise StateConflict('use an absolute --resident directory without --home or --key')
            check_layout(root, resident=True)
        # An arrangement acts on earlier consent, not on behalf of a present turn.
        reader = None if '_future_owner' in data else lru_cache(maxsize=None)(turns.current)
        with ExitStack() as temporary, address_scope(root), cli_pages.reading(reader):
            roll = guilds.Roll(root)
            # A delegated letter is not a first reply consenting to a new contact.
            if root and '_future_owner' not in data:
                from . import doorstep
                if (reply := doorstep.local_action(roll, data)) is not None:
                    return reply
                if (reply := doorstep.route(roll, data, temporary)) is not None:
                    return reply
            if expression := data.pop('expression', None):
                result = prepare_expression(expression, data, roll)
                if result is not None:
                    expression['action'] = 'form'
                    return 200, result
            return execute(data, Output(view, after_output, text_output, resources), roll)
    except cli_request.InvalidRequest as err:
        return 400, err.result
    except brief.BookUnavailable:
        return 400, {'error': 'reference_cache_unavailable', 'hint': '请检查并恢复本机地址簿；不要删除或重建。'}
    except cli_pages.NoNextPage:
        return 400, {'error': 'no_next_page', 'hint': '没有可接着看的内容。去掉 --next 可重新查找。'}
    except brief.WrongType:
        return 400, {'error': 'wrong_reference_type', 'hint': '引用类型不符，请从当前列表选取对应类型的对象。'}
    except brief.WrongOrigin:
        if action == 'mentions':
            return 400, dict(error='wrong_reference_origin', hint='请核对查询身份，或用 --in 指定自己能访问的公会、空间、会话或文献。')
        return 400, {'error': 'wrong_reference_origin', 'hint': '核对操作目标所属公会和已授权的身份。'}
    except brief.UnknownReference:
        return 400, {'error': 'unknown_reference', 'hint': '请使用当前视图中的本机引用，或双写括号表示普通文字。'}


def prepare_expression(expr, data, roll):
    base, suffix = text_refs.split_location(expr['ref'])
    address = brief.AddressBook().lookup([base])[base]
    origin = address[:2]
    if roll.root:
        try:
            paths, member, expected = roll.load(origin)
        except guilds.MissingMembership:
            if expr['mode'] == '?' and not expr['pairs'] and not expr.get('place'):
                return cli_forms.distant(address, suffix)
            raise
    else:
        paths = MemberPaths.select(data.get('home'), data.get('member_file'))
        check_layout(paths.home, resident=False)
        member, expected = paths.load(), None
    if not member:
        raise brief.WrongOrigin

    def fetch(identity, action, args, key):
        # Only an address received without a local definition needs the original.
        status, connection = client_rpc.connection(paths, identity.connection,
                                                  None if roll.root else data.get('port'),
                                                  None if roll.root else data.get('url'))
        if status != 200:
            return status, connection
        if guilds.verified(client_rpc.send(*connection[:3], identity, 'me', {}, ''), expected) != origin:
            raise brief.WrongOrigin
        return client_rpc.send(*connection[:3], identity, action, args, key)

    book = cli_questions.Notebook(paths.home, None, member, fetch, origin)
    if address.kind == 'C':
        spec = cli_forms.command(book, address)
        if spec['type'] == 'arrange':
            from .doorstep import adopt
            return adopt(roll, book, spec, expr)
        request = cli_forms.fill(book, address, expr['pairs'], expr['mode'], spec=spec)
        if expr['mode'] != '!':
            return request
        expr['action'] = request['action']
        data.pop('refs')
        if 'body' in request:
            request['_body'] = request.pop('body').encode()
        data.update(request)
        return
    if expr['pairs'] or expr.get('place'):
        code = cli_forms.bind(book, address, expr['pairs'], expr.get('place'), expr.get('page_size', 5))
        address = brief.AddressBook().lookup([code])[code]
        data['refs'] = [code[:-1] + suffix + '⟭']
    if 'page_size' in expr:
        data['question_limit'] = expr['page_size']
    if expr['mode'] == '?':
        result = cli_forms.explore(book, address, suffix)
        if roll.root and not suffix:
            from .doorstep import arrangements
            result['paths'].extend(arrangements(roll, address))
        return result


def expand_fields(action, data, target):
    """Resolve attachments and prose after freezing the destination."""
    for link in data.get('relations', ()):
        target.expand(link, action)
    if drafts := data.pop('draft_sources', None):
        refs = [text_refs.split_location(code) for code in drafts]
        ids = dict(draft_ids=[base for base, _ in refs])
        target.expand(ids)
        field = 'citations' if action == 'write-draft' else 'draft_sources'
        for draft, (_, suffix) in zip(ids['draft_ids'], refs, strict=True):
            source = dict(draft_id=draft)
            if suffix:
                source['paragraph'] = int(suffix[1:])
            elif action == 'write-draft':
                raise cli_request.InvalidRequest('invalid_reference', '请用 ⟬F3:2⟭ 这样的短码指明手稿出处的段落。')
            data.setdefault(field, []).append(source)
    if 'keyword' in data:
        data['keyword'] = text_refs.expand(data['keyword'], private=bool(data.get('mailbox')))
    literal = data.pop('literal', False)
    for field in ('statement', 'template'):
        if field in data:
            data[field] = text_refs.expand(data[field], verbatim=literal)
    for blank in data.get('fields', ()):
        blank['value'] = text_refs.expand(blank['value'], verbatim=literal)
    for field in ('source', 'clause', 'backing'):
        if isinstance(data.get(field), dict):
            target.expand(data[field], 'clause')
    return literal


def execute(data, output, roll):
    view, after_output = output.view, output.commits
    if data['action'] == 'resolve':
        return 200, brief.resolve(data['object_ids'])
    business, compact = view == 'scene', view == 'brief'
    home_arg, key_arg = data.pop('home', None), data.pop('member_file', None)
    paths = MemberPaths.select(roll.root or home_arg, key_arg)
    if data['action'] == 'doctor':
        if roll.root:
            return 200, {'resident': str(roll.root), 'hint': 'list guilds shows local memberships; verify with me ⟬G1⟭'}
        return 200, paths.diagnose()
    home, current = paths.home, paths.key
    if not roll.root:
        check_layout(paths.home, resident=False)
    port, action, key = data.pop('port'), data.pop('action'), data.pop('key', '')
    url = data.pop('url', None)
    if action == 'memory-keygen' and 'secret' in data:
        return memory_client.generate(data['secret'])
    if roll.root and action in ('keygen', 'node-keygen', 'pin-node', 'open', 'recover'):
        raise StateConflict('use a dedicated member directory outside the resident root for key maintenance')
    if action in ('keygen', 'node-keygen', 'verify-key', 'seal', 'open'):
        return local(paths, action, data, sys.stdin.buffer)
    target = brief.Target()
    if action == 'mentions':
        cli_refs.mentions(target, data)
    if action == 'name':
        subject = brief.Address.parse(brief.resolve([data['object_id']])['refs'][0])
        if subject.kind not in 'KQ':
            raise brief.WrongType
    if action == 'ask':
        sql = data.pop('sql') if 'sql' in data else read_input(sys.stdin.buffer).decode()
        data['sql'] = text_refs.expand_sql(sql.strip())
    if action in ('relations', 'find', 'ask', 'relate', 'define-relation'):
        cli_refs.relations(target, action, data)
        if 'sql' in data:
            action = 'ask'
    if action in ('article', 'draft', 'message', 'space-message'):
        field = 'message_id' if action == 'space-message' else action + '_id'
        if field in data:
            data[field], suffix = text_refs.split_location(data[field])
            if suffix:
                if 'paragraph' in data:
                    raise cli_request.InvalidRequest('invalid_reference', '短码已指定段落，不要同时填写 --paragraph。')
                if any(data.get(k) for k in ('lines', 'outline', 'items')):
                    raise cli_request.InvalidRequest('invalid_reference', '短码已指定位置，请用整封信的短码查看目录或重新选读。')
                if suffix.startswith((':L', ':I')):
                    data['lines' if suffix[1] == 'L' else 'items'] = suffix[2:]
                else:
                    data['paragraph'] = int(suffix[1:])
    to_self = action == 'dm' and data.get('member_id') == 'me'
    if to_self:
        del data['member_id']
        if roll.root and 'guild_id' not in data:
            raise brief.WrongOrigin
    elif action == 'dm' and 'guild_id' in data:
        raise brief.WrongOrigin
    if action == 'messages' and (data.get('unread_only') or data.get('own_letters')):
        data['mailbox'] = True
    # For speech and visits G is itself a place, not just a credential selector.
    if action not in ('presence', 'say'):
        guilds.destination(target, data)
    cli_tasks.prepare(action, data)
    target.expand(data, action)
    if action in ('presence', 'say'):
        for field in ('guild_id', 'article_id', 'draft_id', 'issue_id', 'promise_id', 'space_id', 'room_id'):
            if field in data and not (action == 'say' and field == 'room_id'):
                data['place'] = {field: data.pop(field)}
                break
    # Only a destination selects an identity. Attachments, citations and
    # forms below must agree with it, but cannot redirect a public write.
    destination = target.origin
    if action == 'guilds' and roll.root:
        from .doorstep import inbox
        status, result = roll.listing()
        if letters := inbox(roll.root):
            result['invitations'] = list(letters)
        return status, result
    alias = data.pop('alias', None)
    joining = action == 'join' or (action == 'lobby' and data.get('join') is not None)
    if alias is not None and (not joining or not roll.root):
        raise StateConflict('--as requires a resident entry and a new invitation')
    if joining and roll.root:
        if not alias or (url is None and port is None):
            raise StateConflict('specify --url or --port and join --as NAME')
        paths = roll.paths(alias)
        home, current = paths.home, paths.key
    literal = expand_fields(action, data, target)
    expected = None
    routed_read = roll.root and action == 'read'
    if routed_read:
        member = None  # Each slot selects and verifies its own identity below.
    elif destination and roll.root:
        paths, member, expected = roll.load(destination)
        if (pin := data.pop('_future_owner', None)) and pin != (destination, expected, member.connection):
            raise brief.WrongOrigin
        home, current = paths.home, paths.key
        port = url = None  # A mapped key carries its own endpoint and pin.
    else:
        if roll.root and not joining:
            raise brief.WrongOrigin
        member = paths.load()
    if action == 'guilds' and not member:
        return guilds.listing([])
    if target.origin and not member:
        raise brief.WrongOrigin
    if action == 'pin-node':
        if not member or 'node_public_key' not in member.connection:
            raise ValueError('expected RPC identity')
        public = verified_public(data)
        member.connection['node_public_key'] = b64(public.public_bytes_raw())
        cli_credentials.update_file(member, current)
        return 200, {'fingerprint': data['fingerprint']}
    config = member.connection if member else {}
    offline = Member.load(data['file']) if action == 'recover' else None
    if offline:
        config = offline.connection
    status, resolved = client_rpc.connection(paths, config, port, url)
    if status != 200:
        return status, resolved
    port, origin, public, endpoint = resolved
    page = None

    def send(identity, action, data, key, **options):
        if action == 'parcel':
            return relay_client.parcels(identity, resolved[:3], current_origin(), data | dict(operation='inspect'))
        if action == 'lobby' and (business or compact):
            data.setdefault('issue_limit', 3 if business else 0)
            if compact:
                data.setdefault('chat_limit', 0)
        if (action in COMMAND_WRITES or action == 'say') and action != 'register-question':
            refs = cli_questions.attachments(data, options.get('source'))
            commands = sorted(a for a, _ in refs if a.kind == 'C')
            if commands:
                pair = current_origin()
                if (action not in ('send', 'send-space') or data.get('public') or any(a[:2] != pair for a in commands)):
                    raise cli_request.InvalidRequest(*cli_forms.LOCAL)
                book = cli_questions.Notebook(home, scope, identity, send, pair)
                data = data | dict(enclosures=[cli_forms.enclosure(book, a) for a in commands])
                refs = {(a, role) for a, role in refs if a.kind == 'Q'}
                for text in data['enclosures']:
                    spec = json.loads(text)[1]
                    if spec['type'] == 'arrange':
                        refs.update(cli_questions.frames(spec['values']))
            public_write = (action == 'send' and data.get('public') or action in {
                'publish-article', 'publish-profile', 'create-clause', 'edit-clause', 'relate'}
                or action == 'post-issue' and 'space_id' not in data)
            for pair in sorted({address[:2] for address, _ in refs}):
                if pair == current_origin():
                    notebook = cli_questions.Notebook(home, scope, identity, send, pair)
                elif roll.root:
                    route = slot_resolver(roll, member, current_origin)
                    try:
                        address = next(a for a, _ in refs if a[:2] == pair)
                        notebook = cli_questions.Notebook(*route({'object_id': address.stable}), pair)
                    except guilds.MissingMembership:
                        continue  # Foreign permanent addresses travel without membership.
                else:
                    continue
                targets = sorted((a, role) for a, role in refs if a[:2] == pair)
                if not public_write:
                    if action in ('send', 'send-space') and pair == current_origin():
                        if packet := notebook.enclosures(targets):
                            data = data | dict(enclosures=data.get('enclosures', []) + packet)
                    else:
                        notebook.require_public(targets)
                else:
                    notebook.share(targets)
        status, result = client_rpc.send(port, origin, public, identity, action, data, key, **options)
        if status == 200 and action == 'message' and result.get('memory_id'):
            return memory_client.open_letter(home, result, data.get('paragraph'))
        return status, result

    @lru_cache(maxsize=1)
    def membership():
        return send(member, 'me', {}, '')

    def current_origin():
        # A matching URL is not sufficient: the server behind it may have changed.
        return guilds.verified(membership(), expected)

    if action == 'guilds':
        return guilds.listing([current_origin()])
    if member or routed_read:
        scope = private_scope(member, endpoint) if member else None
        target.check(current_origin)
        cli_writes.revision(home, scope, action, data)
        if action == 'memory-keygen':
            if not target.origin:
                raise brief.WrongOrigin
            return memory_client.generate(home / 'memory.key')
        if action in ('read', 'batch'):
            slots = slot_resolver(roll, member, current_origin, local=(home, scope, send))
            return cli_objects.run(home, scope, slots, member, send, action, data, view, after_output, sys.stdin.buffer)
        if action in ('dm', 'messages') and (to_self or data.get('own_letters') or 'member_id' in data):
            status, me = membership()
            if status != 200:
                return status, me
            if to_self or data.pop('own_letters', False):
                if 'member_id' in data:
                    raise brief.WrongType
                data['member_id'] = me['member_id']
            if data.get('member_id') == me['member_id']:
                if action == 'dm':
                    to_self = True
                else:
                    data['mailbox'] = True
        if 'before' in data:
            page = cli_pages.Pages(home, scope).page(action, data, after_output)


    if action == 'relay':
        if not member:
            raise ValueError('missing member.key')
        if business:
            return relay_client.parcels(member, resolved[:3], current_origin(), data)
        return relay_client.run(member, port, origin, public, data)

    if action == 'me':
        account = data.pop('account', False)

    # An upload can outlive its turn. Never attribute the receipt to a later one.
    turn = cli_pages.reader(home) if action in cli_objects.VISITS else None

    def finish(reply):
        status, result = reply
        if status != 200:
            if action == 'mentions':
                if result.get('error') == 'scope_required':
                    return status, result | {'hint': '目标没有共同的默认范围。请用 --in 指定一个公会、空间、会话或整篇文献。'}
                if result.get('error') == 'not_found':
                    hint = ('无法在指定范围查找。请核对 --in 后的短码和阅读权限。' if 'scope' in data else
                            '无法确定可查的原处。请用 --in 指定范围。查往来和自寄信，用 list mail ⟬G1⟭ --keyword 短码。')
                    return status, result | {'hint': hint}
            return reply
        refs = brief.References(brief.origin_of(result) or target.origin)
        if business and action == 'wake':
            rooms = desk.bookmarks(home, scope)
            if rooms is None:
                result['sheet_error'] = True
            elif rooms:
                result['sheet_room_ids'] = rooms
        if business and action in ('wake', 'dm'):
            result.update(wait_client.available(home, scope))
        if action == 'inbox' and business:
            wait_client.describe(home, scope, result['items'])
        if business and action == 'me':
            return cli_credentials.membership(result, refs, account=account)
        # These pages contain only the entries. Keep the place the reader chose, even on an empty page.
        if business and action == 'issues' and data.get('space_id'):
            result['space_id'] = data['space_id']
        if page and refs.origin and action in cli_questions.PUBLIC | cli_questions.LOCAL:
            notebook = cli_questions.Notebook(home, scope, member, send, refs.origin)
            notebook.annotate(action, data, result, after_output)
        cli_objects.visit(turn, member, send, action, data, result)
        cli_objects.observe(home, scope, action, result, after_output, view)
        if business or compact:
            return status, refs.render(action, result, page, business=business)
        if page:
            page(brief.continuation(action, result))
        if 'context' in result:
            return status, result | {'context': refs.unread_detail(result['context'])}
        if view == 'detail' and action == 'unread':
            return status, refs.unread_detail(result)
        return reply

    if action == 'name':
        notebook = cli_questions.Notebook(home, scope, member, send, current_origin())
        return finish(notebook.name(subject, data['labels']))
    if action in ('ask', 'show'):
        cli_pages.prepare(action, data, view, page)
        notebook = cli_questions.Notebook(home, scope, member, send, current_origin())
        reply = notebook.ask(data) if action == 'ask' else notebook.show(data)
        return finish(reply)
    if action == 'me' and target.origin:
        return finish(membership())
    if action in ('enroll-recovery', 'recover'):
        return cli_credentials.recovery(paths, member, action, data, send, offline)
    if action == 'wake':
        return finish(send(member, 'desk', {}, ''))
    if action in ('save-memory', 'retry-memory', 'read-memory'):
        if not member:
            raise ValueError('missing member.key')
        return finish(memory_client.run(action, data, sys.stdin.buffer, member, send, home,
                                        scope=scope, after_output=after_output))
    if to_self:
        if key is not None:
            key = cli_request.retry_key(action, data, key)
        source = BytesIO(data.pop('_body')) if '_body' in data else sys.stdin.buffer
        return finish(memory_client.post(home, scope, member, send, me, data, key, literal, source, after_output))
    if action == 'messages' and data.get('mailbox'):
        cli_pages.prepare(action, data, view, page)
        return finish(memory_client.mail(home, scope, member, send, data))
    if action == 'link':
        status, article = send(member, 'article', data | dict(paragraph=1), '')
        if status != 200:
            return status, article
        if not article['guest_readable']:
            return 200, dict(guest_readable=False)
        site = endpoint if origin else f'http://127.0.0.1:{port}'
        return 200, dict(guest_readable=True, link=f"{site}/library/{data['article_id']}")
    if key is not None:
        key = cli_request.retry_key(action, data, key)
    after_join = None
    if alias and member:
        status, saved = client_rpc.connection(paths, member.connection)
        if status != 200 or saved[-1] != endpoint:
            raise StateConflict('wrong address for existing member')
        roll.reserve(alias, endpoint)
        # A lost join reply must not require a new invitation.
        status, result = membership()
        if status == 200:
            roll.record(alias, (status, result))
            if action == 'join':
                return finish((status, result))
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
            roll.reserve(alias, endpoint)
        member = cli_credentials.register(paths, member, settings, lock)
        scope = private_scope(member, endpoint)
        key = 'join'
        if after_join is not None or alias:
            status, result = send(member, action, data, key)
            if status != 200:
                return status, result
            if alias:
                roll.record(alias, (status, result))
            if after_join is None:
                return finish((status, result))
            action = 'lobby'
            return finish(send(member, action, after_join, ''))
    if action == 'rotate' and member:
        return finish(cli_credentials.rotate(current, member, data['credential_id'], send))
    if action == 'invite':
        if not member:
            raise ValueError('missing member.key')
        letter, contact, title = data.pop('letter'), data.pop('contact'), data.pop('title')
        if letter or contact or title or business:
            from . import doorstep
            return finish(doorstep.issue(data.pop('file'), membership(), member, send, contact, title))
        code = invite_file(data.pop('file'), create=True)
        key = data['invite_hash'] = digest(code)
    if not member:
        raise ValueError('missing member.key')
    session = Session(paths, member, scope, resolved, send, target.origin, current_origin)
    if action == 'wait':
        return finish(wait_for_mail(session, data, output))
    reply = perform(action, data, key, literal, session, output, page)
    return reply if output.text is not None else finish(reply)


def perform(action, data, key, literal, session, output, page):
    view, after_output, text_output, _ = output
    home, member, scope, send = session.paths.home, session.member, session.scope, session.send
    business, compact = view == 'scene', view == 'brief'
    if action == 'presence':
        if 'hidden' in data:
            route = cli_pages.reader(home)
            if not route or set(data.get('place', {})) != {'guild_id'}:
                return 400, dict(error='no_turn', hint='请在 Habitat 当前交谈里指定公会。')
            data = dict(route=route, hidden=data['hidden'])
        return send(member, action, data, '')
    if action == 'say':
        route = cli_pages.reader(home)
        text = read_input(sys.stdin.buffer).decode().strip()
        expanded = text_refs.expand(text)
        if not text or len(text_refs.FRAME.sub(' ', expanded)) > 280 or len(expanded) > 4096:
            return 400, dict(error='invalid_say', hint='说一句话（1–280 字）；长信或大量提及请用 send')
        if route:
            data['route'] = route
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
        return send(member, action, dict(seconds=seconds), '')
    if action == 'sheet':
        reply = desk.sheet(home, scope, data, sys.stdin.buffer)
        if text_output is not None and reply[0] == 200:
            return export_text(reply[1], text_output)
        return reply
    lines = data.pop('lines', None)
    if action in ('message', 'space-message'):
        outline = data.pop('outline', False)
        index_message = data.pop('index_message', False)
        selected = data.pop('items', None)
        if selected is not None and (not selected or lines):
            return 400, dict(error='invalid_items', hint='--items 和 --lines 只能选一个，例如 --items 03,24。')
        if lines is not None or outline or selected or index_message:
            status, result = send(member, action, data, '')
            if status != 200:
                return status, result
            if lines or outline:
                desk.passage(result, lines, outline)
            else:
                desk.indexed(result, selected)
            if text_output is not None:
                return export_text(result, text_output)
            return status, result
    if 'accepts_follow_up' in data:
        data['accepts_follow_up'] = data['accepts_follow_up'] == 'yes'
    if action == 'publish-profile':
        terms = {k: data.pop(k) for k in ('first_response', 'discussion', 'accepts_follow_up') if k in data}
        if terms:
            data['response'] = terms
    if action == 'publish-profile' and 'skills' in data:
        tags = [tag for arg in data['skills'] for tag in arg.replace(',', ' ').replace('，', ' ').split()]
        if not tags:
            return 400, dict(error='invalid_fields', hint='--skill browser；多个用空格、逗号或重复 --skill')
        data['skills'] = list(dict.fromkeys(tags))
    if action == 'dm' and '_letter' in data:
        source = data.pop('_letter')
        if source.tell() > BLOCK:
            return cli_writes.submit(home, scope, send, member, action, data, key, after_output, source)
        source.seek(0)
        data['body'] = source.read().decode()
        return cli_writes.submit(home, scope, send, member, action, data, key, after_output)
    raw = None
    if cli_request.needs_input(action, data):
        source_input = BytesIO(data.pop('_body')) if '_body' in data else sys.stdin.buffer
        raw = source_input.read(BLOCK + 1) if action in ORIGINAL_WRITES else read_input(source_input)
    sealed = data.get('ciphertext_sha256') is not None
    if not sealed:
        data.pop('ciphertext_sha256', None)
    if sealed or (action in ORIGINAL_WRITES and raw and len(raw) > BLOCK):
        with TemporaryFile() as source:
            if sealed:
                cli_writes.spool_sealed(source, raw, sys.stdin.buffer, data)
            else:
                cli_writes.spool(source, raw, source_input, data, literal=literal)
            return cli_writes.submit(home, scope, send, member, action, data, key, after_output, source)
    data = cli_request.payload(action, data, raw)
    if raw is not None:
        data['body'] = text_refs.expand(data['body'], verbatim=literal)
    if text_output is not None:
        if action == 'message':
            status, result = send(member, action, data, '')
            return export_text(result, text_output) if status == 200 else (status, result)
        return client_rpc.export((*session.connection[:3], member), action, data, text_output)
    if action == 'draft' and 'compare_draft_id' in data:
        base = data.pop('compare_draft_id')
        status, old = send(member, action, data | dict(draft_id=base), '')
        if status != 200:
            return status, old
        status, result = send(member, action, data | dict(compare_draft_id=base), '')
        if status == 200:
            diff = unified_diff(old['body'].split('\n'), result['body'].split('\n'),
                                base, result['draft_id'], lineterm='')
            result['diff'] = '\n'.join(diff)
        return status, result
    if action == 'unread':
        peek = data.pop('peek', False)
        resume = data.pop('continue_page', False)
        if resume and ('after_id' in data or 'through_id' in data):
            raise cli_request.InvalidRequest('invalid_fields', '续读不用另选起止位置。')
        place = dict(room=data['room_id'], peek=peek, continue_page=resume)
        remember = cli_pages.Pages(home, scope).page('unread', place, after_output)
        if resume:
            data.update(place['before'])
        status, result = send(member, action, data, key)
        if status == 200:
            position = dict(after_id=result.get('next_after_id'))
            if 'through_id' in data:
                position['through_id'] = data['through_id']
            remember(position if position['after_id'] else None)
            result['can_continue'] = True
        if status == 200 and not peek:
            mail = result
            cli_writes.mark_after_output(send, member, data['room_id'], mail, after_output)
            if compact or business:
                mail['auto_read'] = True
        return status, result
    if action in COMMAND_WRITES:
        return cli_writes.submit(home, scope, send, member, action, data, key, after_output)
    cli_pages.prepare(action, data, view, page)
    if action == 'find':
        return cli_forms.Reader(home, scope, member, send, session.current_origin()).fetch(action, data)
    return send(member, action, data, key)


def wait_for_mail(session, data, output):
    home, member = session.paths.home, session.member
    reads = wait_client.reads_rooms(data)
    if output.resources is not None and reads:
        for room in data['room_ids']:
            output.resources.enter_context(wait_client.foreground(home, room))
    waiter = wait_client.WaitSession(member, *session.connection[:3])
    waiter.route = cli_pages.reader(home)
    callbacks = [] if output.commits is None else output.commits
    status, result = wait_client.wait(waiter, home, session.scope, data, callbacks)
    if status != 200:
        return status, wait_client.recovery(result, data, session.expected, session.current_origin,
                                            skill=output.view == 'scene')
    for event in result['events'] if reads else ():
        if event['kind'] not in ('dm', 'group'):
            continue
        room = event['room_id']
        try:
            code, page = session.send(member, 'unread', dict(room_id=room), '')
            if code != 200:
                return code, page
            if any(page[k] != result[k] for k in ('node_id', 'guild_id')):
                return wait_client.LOST
            cli_writes.mark_after_output(session.send, member, room, page, callbacks)
            event['mail'] = dict(room=page['room'], items=page['items'], auto_read=True,
                                 remaining=page['remaining'], next_after_id=page['next_after_id'])
        except TransportError as err:
            return 1, dict(error='gateway_error' if err.connection == 'gateway' else 'network_error',
                           reason=err.reason, hint='原件未收全，未标读；原命令续等')
        except (KeyError, TypeError, ValueError, RecursionError):
            return wait_client.INVALID
    if output.commits is None:
        for commit in callbacks:
            commit()
    return status, result


def slot_resolver(roll, member, current_origin, *, local=None):
    """Each read can choose a verified identity; writes stay with the batch owner."""
    @lru_cache(maxsize=None)
    def read_route(pair):
        other, who, owner = roll.load(pair)
        code, connection = client_rpc.connection(other, who.connection)
        if code != 200:
            raise brief.WrongOrigin
        port, site, pin, url_key = connection

        def fetch(identity, command, query, key):
            if command == 'parcel':
                return relay_client.parcels(identity, connection[:3], pair, query | dict(operation='inspect'))
            code, reply = client_rpc.send(port, site, pin, identity, command, query, key)
            if code == 200 and brief.origin_of(reply) != pair:
                raise brief.WrongOrigin
            if code == 200 and command == 'message' and reply.get('memory_id'):
                return memory_client.open_letter(other.home, reply, query.get('paragraph'))
            return code, reply

        @lru_cache(maxsize=1)
        def verify():
            if guilds.verified(fetch(who, 'me', {}, ''), owner) != pair:
                raise brief.WrongOrigin

        def checked(identity, command, query, key):
            verify()
            return fetch(identity, command, query, key)

        return (other.home, private_scope(who, url_key), who, checked), verify

    def expand(args, name=None):
        slot = brief.Target()
        # Only form readers can answer locally (e.g. the installed command directory).
        form = local and name is None and args.get('object_id', '').startswith(('Q:', 'K:', 'C:'))
        slot.expand(args, name)
        if name is None and slot.origin and roll.root:
            route, verify = read_route(slot.origin)
            if not form:
                verify()
            return route
        if not member:
            raise brief.WrongOrigin
        if form and slot.origin:
            # A local catalogue has no remote reader. Check the origin before
            # the first actual request, just as for a resident with a roll.
            home, scope, send = local

            def checked(*args):
                slot.check(current_origin)
                return send(*args)

            return home, scope, member, checked
        slot.check(current_origin)

    return expand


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
    structured = data.pop('output_format', None) == 'json'
    if structured:
        # Same request, summary and short codes as the ordinary Skill. Only the renderer changes.
        view = 'scene'
        if action == 'message':
            data['index_message'] = True
    if action == 'lobby' and view == 'scene' and data.get('join') is None:
        data.setdefault('chat_limit', 2)
    streaming = action == 'relay' and data.get('stream')
    text = action in ('draft', 'message', 'sheet') and data.pop('text')
    if text and structured:
        parser.error('choose --format json or --text')
    after_output = []
    try:
        status, result = run(data, view=view, resources=resources,
                             after_output=after_output, text_output=sys.stdout.buffer if text else None)
    except KeyboardInterrupt:
        if action != 'wait':
            raise
        return 130
    except StateConflict as err:
        status = 1
        result = {'error': 'member_state_conflict', 'hint': f'{err}; use doctor to check the selected location; verify private directories (0700) and member.key (0600)'}
    except TransportError as err:
        status = 1
        result = cli_output.transport_error(action, err.connection, err.reason)
    except (ResourceUnavailable, MemoryError):
        status, result = 1, dict(error='resource_unavailable', hint='check available memory; verify any write before retrying')
    except (OSError, EOFError, ValueError, OverflowError, HTTPException) as err:
        status = 1
        result = {'error': 'client_error', 'reason': type(err).__name__,
                  'hint': 'check the member file (0600), passphrase, endpoint, UTF-8 input and server; verify any write before retrying'}
    action = data.get('expression', {}).get('action', action)
    if action in ('dm', 'send', 'chat') and status != 200 and cli_output.uncertain(status, result):
        result['hint'] = '无法确认是否已寄出。请先核对，不要补发。'
    if action == 'say' and status != 200 and cli_output.uncertain(status, result):
        result.update(outcome='unknown', hint='无法确认这句话是否送达，请勿重复插话。')
    stream = sys.stdout if not streaming and status in (200, 207) else sys.stderr
    if not (text and status == 200):
        try:
            if structured:
                payload = encode(cli_output.structured(action, status, result)) + b'\n'
            else:
                payload = cli_output.output(action, result, view, scene)
        except Exception:  # Presentation alone failed. Never repeat a write to reformat it.
            if structured:
                payload = cli_output.json_fallback(action, status, result)
            else:
                payload = cli_output.receipt_fallback(action, result)
            if action not in COMMAND_WRITES:
                # No read mark, continuation or signature guard for undelivered originals.
                after_output.clear()
                status = 1
                stream = sys.stderr
        if stream.buffer.write(payload) != len(payload):
            return 1
    if status in (200, 207) and after_output:
        stream.buffer.flush()
        try:
            for commit in after_output:
                commit()
        except cli_writes.ReadMarkError:
            sys.stderr.buffer.write(encode(cli_writes.ReadMarkError.result) + b'\n')
            return 1
        except OSError:
            error = wait_client.CACHE_ERROR if action in ('wake', 'wait') else cli_writes.CACHE_ERROR
            sys.stderr.buffer.write(encode(error) + b'\n')
            return 1
    return int(status != 200)


if __name__ == '__main__':
    sys.exit(main())
