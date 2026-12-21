"""Yonder test client. JSON output is data, not instructions."""

import argparse
from getpass import getpass
from http.client import HTTPException
import json
import os
import sys

from cryptography.hazmat.primitives.asymmetric.mlkem import MLKEM768PublicKey

from . import brief, cli_member, cli_pages, cli_social, cli_tasks, memory_client, wait_client
from .client_paths import MemberPaths, StateConflict
from .common import (EVIDENCE, EXPERIMENT, PORT, REQUEST_KEY, WRITES, decode_sealed, digest, encode, valid_id,
                     invite_file, parse_invite, unique_fields)
from .identity import Member, b64, password, unpack
from .sealed import local, read_public, verified_public
from .transport import TransportError, encrypted_request, parse_origin, request


def build_parser(skill=False, parser_class=argparse.ArgumentParser):
    parser = parser_class(description=__doc__)
    output = parser.add_mutually_exclusive_group()
    parser.set_defaults(view='scene' if skill else 'full')
    output.add_argument('--brief', dest='view', action='store_const', const='brief',
                        help='short IDs and summary JSON')
    output.add_argument('--full', dest='view', action='store_const', const='full',
                        help='original JSON and full IDs (ordinary CLI default)')
    parser.add_argument('--home', default=os.getenv('YONDER_HOME'),
                        help='private state (YONDER_HOME; defaults to KEY directory; looks for member.key in '
                             './.yonder then ~/.yonder)')
    parser.add_argument('--key', dest='member_file', default=os.getenv('YONDER_KEY'),
                        help='portable member file (YONDER_KEY; default HOME/member.key)')
    parser.add_argument('--port', default=os.getenv('YONDER_PORT'), type=int,
                        help='trusted loopback port (YONDER_PORT)')
    parser.add_argument('--url', help='guild HTTPS origin (https://host[:port]); '
                                      'without explicit KEY, HOME/node.pub selects encrypted RPC')
    commands = parser.add_subparsers(dest='action', required=True)
    cli_member.membership(commands)
    cli_tasks.discovery(commands)
    cli_social.conversations(commands)
    wait_client.command(commands)
    cli_social.publishing(commands)
    cli_member.economy(commands)
    cli_pages.pages(commands)
    cli_tasks.contracts(commands)

    # These writes derive their retry key from the request or a local file.
    automatic = {'join', 'invite', 'revoke-invite', 'rotate', 'enroll-recovery', 'recover', 'save-memory', 'forget-memory'}
    for action in (WRITES & commands.choices.keys()) - automatic:
        command = commands.choices[action]
        command.add_argument('--retry', '--key', dest='key', default='', required=action != 'live',
                             help='unique request ID; reuse on retries only')
    detail = 'detail' if skill else 'full'
    for command in commands.choices.values():
        command.add_argument('--detail', dest='view', action='store_const', const=detail, default=argparse.SUPPRESS)
    output.add_argument('--detail', dest='view', action='store_const', const=detail,
                        help='complete record with exact fields and full IDs')
    if skill:
        parser.usage = '%(prog)s [OPTIONS] COMMAND ...'
    return parser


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
        return 400, {'error': 'invalid_text', 'hint': 'use the full credential_id from me'}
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


