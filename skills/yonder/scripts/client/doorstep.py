"""Private letters of introduction. Reading and exploring are entirely local."""
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import NamedTemporaryFile, TemporaryFile

from . import cli_credentials, client_rpc, text_refs, transport
from .addresses import Address, AddressBook, WrongOrigin, origin_of
from .common import digest, encode, hex_id, parse_invite, unique_fields, valid_id
from .guilds import doorstep_name
from .identity import Member
from .secret_files import StateConflict, check_directory, invite_code, read_input


def connection_settings(settings):
    allowed = ({'port'}, {'origin'}, {'origin', 'node_public_key'})
    if set(settings) not in allowed:
        raise ValueError('invalid invitation endpoint')
    return settings

def commitment(doc):
    return dict(invite_hash=digest(doc['secret']), description_hash=digest(encode(doc['letter']).decode()))


def address(doc, kind):
    letter = doc['letter']
    number = dict(X=doc['invite_id'], G=letter['guild_id'], U=letter['issuer'])[kind]
    return Address(*origin_of(letter), kind, int(number, 16))


def load(path):
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o077:
        raise StateConflict('请使用私有邀请原件。')
    with path.open('rb') as f:
        doc = json.loads(read_input(f), object_pairs_hook=unique_fields)
    if set(doc) != {'letter', 'secret', 'invite_id'} or parse_invite(doc['secret']) != doc['secret']:
        raise ValueError('invalid invitation')
    letter = doc['letter']
    if (not origin_of(letter) or not valid_id(letter['issuer']) or not valid_id(doc['invite_id']) or
            type(letter['admission']) is not bool or not isinstance(letter['connection'], dict) or
            not all(isinstance(letter[k], str) for k in ('name', 'title', 'text'))):
        raise ValueError('invalid description')
    if letter['node_id'] == letter['guild_id'] or any('\0' in letter[k] for k in ('name', 'title')):
        raise ValueError('invalid invitation')
    connection_settings(letter['connection'])
    text_refs.collect(letter['text'], {})
    return doc


def store(folder, doc):
    folder.mkdir(mode=0o700, exist_ok=True)
    check_directory(folder)
    path = folder / (digest(address(doc, 'X').stable) + '.invite')
    save(path, doc)
    return path


def save(path, doc):
    with NamedTemporaryFile(dir=path.parent) as f:
        f.write(encode(doc))
        f.flush()
        os.fsync(f.fileno())
        try:
            os.link(f.name, path)
        except FileExistsError:
            if load(path) != doc:
                raise StateConflict('同一邀请已有不同内容，请核对原件。')
    cli_credentials.sync_directory(path.parent)


def issue(path, me, member, send, contact, title):
    status, owner = me
    if status != 200:
        return me
    pending = path.with_name(path.name + '.pending')
    if path.exists():
        doc = load(path)
    elif pending.exists():
        doc = load(pending)
    else:
        text = '' if sys.stdin.isatty() else text_refs.expand(read_input(sys.stdin.buffer).decode())
        if '\0' in (title or ''):
            raise ValueError('invalid guild introduction')
        letter = dict(node_id=owner['node_id'], guild_id=owner['guild_id'], issuer=owner['member_id'],
                      name=owner['name'], connection=connection_settings(member.connection), title=title or '公会', text=text,
                      admission=not contact)
        doc = dict(letter=letter, secret=invite_code(), invite_id=hex_id(1))
        save(pending, doc)
    letter = doc['letter']
    if (origin_of(letter) != origin_of(owner) or owner['member_id'] != letter['issuer'] or
            letter['admission'] == contact or letter['connection'] != member.connection):
        raise WrongOrigin
    args = commitment(doc)
    reply = send(member, 'introduce' if contact else 'invite', args, args['invite_hash'])
    if reply[0] == 200:
        doc['invite_id'] = reply[1]['invite_id']
        save(path, doc)
        pending.unlink(missing_ok=True)
    return reply


