"""Private letters of introduction. Reading and exploring are entirely local."""
import json
import os
from pathlib import Path
import stat
import sys
from tempfile import NamedTemporaryFile

from . import cli_credentials, client_rpc, text_refs, transport
from .addresses import Address, AddressBook, WrongOrigin, origin_of
from .common import digest, encode, hex_id, parse_invite, unique_fields, valid_id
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


def command(addr, description, action):
    # A local action is not a portable command enclosure.
    n = int(digest(addr.stable + action + description)[:15], 16) + 1
    return Address(1, 1, 'C', n)


def visit(roll, doc, action):
    letter = doc['letter']
    pair = origin_of(letter)
    name = 'door-' + letter['guild_id'] + '-' + letter['node_id']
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
        state = {'unused': '可用', 'revoked': '已撤回或谢绝', 'used': '已使用'}[result['state']]
        return page(f'公会已核验邀请 {x} 和署名身份 {code(address(doc, "U"))} · {state}')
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
        message = '已谢绝。已有往来不变。'
    elif action == 'meet':
        message = '已建立私人往来，没有加入公会。'
    else:
        message = f'你加入了 {code(address(doc, "G"))}。'
    if not known:
        me = client_rpc.send(*route[:3], member, 'me', {}, '')
        if me[0] != 200 or origin_of(me[1]) != pair:
            raise WrongOrigin
        roll.record(name, me, visiting=bool(me[1].get('visitor')))
    if action == 'join':
        with roll.database() as db:
            db.execute('DELETE FROM visiting WHERE name=?', (name,))
    with roll.database() as db:
        db.execute('CREATE TABLE IF NOT EXISTS decisions(address TEXT PRIMARY KEY, choice TEXT)')
        db.execute('INSERT OR REPLACE INTO decisions VALUES (?,?)', (address(doc, 'X').stable, action))
    return page(f'{x} · {message} 邀请人 {code(address(doc, "U"))}')


def guest(roll, doc, addr, suffix):
    status, conn = client_rpc.connection(roll.paths('guest'), doc['letter']['connection'])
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


def route(roll, data):
    expr = data.get('expression', {})
    reading = data['action'] == 'read' and len(data.get('refs', ())) == 1
    sending = data['action'] == 'dm' and data.get('member_id') != 'me'
    ref = expr.get('ref') or (data['refs'][0] if reading else data.get('member_id') if sending else None)
    if not ref or not ref.startswith(('⟬X', '⟬U', '⟬G', '⟬D', '⟬C')) or expr.get('pairs'):
        return
    letters = inbox(roll.root)
    if not letters:
        return
    base, suffix = text_refs.split_location(ref)
    addr = AddressBook().lookup([base])[base]
    mode = expr.get('mode', '')
    if addr.kind == 'C':
        for x, (invitation, path, _, description) in letters.items():
            for action, label in ACTIONS.items():
                if command(invitation, description, action) == addr:
                    doc = load(path)
                    if address(doc, 'X') != invitation or commitment(doc)['description_hash'] != description:
                        raise WrongOrigin
                    if action == 'join' and not doc['letter']['admission']:
                        raise WrongOrigin
                    if mode != '!':
                        return page(f'{label} · {x} · {code(address(doc, "G"))} · {code(address(doc, "U"))}\n将联系邀请所述公会。请先确认投递来源可信。尚未实施。')
                    return visit(roll, doc, action)
        return
    pair = addr[:2]
    with roll.database() as db:
        known = db.execute('SELECT name,name IN (SELECT name FROM visiting) FROM stays WHERE node=? AND guild=?', pair).fetchone()
    if addr.kind != 'X' and known and not known[1]:
        return
    for x, (invitation, path, issuer, description) in letters.items():
        if invitation[:2] != pair or (addr.kind == 'X' and addr != invitation) or (
                addr.kind == 'U' and hex_id(addr.object_id) != issuer):
            continue
        doc = load(path)
        if address(doc, 'X') != invitation or commitment(doc)['description_hash'] != description:
            raise WrongOrigin
        if sending:
            if known:
                with roll.database() as db:
                    linked = db.execute('''SELECT 1 FROM sqlite_schema WHERE name='decisions' ''').fetchone() and any(
                        db.execute('SELECT 1 FROM decisions WHERE address=? AND choice IN (\'meet\',\'decline-invite\')',
                                   (a.stable,)).fetchone()
                        for a, _, who, _ in letters.values() if a[:2] == pair and who == issuer)
                if linked:
                    return
            print('首次回信将建立私人往来，对方可以回信。不会入会。', file=sys.stderr)
            reply = visit(roll, doc, 'meet')
            return reply if reply[0] != 200 else None
        if addr.kind == 'D':
            return None if mode else guest(roll, doc, addr, suffix)
        letter = doc['letter']
        g, u = (code(address(doc, k)) for k in 'GU')
        with roll.database() as db:
            db.execute('CREATE TABLE IF NOT EXISTS decisions(address TEXT PRIMARY KEY, choice TEXT)')
            decision = db.execute('SELECT choice FROM decisions WHERE address=?', (address(doc, 'X').stable,)).fetchone()
        state = decision[0] if decision else None
        title, name = (' '.join(local(letter[k]).split()) for k in ('title', 'name'))
        heading = f'邀请 {x} · {title} {g}\n署名 {name} {u} · 邀请所述，非身份认证'
        if state:
            heading += '\n' + {'meet': '已建立往来', 'join': '已应邀加入', 'decline-invite': '已谢绝'}[state]
        if addr.kind == 'U' and known and state in ('meet', 'decline-invite'):
            return
        if mode == '?':
            choices = ['check']
            if not state:
                choices.append('meet')
            if state not in ('join', 'decline-invite') and (not state or letter['admission']):
                if letter['admission']:
                    choices.append('join')
                choices.append('decline-invite')
            return page('\n'.join([heading, f'写信 · yonder send {u}（首次回信建立私人联系，不入会）',
                                   *(f'{ACTIONS[k]} {code(command(invitation, description, k))}' for k in choices)]))
        if addr.kind == 'U' and known:
            return
        if addr.kind == 'G':
            return page(heading + '\n尚未加入。')
        return page(heading + '\n\n' + local(letter['text']))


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
    if addr.kind not in 'URM' or not habitat(roll):
        return []
    paths = []
    for action, title in ARRANGEMENTS.items():
        if action == 'knock' and addr.kind != 'U':
            continue
        if addr.kind == 'M':
            title = title.replace('来信', '明确引用这封信的回音')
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
    return page('已尝试敲门。不保证对方听见。' if action == 'knock' else f'已安排 · {title} · {code(addr)}')