def connection(paths, config, port=None, url=None):
    """Resolve the same saved endpoint and pin policy for CLI and host listeners."""
    saved = config.get('origin')
    try:
        target = url if url is not None else saved
        origin = parse_origin(target) if target is not None else None
        if saved and url and parse_origin(saved).scheme == 'https' and saved.rstrip('/') != url.rstrip('/'):
            raise ValueError('wrong origin')
    except (ValueError, TypeError, AttributeError):
        return 400, {'error': 'invalid_url', 'hint': 'use the saved site origin without credentials, path, query or fragment'}
    public = None
    if 'node_public_key' in config:
        public = MLKEM768PublicKey.from_public_bytes(unpack(config['node_public_key'], 1184))
    node_key = paths.home / 'node.pub'
    try:
        if not paths.explicit:
            node_key.lstat()  # Even a broken or inaccessible pin must not select the web API.
    except FileNotFoundError:
        node_key = None
    if not paths.explicit and node_key is not None:
        external = read_public(node_key)
        if public and public.public_bytes_raw() != external.public_bytes_raw():
            raise ValueError('node pin changed; verify with pin-node')
        public = external
    if public and origin is None:
        return 400, {'error': 'rpc_config', 'hint': 'use --url with the verified HOME/node.pub'}
    if not public and origin is not None and origin.scheme != 'https':
        return 400, {'error': 'rpc_config', 'hint': 'use https:// or configure encrypted RPC with a verified HOME/node.pub'}
    if port is None:
        port = config.get('port', PORT)
    if origin is None and (type(port) is not int or not 1 <= port <= 65535):
        return 400, {'error': 'invalid_url', 'hint': 'invalid loopback port'}

    endpoint = target.rstrip('/') if origin else f'loopback:{port}'
    return 200, (port, origin, public, endpoint)