def inbox(root):
    folder = root.parent / 'invitations'
    check_directory(folder)
    paths = sorted(folder.glob('*.invite'))
    if not paths:
        return {}
    from .brief import private_database
    with private_database(root / 'invitations.sqlite3') as db:
        db.execute('''CREATE TABLE IF NOT EXISTS letters (
            file TEXT PRIMARY KEY, stamp TEXT, address TEXT, issuer TEXT, description TEXT)''')
        entries = {}
        for path in paths:
            try:
                st = path.lstat()
                stamp = f'{st.st_ino}:{st.st_ctime_ns}:{st.st_size}'
                row = db.execute('SELECT address,issuer,description FROM letters WHERE file=? AND stamp=?',
                                 (path.name, stamp)).fetchone()
                if row is None:
                    doc = load(path)
                    row = (address(doc, 'X').stable, doc['letter']['issuer'], commitment(doc)['description_hash'])
                    db.execute('INSERT OR REPLACE INTO letters VALUES (?,?,?,?,?)', (path.name, stamp, *row))
                addr = Address.parse(row[0])
            except (KeyError, TypeError, ValueError, OSError, RecursionError, AttributeError):
                continue
            if addr in entries and entries[addr][1:] != row[1:]:
                raise StateConflict('邀请原件冲突，请核对投递。')
            entries[addr] = (path, *row[1:])
    codes = AddressBook().intern(entries)
    return {codes[a]: (a, *entry) for a, entry in entries.items()}


def local(text):
    frames = {}
    text_refs.collect(text, frames)
    rendered = text_refs.render(text_refs.literal(text), frames, AddressBook().intern(frames.values()))
    return ''.join(ch if ch.isprintable() or ch in '\n\t' else '�' for ch in rendered)


def code(addr):
    return AddressBook().intern([addr])[addr]


def page(text):
    return 200, dict(doorstep=text)


ACTIONS = {'check': '向公会核验署名和邀请现状', 'join': '加入公会，取得成员资格',
           'decline-invite': '谢绝本次邀请，保留已有往来', 'meet': '建立私人往来，不入会'}
STATES = {'unused': '可用', 'revoked': '已撤回或谢绝', 'used': '已使用'}


def history(db):
    # A decision concerns one invitation; correspondence survives that decision.
    db.execute('CREATE TABLE IF NOT EXISTS decisions(address TEXT PRIMARY KEY, choice TEXT)')
    db.execute('''CREATE TABLE IF NOT EXISTS verifications(
        address TEXT PRIMARY KEY, description TEXT NOT NULL, state TEXT NOT NULL, met INTEGER NOT NULL)''')


def remember(roll, doc, action, state):
    x = address(doc, 'X').stable
    description = commitment(doc)['description_hash']
    with roll.database() as db:
        history(db)
        db.execute('''INSERT INTO verifications VALUES (?,?,?,? OR EXISTS(
                SELECT 1 FROM decisions WHERE address=? AND choice='meet'))
            ON CONFLICT(address) DO UPDATE SET
                description=excluded.description, state=excluded.state, met=max(met,excluded.met)''',
                   (x, description, state, action == 'meet', x))
        if action != 'check':
            db.execute('INSERT OR REPLACE INTO decisions VALUES (?,?)', (x, action))


def command(addr, description, action):
    # A local action is not a portable command enclosure.
    n = int(digest(addr.stable + action + description)[:15], 16) + 1
    return Address(1, 1, 'C', n)


