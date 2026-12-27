"""Read-only local host queries. Private JSON goes over pipes, never in argv."""
from contextlib import closing
import os
from time import monotonic

from .client import wait_client
from .client.__main__ import run
from .client.addresses import origin_of
from .client.brief import References
from .client.client_paths import MemberPaths
from .client.client_rpc import connection
from .client.transport import TransportError
from .scene import briefing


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


def poll(request, port):
    paths = MemberPaths.select(os.environ['YONDER_HOME'], None)
    member = paths.load()
    if member is None:
        raise ValueError('missing member')
    status, resolved = connection(paths, member.connection, port)
    if status != 200:
        raise ValueError('check connection')
    port, origin, public, _ = resolved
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
    return result


def query(request):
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
    port = int(os.environ['YONDER_PORT']) if 'YONDER_PORT' in os.environ else None
    if action == 'poll':
        return poll(request, port)
    if action not in ('me', 'attention', 'wake'):
        raise ValueError('unknown host query')
    args = dict(action=action, port=port)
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
