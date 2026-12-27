"""Local host queries and one-shot perception receipts. Private JSON goes over pipes, never in argv."""
from contextlib import closing
from pathlib import Path
from time import monotonic

from .client import cli_objects, wait_client
from .client.__main__ import run
from .client.addresses import address_scope, origin_of
from .client.brief import References
from .client.client_paths import MemberPaths, private_scope
from .client.client_rpc import connection, send
from .client.common import valid_id
from .client.guilds import Roll
from .client.transport import TransportError
from .entry import binding
from .scene import briefing, triggers


class Baseline(Exception):
    """Return new positions to the host for durable storage before parking."""


class Positions:
    def __init__(self, previous):
        self.previous = previous
        self.updates = {}
        self.starting = True

    def save(self, updates):
        self.updates = updates
        if self.starting:
            raise Baseline


def doorstep(request, paths, reply, scope):
    """A signal is not a membership. Link only originals this home's own entry can address."""
    root = Path(request['resident_home'])
    if paths.home.parent != root / 'yonder/guilds' or request['owner'] != f"{reply['guild_id']}:{reply['member_id']}":
        return None
    state = binding(root / 'bin/yonder', resident=True)['resident']
    pair = origin_of(reply)
    registered, expected = Roll(state).registration(pair)
    if registered.key != paths.key or expected != reply['member_id']:
        return None
    # Only typed addresses cross into the greeting. No text, cursors or raw IDs, even on failure.
    fields = {'public': ('message_id',), 'discussion': ('post_id',), 'space': ('space_id', 'message_id'),
              'dm': ('room_id', 'message_id'), 'group': ('room_id', 'message_id')}
    events = []
    for event in reply['events']:
        ids = {key: event[key] for key in fields[event['kind']]}
        if not all(map(valid_id, ids.values())):
            return None
        events.append(dict(kind=event['kind'], **ids))
    with address_scope(state):
        envelope = References(pair).shorten(dict(guild_id=reply['guild_id'], events=events))
    if 'warning' in envelope:
        return None
    cli_objects.observe(paths.home, scope, 'wait', events, None, 'scene')
    return '\n'.join([f"公会 {envelope['guild_id']}", *triggers(envelope['events'])])


def poll(request, home, port):
    paths = MemberPaths.select(home, None)
    member = paths.load()
    if member is None:
        raise ValueError('missing member')
    status, resolved = connection(paths, member.connection, port)
    if status != 200:
        raise ValueError('check connection')
    port, origin, public, endpoint = resolved
    if request['action'] in ('hear', 'heard'):
        action = request['action']
        fields = ('rooms',) if action == 'hear' else ('ticket', 'outcome')
        status, reply = send(port, origin, public, member, action, {k: request[k] for k in fields}, '')
        if (status != 200 or request['owner'] != f"{reply['guild_id']}:{reply['member_id']}"
                or request['node'] != reply['node_id']):
            raise ValueError('changed listener identity')
        if reply['outcome'] != 'offer':
            return {}
        speech = reply['speech']
        if speech['room_id'] not in request['rooms'] or not valid_id(speech['sender']):
            raise ValueError('unexpected speech')
        root = request.get('resident_home')
        state = binding(Path(root) / 'bin/yonder', resident=True)['resident'] if root else None
        pair = origin_of(reply)
        if state:
            registered, expected = Roll(state).registration(pair)
            if registered.key != paths.key or expected != reply['member_id']:
                raise ValueError('changed registration')
        with address_scope(state):
            envelope = References(pair).shorten(dict(speech, guild_id=reply['guild_id']))
        if 'warning' in envelope:
            raise ValueError('unavailable address book')
        return dict(ticket=reply['ticket'], speech=envelope)
    cache = Positions(request['previous'])
    delivery = request.get('delivery')
    if delivery is not None and (not isinstance(delivery, dict) or delivery.keys() - {
            'context_guild_id', 'context_member_id', 'context_room_id'}):
        raise ValueError('invalid delivery fields')
    commits = []
    with closing(wait_client.WaitSession(member, port, origin, public)) as session:
        try:
            status, reply = wait_client.resume(session, cache, request['sources'], False,
                                               monotonic() + request['seconds'], commits,
                                               latest_incoming=True, delivery=delivery)
        except Baseline:
            return {'baseline': cache.updates}
        except wait_client.Damaged:
            return {'status': 409, 'error': 'damaged_positions'}
        except TransportError as exc:
            if exc.connection == 'tls' and not exc.transient:
                raise
            return {'status': 503}
        except (KeyError, ValueError, TypeError, RecursionError):
            return {'status': 502}
    if status != 200:
        return {'status': status, 'error': reply.get('error')}
    cache.starting = False
    for commit in commits:
        commit()
    events = reply['events']
    result = dict(status=status, updates=cache.updates, events=events, node_id=reply['node_id'],
                  initialized=bool(reply.get('initialized')))
    if events and all(e['kind'] in ('dm', 'group') and wait_client.active_reader(paths.home, e['room_id'])
                      for e in events):
        result['reading'] = True
    elif events and delivery is not None:
        result.update(References(origin_of(reply)).shorten({
            'notices': events, 'chat': reply['chat'], 'context': reply.get('context')}))
    elif events and request.get('resident_home'):
        try:
            result['notice'] = doorstep(request, paths, reply, private_scope(member, endpoint))
        except (OSError, ValueError, KeyError):
            pass  # A missing entry or unavailable address book must not silence an ordinary signal.
    return result


def query(request, home, port=None):
    action = request['action']
    if action == 'briefing':
        data, latest = request['data'], request['latest']
        pair = origin_of(data)
        if not pair:
            raise ValueError('missing briefing origin')
        overview = data | latest if 'work' in latest else data.copy()
        overview['guild_id'] = References(pair).shorten({'guild_id': data['guild_id']})['guild_id']
        if not overview['guild_id'].startswith('⟬'):
            raise ValueError('unavailable address book')
        lines = briefing(overview, data['private_memory'], latest['chat'],
                         latest.get('context'), latest.get('notices', ()))
        return '\n'.join(lines) + '\n'
    if action in ('poll', 'hear', 'heard'):
        return poll(request, home, port)
    if action not in ('me', 'attention', 'wake'):
        raise ValueError('unknown host query')
    args = dict(action=action, port=port, home=home)
    status, result = run(args, view='resident')
    if status != 200:
        raise ValueError('host query failed')
    if action == 'attention':
        keys = ('dm_unread', 'dm_state', 'outstanding_promises')
        return {k: result[k] for k in keys if k in result}
    keys = ['node_id', 'guild_id', 'member_id']
    if action == 'wake':
        keys.extend(('private_memory', 'outstanding_promises', 'pending_poll_count', 'pending_space_count',
                     'collaboration', 'context'))
    fields = {k: result[k] for k in keys if k in result}
    if 'chat' in result:
        fields['chat'] = {k: result['chat'][k] for k in ('unread', 'dm_state', 'discussion_unread', 'revision_unread')
                          if k in result['chat']}
    return fields