def visit(roll, doc, action):
    letter = doc['letter']
    pair = origin_of(letter)
    name = doorstep_name(*pair)
    with roll.database() as db:
        known = db.execute('SELECT name,member FROM stays WHERE node=? AND guild=?', pair).fetchone()
    if known:
        name = known[0]
    paths = roll.paths(name)
    member = paths.load()
    config = member.connection if member else letter['connection']
    status, route = client_rpc.connection(paths, config)
    if status != 200:
        return status, route
    query = commitment(doc)
    status, result = client_rpc.send(*route[:3], Member.generate(), 'invitation', query, '')
    if status != 200:
        return status, result
    if (origin_of(result) != pair or result['issuer'] != letter['issuer'] or result['invite_id'] != doc['invite_id']
            or result['admission'] != letter['admission']):
        raise WrongOrigin
    x = code(address(doc, 'X'))
    if action == 'check':
        remember(roll, doc, action, result['state'])
        return page(f'公会已核验邀请 {x} 和署名身份 {code(address(doc, "U"))} · {STATES[result["state"]]}')
    if not known:
        roll.reserve(name, route[-1])
        member = cli_credentials.register(paths, member, config, False)
    else:
        checked, me = client_rpc.send(*route[:3], member, 'me', {}, '')
        if checked != 200 or origin_of(me) != pair or me['member_id'] != known[1]:
            raise WrongOrigin
    args = dict(invite=doc['secret'])
    if action != 'join':
        args.update(issuer=letter['issuer'], invite_id=doc['invite_id'], description_hash=query['description_hash'])
    reply = client_rpc.send(*route[:3], member, action, args, query['invite_hash'])
    if reply[0] != 200:
        return reply
    if origin_of(reply[1]) != pair:
        raise WrongOrigin
    if action == 'decline-invite':
        state, message = 'revoked', '已谢绝。已有往来不变。'
    elif action == 'meet':
        state = 'unused' if letter['admission'] else 'used'
        message = '已建立私人往来，没有加入公会。'
    else:
        state, message = 'used', f'你加入了 {code(address(doc, "G"))}。'
    if not known:
        me = client_rpc.send(*route[:3], member, 'me', {}, '')
        if me[0] != 200 or origin_of(me[1]) != pair:
            raise WrongOrigin
        roll.record(name, me, visiting=bool(me[1].get('visitor')))
    if action == 'join':
        with roll.database() as db:
            db.execute('DELETE FROM visiting WHERE name=?', (name,))
    remember(roll, doc, action, state)
    return page(f'{x} · {message} 邀请人 {code(address(doc, "U"))}')


def guest(roll, matches, addr, suffix, known):
    # An established route takes precedence over any later invitation.
    if known:
        config = roll.load(addr[:2])[1].connection
    else:
        # Use an explicitly checked source in preference to an unverified one.
        with roll.database() as db:
            history(db)
            verified = set(db.execute('SELECT address,description FROM verifications'))
        checked = [entry for entry in matches.values() if (entry[0].stable, entry[3]) in verified]
        if not checked and len(matches) != 1:
            raise StateConflict('有几封邀请通向这座公会，请先核验其中一封。')
        entry = max(checked or matches.values(), key=lambda item: item[0].object_id)
        config = original(entry)['letter']['connection']
    status, conn = client_rpc.connection(roll.paths('guest'), config)
    if status != 200:
        return status, conn
    port, origin, pin, _ = conn
    if pin:
        raise StateConflict('公开阅读需要经核实的 HTTPS 或本机访客入口。')
    status, result = transport.request(port, None, 'guest-article', {'article_id': hex_id(addr.object_id)}, '', origin)
    if status != 200:
        return status, result
    body = result.decode()
    if suffix:
        parts = body.split('\n\n')
        if not suffix[1:].isdecimal() or not 1 <= int(suffix[1:]) <= len(parts):
            raise StateConflict('请核对原文中的段落。')
        body = parts[int(suffix[1:]) - 1]
    return page(local(body))


def original(entry):
    invitation, path, _, description = entry
    doc = load(path)
    if address(doc, 'X') != invitation or commitment(doc)['description_hash'] != description:
        raise WrongOrigin
    return doc


def invitation_action(roll, letters, addr, mode):
    for x, entry in letters.items():
        invitation, _, _, description = entry
        for action, label in ACTIONS.items():
            if command(invitation, description, action) != addr:
                continue
            doc = original(entry)
            if action == 'join' and not doc['letter']['admission']:
                raise WrongOrigin
            if mode != '!':
                return page(f'{label} · {x} · {code(address(doc, "G"))} · {code(address(doc, "U"))}\n'
                            '将联系公会。请先确认投递来源可信。尚未实施。')
            return visit(roll, doc, action)


def first_letter(roll, data, entry, resources):
    # Validate the complete letter before disclosing an identity. Reuse the ordinary
    # streaming writer and retry path, including for letters longer than one block.
    from . import cli_request, cli_writes
    if 'guild_id' in data:
        raise WrongOrigin
    if data.get('key') is not None:
        cli_request.retry_key('dm', data, data['key'])
    doc = original(entry)
    source = resources.enter_context(TemporaryFile())
    cli_writes.spool(source, b'', sys.stdin.buffer, data, literal=data.get('literal', False))
    data['_letter'] = source
    print('首次回信将建立私人往来，对方可以回信。不会入会。', file=sys.stderr)
    reply = visit(roll, doc, 'meet')
    return reply if reply[0] != 200 else None