def run(data, *, compact=False, after_output=None):
    paths = MemberPaths.select(data.pop('home', None), data.pop('member_file', None))
    home, current = paths.home, paths.key
    port, action, key = data.pop('port'), data.pop('action'), data.pop('key', '')
    url = data.pop('url', None)
    if action == 'memory-keygen':
        return memory_client.generate(data['secret'])
    if action in ('keygen', 'node-keygen', 'verify-key', 'seal', 'open'):
        return local(paths, action, data, sys.stdin.buffer)
    member = paths.load()
    if action == 'pin-node':
        if not member or 'node_public_key' not in member.connection:
            raise ValueError('expected RPC identity')
        public = verified_public(data)
        member.connection['node_public_key'] = b64(public.public_bytes_raw())
        update_file(member, current)
        return 200, {'fingerprint': data['fingerprint']}
    config = member.connection if member else {}
    offline = Member.load(data['file']) if action == 'recover' else None
    if offline:
        config = offline.connection
    status, resolved = connection(paths, config, port, url)
    if status != 200:
        return status, resolved
    port, origin, public, endpoint = resolved
    if member:
        refs = brief.References(home, member, endpoint)
        try:
            refs.expand(data)
        except brief.UnknownReference:
            return 400, {'error': 'unknown_reference', 'hint': 'refresh with the same identity and origin or use full IDs'}
        except OSError:
            return 400, {'error': 'reference_cache_unavailable', 'hint': 'check private cache or use full IDs'}
        if action == 'resolve':
            return 200, {'ids': data['object_ids']}

    def finish(reply):
        status, result = reply
        if member:
            try:
                brief.resident_progress(home, refs.scope, action, data, reply, compact, after_output)
            except OSError:
                result['progress_unavailable'] = True
        if compact and status == 200:
            return status, refs.render(action, result)
        return reply

    def send(identity, action, data, key):
        if action == 'lobby' and compact:  # Also covers wake and the first lobby after joining.
            data = {'chat_limit': 0, **data, 'skip_tasks': True}
        for attempt in range(2):
            try:
                if public:
                    return encrypted_request(origin, public, identity, action, data, key)
                return request(port, identity, action, data, key, origin)
            except (TimeoutError, TransportError) as err:
                if attempt or action in WRITES or (isinstance(err, TransportError) and
                                                  (err.connection == 'tls' or err.reason != 'TimeoutError')):
                    raise

    if action in ('enroll-recovery', 'recover'):
        return recovery(paths, member, action, data, send, offline)
    if action == 'forget-memory':
        key = data['memory_id']
    if action in ('save-memory', 'retry-memory', 'read-memory', *memory_client.JOURNAL):
        if not member:
            raise ValueError('missing member.key')
        return finish(memory_client.run(action, data, sys.stdin.buffer, member, send, home))
    if action == 'revoke-invite':
        key = data['invite_id']
        if not valid_id(key):
            return 400, {'error': 'invalid_text', 'hint': 'use the full invite_id from invites, not the code'}
    if action == 'live' and not key and member:
        target = {'public': True} if data.get('public') else {'room_id': data['room_id']}
        status, signal = send(member, 'presence', target, '')
        if status != 200:
            return status, signal
        key = signal['change_key']
        # A timeout does not prove the change failed. Preserve the exact intent for a manual retry.
        try:
            status, result = send(member, action, data, key)
        except TransportError as err:
            return 1, {'error': 'client_error', 'reason': err.reason, 'hint': f'retry identical live action with --retry {key}'}
        return finish((status, result | {'retry': key}))
    if action in WRITES - {'join', 'invite', 'rotate'} and not REQUEST_KEY.fullmatch(key):
        return 400, {'error': 'invalid_key', 'hint': 'use 1..96 characters from A-Z a-z 0-9 _ . : -'}
    if action == 'publish-article' and 'cite_post_id' in data and 'cite_id' not in data:
        return 400, {'error': 'invalid_fields', 'hint': '--cite-post requires --cite ARTICLE_ID; nothing sent'}
    if action == 'publish-article' and 'relation' in data and 'cite_id' not in data:
        return 400, {'error': 'invalid_fields', 'hint': '--relation requires --cite ARTICLE_ID; nothing sent'}
    after_join = None
    if action == 'lobby':
        name, path = data.pop('join', None), data.pop('invite_file', None)
        if path is not None and name is None:
            return 400, {'error': 'invalid_fields', 'hint': '--invite-file requires --join'}
        # An unreadable key or a failed request is never a reason to spend another invitation.
        if name is not None and member is None:
            after_join = data
            action, data = 'join', {'name': name, 'file': path}
    if action == 'join':
        if not data['name'].strip():
            del data['name']
        path = data.pop('file')
        if path is None:
            try:
                raw = getpass('Invitation code: ') if sys.stdin.isatty() else sys.stdin.buffer.readline(129).decode()
                if len(raw) > 128:
                    raise ValueError('overlong code')
                data['invite'] = parse_invite(raw)
            except (EOFError, ValueError):
                return 400, {'error': 'invalid_invite', 'hint': 'enter a single invitation code'}
        else:
            data['invite'] = invite_file(path)
        lock = data.pop('lock', False)
        settings = {'origin': endpoint} if origin else {'port': port}
        if public:
            settings['node_public_key'] = b64(public.public_bytes_raw())
        if not member:
            member = Member.generate({'connection': settings}, password(confirm=True) if lock else None)
            paths.save_new(member)
            refs = brief.References(home, member, endpoint)
            sync_directory(current.parent)
        elif lock and not member.passphrase:
            raise ValueError('existing file is not locked')
        elif not config:
            member.extensions['connection'] = settings
            update_file(member, current)
        key = 'join'
        if after_join is not None:
            status, result = send(member, action, data, key)
            if status != 200:
                return status, result
            action = 'lobby'
            return finish(send(member, action, after_join, ''))
    if action == 'rotate' and member:
        return finish(rotate(current, member, data['credential_id'], send))
    if action == 'invite':
        if not member:
            raise ValueError('missing member.key')
        code = invite_file(data.pop('file'), create=True)
        key = data['invite_hash'] = digest(code)
    if action in ('offer-handoff', 'record-experiment', 'review-experiment'):
        # Stdin must never replace the target, sharing consent or other CLI arguments.
        required = {'offer-handoff': {'purpose', 'forwarding', 'goal', 'progress', 'unverified', 'next_step', 'sources'},
                    'record-experiment': EXPERIMENT.keys(), 'review-experiment': EVIDENCE.keys()}[action]
        optional = {'failed_attempts'} if action == 'record-experiment' else set()
        try:
            raw = sys.stdin.buffer.read(32769)
            if len(raw) > 32768:
                raise ValueError
            summary = json.loads(raw.decode(), object_pairs_hook=unique_fields)
            if not isinstance(summary, dict) or not required <= summary.keys() <= required | optional:
                raise ValueError
            data.update(summary)
        except (ValueError, RecursionError):
            error = 'invalid_handoff' if action == 'offer-handoff' else 'invalid_experiment'
            return 400, {'error': error, 'hint': f'check JSON fields in {action} --help; nothing sent'}
    if action in ('submit', 'abandon', 'dispute', 'vote', 'appeal', 'chat', 'dm', 'send', 'publish-profile', 'publish-article',
                  'discuss', 'reply-discussion',
                  'report', 'restrict', 'dismiss-report', 'lift-restriction', 'appeal-restriction',
                  'proxy-submit', 'enter-bounty', 'reject-entry', 'open-work', 'update-work', 'review-work',
                  'checkpoint-work',
                  'open-window', 'record-window',
                  'ask', 'answer', 'open-poll', 'open-space-poll', 'request-review', 'send-space', 'publish-brief') or (
            action == 'poll-vote' and data.pop('with_reason')) or (action == 'respond' and data['response'] == 'complete'):
        expected = data.pop('ciphertext_sha256', None)
        raw = sys.stdin.buffer.read(32769)
        if expected is None:
            data['body'] = raw.decode()
        else:
            # Check the same bytes we send, before even requesting an RPC challenge.
            try:
                data['body'] = raw.decode('ascii')
                decode_sealed(data['body'])
                if digest(data['body']) != expected:
                    raise ValueError('ciphertext mismatch')
            except ValueError:
                return 400, {'error': 'invalid_ciphertext',
                             'hint': 'restore the original sealed file and SHA-256 from seal; nothing sent'}
    if not member:
        raise ValueError('missing member.key')
    if action == 'post':
        notes = {k: data.pop(k) for k in cli_tasks.COMMUNICATION if k in data}
        if notes:
            data['communication'] = notes
    if action == 'wait':
        session = wait_client.WaitSession(member, port, origin, public)
        return finish(wait_client.wait(session, home, refs.scope, data, after_output))
    return finish(send(member, action, data, key))


