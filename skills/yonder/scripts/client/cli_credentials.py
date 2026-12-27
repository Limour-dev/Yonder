"""Online membership checks and durable changes to member credentials."""
import json
import os
import tomllib

from .client_paths import delivery_code
from .secret_files import check_directory, mode_of
from .common import valid_id
from .identity import Member, password, read_file


def wake_matches(home, result, delivery, trigger=None):
    # External timers supply an owner; resident CLI and web wakes carry a receipt.
    # An installed resident alone doesn't make an ordinary session a wake.
    expected = os.getenv('YONDER_EXPECTED_OWNER')
    receipts = [code for code in (delivery, os.getenv('YONDER_DELIVERY')) if code is not None]
    if expected is None and not receipts:
        return False
    guild, member = result.get('guild_id'), result.get('member_id')
    actual = f'{guild}:{member}'
    if not valid_id(guild) or not valid_id(member) or (expected is not None and expected != actual):
        return False
    root = home / 'resident'
    try:
        if mode_of(root) is not None:
            check_directory(root)
            cfg = tomllib.loads(read_file(root / 'resident.toml').decode())
            if cfg.get('owner') != actual:
                return False
        if receipts:
            header = read_file(root / 'wake-after')
            raw = read_file(root / 'wake-trigger')
            if len(header) < 33 or not all(code == delivery_code(header, actual, raw) for code in receipts):
                return False
            if trigger is not None:
                record = json.loads(raw)
                if not isinstance(record, dict):
                    return False
                trigger.update(record)
    except (OSError, ValueError, RecursionError):
        # Optional wake metadata cannot invalidate a successful login.
        return False
    return True


def verify_trigger(home, result, delivery, member, send):
    record = {}
    if not wake_matches(home, result, delivery, record):
        return False
    reason = os.getenv('YONDER_WAKE_REASON')
    if delivery is not None or 'YONDER_DELIVERY' in os.environ:
        if not record.get('reason') or (reason and reason != record['reason']):
            return False
        if record.get('node_id') not in (None, result['node_id']):
            return False
        if record.get('dm_state') and record['dm_state'] != result['chat'].get('dm_state'):
            return False
        for event in record['events']:
            if event['kind'] not in ('dm', 'group'):
                continue
            room = event['room_id']
            pending = result['chat'].get('pending_' + event['kind'] + 's', [])
            match = next((item for item in pending if item['room_id'] == room), None)
            if match and match['last_unread_id'] == event['message_id']:
                continue
            # Beyond the overview shortcuts or after a concurrent arrival, check the exact original.
            query = dict(room_id=room, message_id=event['message_id'])
            status, item = send(member, 'message', query, '')
            if status != 200 or item.get('sender') == result['member_id'] or item.get('seq') != event['seq']:
                return False
            if any(item.get(k) != v for k, v in (query | {k: result[k] for k in ('node_id', 'guild_id')}).items()):
                return False
        if not wake_matches(home, result, delivery):
            return False
        result.update(delivery_verified=True, trigger_events=record['events'])
    result.update(matched=True, trigger=record.get('reason', reason))
    return True

def membership(home, result, refs, *, account, delivery):
    expected = delivery is not None or any(k in os.environ for k in ('YONDER_EXPECTED_OWNER', 'YONDER_DELIVERY'))
    verdict = dict(matched=wake_matches(home, result, delivery), expected=expected, account=account)
    keys = ('member_id', 'name', 'guild_id', 'node_id', 'dm_retention')
    if account:
        keys += ('duties', 'credential_id', 'recovery_id', 'name_lease')
    records = {k: result[k] for k in keys if k in result}
    rendered = refs.render('me', dict(verdict, **records), business=True)
    return 200, rendered | dict(owner=f"{result['guild_id']}:{result['member_id']}", node=result['node_id'])


def register(paths, member, settings, lock):
    if not member:
        member = Member.generate({'connection': settings}, password(confirm=True) if lock else None)
        paths.save_new(member)
        sync_directory(paths.key.parent)
    elif lock and not member.passphrase:
        raise ValueError('existing file is not locked')
    elif not member.connection:
        member.extensions['connection'] = settings
        update_file(member, paths.key)
    return member


def sync_directory(home):
    # Persist the new directory entry as well as the file contents.
    if os.name == 'posix':
        fd = os.open(home, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


def rotate(current, member, credential, send):
    if not valid_id(credential):
        return 400, {'error': 'invalid_text', 'hint': 'use the credential reference from me --account'}
    home = current.parent
    pending = home / f'member.{credential}.next'
    status, identity = send(member, 'me', {}, '')
    if status == 200 and identity.get('credential_id') == credential:
        # Persist the candidate before revocation. Retries must use the same file.
        if not pending.exists():
            member.rotated().save(pending)
        sync_directory(home)
        candidate = Member.load(pending, member.passphrase)
        auth = member
    elif status == 401 and pending.exists():
        # Commit succeeded but the reply or the local rename may have failed.
        candidate = auth = Member.load(pending, member.passphrase)
    elif status == 200:
        # Already installed: request only the receipt matching our current key.
        candidate = auth = member
    else:
        return status, identity

    if candidate is not member:
        if (candidate.binding() != member.binding() or candidate.extensions != member.extensions
                or candidate.handle == member.handle or candidate.passphrase != member.passphrase):
            raise ValueError('mismatched rotation candidate')
    data = {'credential_id': credential, 'new_key_hash': candidate.handle, 'candidate': candidate}
    status, result = send(auth, 'rotate', data, credential)
    if status == 200 and candidate is not member:
        if (result.get('revoked_credential_id') != credential or not member.unchanged(current)
                or not candidate.unchanged(pending)):
            raise ValueError('rotation files or receipt changed')
        pending.replace(current)
        sync_directory(home)
    return status, result


def update_file(member, path):
    # Do not touch the active file until the new container is durable.
    staged = path.with_name(f'member.{os.urandom(16).hex()}.next')
    member.save(staged)
    if not member.unchanged(path):
        staged.unlink()
        raise ValueError('identity changed during update')
    staged.replace(path)
    sync_directory(path.parent)


def recovery(paths, member, action, data, send, offline):
    path, lock = data['file'], data['lock']
    if action == 'enroll-recovery':
        if not member:
            raise ValueError('missing member.key')
        status, me = send(member, 'me', {}, '')
        if status != 200:
            return status, me
        scope = {k: me[k] for k in ('node_id', 'guild_id', 'member_id')}
        connection = member.connection | {'recovery_for': scope}
        if not path.exists():
            if me.get('recovery_id'):
                raise ValueError('already enrolled')
            Member.generate({'connection': connection}, password(True) if lock else None).save(path)
        sync_directory(path.parent)
        candidate = Member.load(path)
        signer = member
    else:
        signer = offline
        connection = signer.connection.copy()
        scope = connection.pop('recovery_for', None)
        if not isinstance(scope, dict) or set(scope) != {'member_id', 'node_id', 'guild_id'}:
            raise ValueError('not a recovery file')
        connection['restored_from'] = signer.handle
        if not member:
            paths.save_new(Member.generate({'connection': connection}, password(True) if lock else None))
        sync_directory(paths.key.parent)
        candidate = paths.load()
    if candidate.connection != connection or (lock and not candidate.passphrase):
        raise ValueError('wrong recovery file or destination')
    payload = scope | dict(new_key_hash=candidate.handle, candidate=candidate)
    reply = send(signer, action, payload, candidate.handle)
    if action == 'recover' and reply[0] == 401:
        # A consumed key cannot authenticate. Retry the exact receipt as the new login.
        return send(candidate, action, payload, candidate.handle)
    return reply