def route(roll, data, resources):
    expr = data.get('expression', {})
    reading = data['action'] == 'read' and len(data.get('refs', ())) == 1
    sending = data['action'] == 'dm' and data.get('member_id') != 'me'
    ref = expr.get('ref') or (data['refs'][0] if reading else data.get('member_id') if sending else None)
    if not ref or not ref.startswith(('⟬X', '⟬U', '⟬G', '⟬D', '⟬C')) or expr.get('pairs'):
        return
    base, suffix = text_refs.split_location(ref)
    addr = AddressBook().lookup([base])[base]
    if sending and (addr.kind != 'U' or suffix):
        return
    mode = expr.get('mode', '')
    if addr.kind == 'C':
        if addr[:2] == (1, 1):
            return invitation_action(roll, inbox(roll.root), addr, mode)
        return
    pair = addr[:2]
    with roll.database() as db:
        known = db.execute('SELECT name,name IN (SELECT name FROM visiting) FROM stays WHERE node=? AND guild=?', pair).fetchone()
    joined = known and not known[1]
    if addr.kind != 'X' and joined:
        return
    matches = {x: entry for x, entry in inbox(roll.root).items() if entry[0][:2] == pair and
               (addr.kind != 'U' or hex_id(addr.object_id) == entry[2])}
    if not matches or (addr.kind == 'X' and base not in matches):
        return
    if addr.kind == 'D':
        return None if mode else guest(roll, matches, addr, suffix, known)
    with roll.database() as db:
        history(db)
        facts = {x: db.execute('''SELECT choice,state,met FROM (SELECT ? address)
                    LEFT JOIN decisions USING(address) LEFT JOIN verifications v USING(address)
                    WHERE v.description IS NULL OR v.description=?''', (a.stable, desc)).fetchone() or (None, None, False)
                 for x, (a, _, _, desc) in matches.items()}
    available = [x for x, (choice, state, _) in facts.items()
                 if choice not in ('join', 'decline-invite') and state not in ('used', 'revoked')]
    # Never choose an invitation by the order of hashed filenames.
    x = base if addr.kind == 'X' else max(available or matches, key=lambda key: matches[key][0].object_id)
    invitation, _, issuer, description = matches[x]
    linked = known and any((met or choice == 'meet') and matches[k][2] == issuer
                           for k, (choice, _, met) in facts.items())
    if addr.kind == 'U' and linked:
        return  # The ordinary profile and the existing conversation take precedence.
    if sending:
        if not available:
            if known:
                return  # The guild can still recognize older correspondence.
            return 403, dict(error='invalid_invite', hint='没有可用的邀请。已有往来不受影响。')
        if len(available) > 1:
            return 400, dict(error='choose_invitation', hint='请先选择一封邀请建立往来：' + ' '.join(available))
        return first_letter(roll, data, matches[x], resources)
    doc = original(matches[x])
    letter = doc['letter']
    g, u = (code(address(doc, k)) for k in 'GU')
    choice, state, met = facts[x]
    title, name = (' '.join(local(letter[k]).split()) for k in ('title', 'name'))
    lines = [f'邀请 {x} · {title} {g}', f'署名 {name} {u} · ' + ('公会已核验署名' if state else '邀请所述，尚未核验')]
    if met or choice == 'meet':
        lines.append('已建立私人往来')
    if choice == 'join':
        lines.append('已应邀加入')
    elif choice == 'decline-invite':
        lines.append('已谢绝')
    elif state:
        lines.append('上次核验 · ' + STATES[state])
    if joined and choice != 'join':
        lines.append('你已加入这座公会')
    if addr.kind != 'X' and len(matches) > 1:
        lines.append('其他邀请 · ' + ' '.join(k for k in matches if k != x))
    if mode == '?':
        choices = ['check']
        if joined or linked:
            lines.append(f'写信 · yonder send {u}')
        elif x in available:
            choices.append('meet')
            if sum(matches[k][2] == issuer for k in available) == 1:
                lines.append(f'写信 · yonder send {u}（首次回信建立私人联系，不入会）')
        if x in available:
            if letter['admission'] and not joined:
                choices.append('join')
            choices.append('decline-invite')
        lines.extend(f'{ACTIONS[k]} {code(command(invitation, description, k))}' for k in choices)
    elif addr.kind == 'G':
        lines.append('尚未加入。')
    elif addr.kind == 'X':
        lines.extend(['', local(letter['text'])])
    return page('\n'.join(lines))