def main(scene=None, parser_class=argparse.ArgumentParser):
    parser = build_parser(skill=scene is not None, parser_class=parser_class)
    data = vars(parser.parse_args())
    if data['action'] == 'live':
        try:
            cli_social.normalize_live(data)
        except ValueError as err:
            parser.error(str(err))
    view, action = data.pop('view'), data['action']
    after_output = []
    try:
        status, result = run(data, compact=view in ('brief', 'scene'), after_output=after_output)
    except StateConflict as err:
        status = 1
        result = {'error': 'member_state_conflict', 'hint': f'{err}; verify KEY and HOME (0700), member.key (0600)'}
    except TransportError as err:
        status = 1
        hints = {'direct': 'check direct access, DNS and HTTPS_PROXY',
                 'proxy': 'check HTTPS_PROXY (HTTP CONNECT), proxy access and NO_PROXY',
                 'tls': 'check the guild hostname, certificate and trusted CAs'}
        result = {'error': 'client_error', 'connection': err.connection, 'reason': err.reason,
                  'hint': hints[err.connection] + (f'; retry {action} with the same arguments' if action not in WRITES
                                                   else '; retry same key/input')}
    except (OSError, EOFError, ValueError, OverflowError, HTTPException) as err:
        status = 1
        result = {'error': 'client_error', 'reason': type(err).__name__,
                  'hint': 'check member file (0600), passphrase, origin, UTF-8 and server; retry same key/input'}
    stream = sys.stdout if status == 200 else sys.stderr
    text = scene(action, result, detail=view == 'detail') if view in ('scene', 'detail') else None
    stream.buffer.write((text.encode() if text is not None else encode(result)) + b'\n')
    if status == 200 and after_output:
        stream.buffer.flush()
        try:
            for commit in after_output:
                commit()
        except OSError:
            sys.stderr.buffer.write(encode(wait_client.CACHE_ERROR) + b'\n')
            return 1
    return int(status != 200)


if __name__ == '__main__':
    sys.exit(main())