def host(roll, request):
    if request['action'] == 'deliver':
        doc = load(Path(request['file']))
        folder = roll.root.parent / 'invitations'
        exists = (folder / (digest(address(doc, 'X').stable) + '.invite')).exists()
        store(folder, doc)
        return dict(code=code(address(doc, 'X')), new=not exists)
    return resolve(roll, request)


def resolve(roll, request):
    receiving = request['action'] == 'knock'
    if receiving:
        addr = Address.parse(request['target'])
    else:
        ref = request['ref']
        addr = AddressBook().lookup([ref])[ref]
    paths, member, expected = roll.load(addr[:2])
    binding = digest(encode(member.connection).decode())
    if receiving and (expected != hex_id(addr.object_id) or binding != request['binding']):
        raise WrongOrigin
    status, route = client_rpc.connection(paths, member.connection)
    if status != 200:
        raise WrongOrigin

    def fetch(action, fields):
        status, result = client_rpc.send(*route[:3], member, action, fields, '')
        if status != 200 or origin_of(result) != addr[:2]:
            raise WrongOrigin
        return result

    if fetch('me', {})['member_id'] != expected:
        raise WrongOrigin
    own = Address(*addr[:2], 'U', int(expected, 16))
    if receiving:
        sender = Address.parse(request['sender'])
        if addr != own or sender.kind != 'U' or sender[:2] != addr[:2]:
            raise WrongOrigin
        return dict(sender=code(sender))
    if request['action'] == 'resolve':
        if addr.kind != 'U':
            raise WrongOrigin
        return dict(sender=own.stable, target=addr.stable, binding=binding)
    # Only headers leave the guild. A reply means a typed mention in the same room.
    target = hex_id(addr.object_id)
    fields = dict(headers_only=True)
    if addr.kind == 'U':
        fields.update(member_id=target, sender_id=target)
    elif addr.kind == 'R':
        fields.update(room_id=target)
    elif addr.kind == 'M':
        fields.update(replies_to=target)
    else:
        raise ValueError('choose U, R or M')
    token = digest(own.stable + addr.stable)
    if request.get('token', token) != token:
        raise WrongOrigin
    while True:
        batch = fetch('messages', fields)
        for item in batch['items']:
            if item['sender'] == expected:
                continue
            mid = int(item['message_id'], 16)
            if mid <= request.get('after', 0):
                break
            notice = None
            if request.get('watching') or addr.kind == 'M':
                sender = code(Address(*addr[:2], 'U', int(item['sender'], 16)))
                notice = f'来自 {sender} · 新来信 {code(Address(*addr[:2], "M", mid))}'
            return dict(token=token, after=mid, notice=notice)
        else:
            if batch.get('next_before'):
                fields['before'] = batch['next_before']
                continue
        return dict(token=token, after=request.get('after', 0))


ARRANGEMENTS = {'once': '只为下一封来信醒来', 'on': '一直为新来信醒来', 'off': '撤销来信提醒', 'knock': '尝试敲门'}


def habitat(roll):
    entry = roll.root.parent / 'bin/habitat'
    worker = Path(__file__).resolve().parents[3] / 'habitat/scripts/run.py'
    if entry.is_file() and worker.is_file():
        return [sys.executable, '-I', '-B', worker, '--self-entry', entry, 'self']


def arrangements(roll, addr):
    import subprocess
    if addr.kind not in 'QURM' or not (cmd := habitat(roll)):
        return []
    result = subprocess.run([*cmd, 'open', code(addr), '?'], stdin=subprocess.DEVNULL, capture_output=True)
    paths = [] if result.returncode else json.loads(result.stdout)
    if addr.kind == 'Q':
        return paths
    for action, title in ARRANGEMENTS.items():
        if action == 'knock' and addr.kind != 'U':
            continue
        if addr.kind == 'M':
            title = {'once': '等这封信的回音，已有回音就告诉我', 'on': '一直为这封信的新回音醒来',
                     'off': '撤销这封信的回音提醒'}[action]
        local_id = int(digest(action + addr.stable)[:15], 16) + 1
        ref = code(Address(1, 1, 'C', local_id))
        with roll.database() as db:
            db.execute('CREATE TABLE IF NOT EXISTS arrangements(ref TEXT PRIMARY KEY, action TEXT, target TEXT)')
            db.execute('INSERT OR IGNORE INTO arrangements VALUES (?,?,?)', (ref, action, addr.stable))
        paths.append(dict(title=title, ref=ref))
    return paths


def local_action(roll, data):
    import subprocess
    expr = data.get('expression', {})
    ref = expr.get('ref', '')
    if not ref.startswith('⟬C') or expr.get('pairs') or not (cmd := habitat(roll)):
        return
    with roll.database() as db:
        if not db.execute("SELECT 1 FROM sqlite_schema WHERE name='arrangements'").fetchone():
            return
        row = db.execute('SELECT action,target FROM arrangements WHERE ref=?', (ref,)).fetchone()
    if not row:
        return
    action, target = row
    addr = Address.parse(target)
    title = next(item['title'] for item in arrangements(roll, addr) if item['ref'] == ref)
    if expr['mode'] != '!':
        return page(f'{title} · {code(addr)} · 尚未实施。由家里的 Habitat 执行。')
    args = ['knock'] if action == 'knock' else ['plan', '--' + action]
    result = subprocess.run([*cmd, *args, code(addr)], stdin=subprocess.DEVNULL, capture_output=True)
    if result.returncode:
        raise StateConflict('未能完成，请核对家里的提醒许可和公会连接。')
    if action == 'knock':
        return page('已尝试敲门。不保证对方听见。')
    if notice := json.loads(result.stdout).get('arrived', {}).get(code(addr)):
        return page(f'{code(addr)} 已经有回音了。{notice}')
    return page(f'已安排 · {title} · {code(addr)}')


def adopt(roll, book, spec, expr):
    """Translate inert, typed correspondence. Punctuation comes only from the reader."""
    import subprocess
    from . import cli_forms
    if not roll.root or not (cmd := habitat(roll)):
        raise StateConflict('建立安排需要家里的 Habitat。')
    values = {k: cli_forms.local(v) for k, v in spec['values'].items()}
    for k, v in values.items():
        if not k.isidentifier() or '⟬⟬' in v or '⟭⟭' in v:
            raise StateConflict('请核对安排的角色和地址。')
    if '动作' in values:
        operation = values.pop('动作')
        effect = values.pop('方式', '')
        if operation not in cli_forms.COMMANDS or effect not in ('便', '准备') or {'便', '准备'} & values.keys():
            raise StateConflict('无法核对安排的后果。')
        fixed = {k[2:]: text_refs.expand(values.pop(k)) for k in list(values) if k.startswith('已填')}
        values[effect] = cli_forms.command_code(book, operation, fixed)
    # Keep the correspondent's data off argv. Only the adopting resident supplies
    # edits and punctuation; the home applies the very same rules as for a local C.
    args = [*cmd, 'open', '来信', *expr['pairs']]
    if expr['mode']:
        args.append(expr['mode'])
    result = subprocess.run(args, input=encode(values), capture_output=True)
    if result.returncode:
        raise StateConflict(result.stderr.decode().strip())
    help_text = result.stdout.decode().strip()
    if expr['mode'] != '!' and '动作' in spec['values']:
        # Display the fixed audience and prose only if that action survived editing.
        selected = dict(pair.split('=', 1) for pair in expr['pairs'])
        if not {'准备', '便'} & selected.keys() or values[effect] in (selected.get('准备'), selected.get('便')):
            action = cli_forms.COMMANDS[operation]
            details = [values[effect] + ' ' + action.title + ' · ' + action.effect]
            for role in action.roles:
                value = json.dumps(cli_forms.local(fixed[role]), ensure_ascii=False) if role in fixed else '_____'
                details.append(f'{role}　{value}')
            help_text += '\n' + '\n'.join(details)
    return dict(subject=expr['ref'], help=help_text, paths=[])
