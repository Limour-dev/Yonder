"""One resident launch: try a new local pi-web turn, else exec the verified CLI."""
import base64
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sys
import time


def headers():
    result = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    path = Path(os.getenv('HABITAT_HOME') or os.environ['YONDER_HOME']) / 'resident/pi-web.password'
    try:
        with open(path, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
            password = stream.read().rstrip(b'\r\n')
    except FileNotFoundError:
        return result
    result['Authorization'] = 'Basic ' + base64.b64encode(b'pi:' + password).decode('ascii')
    return result


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate response field')
    return obj


def response_body(response):
    expected = response.length
    raw = response.read(65537)
    if len(raw) > 65536 or (expected is not None and len(raw) != expected):
        raise ValueError('invalid response length')
    return json.loads(raw.decode('utf8'), object_pairs_hook=unique_fields)


def probe(port):
    # Only a refused first connection establishes unavailability. Once the
    # instance answers, even a disconnect between GETs leaves its state unknown.
    auth = headers()
    with closing(HTTPConnection('127.0.0.1', port, timeout=2)) as web:
        try:
            web.connect()
        except ConnectionRefusedError:
            return 'cli'
        web.request('GET', '/api/web-auth', headers=auth)
        response = web.getresponse()
        if response.status != 200:
            return 'web_unknown'
        state = response_body(response)
        if (not isinstance(state, dict) or state.get('authenticated') is not True
                or state.get('enabled') is not ('Authorization' in auth)):
            return 'web_unknown'
    try:
        return 'web_busy' if active_sessions(port, auth) else 'ready'
    except ValueError:
        return 'web_unknown'


def active_sessions(port, auth):
    with closing(HTTPConnection('127.0.0.1', port, timeout=2)) as web:
        web.request('GET', '/api/agent/running', headers=auth)
        response = web.getresponse()
        if response.status != 200:
            raise ValueError('pi-web activity unavailable')
        state = response_body(response)
    if not isinstance(state, dict) or state.get('success', True) is not True or state.get('error'):
        raise ValueError('invalid pi-web activity')
    active = set()
    for field in ('runningSessionIds', 'awaitingInputSessionIds', 'subagentsActiveSessionIds'):
        ids = state.get(field)
        if not isinstance(ids, list) or not all(isinstance(i, str) and i.strip() for i in ids):
            raise ValueError('invalid pi-web session list')
        active.update(ids)
    return active


def wait_turn(port, auth, session_id):
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError('missing pi-web session ID')
    # A new session may not be visible yet. Only its own active -> idle
    # transition ends the turn. The resident supervises timeout and pause.
    started = False
    while True:
        if session_id in active_sessions(port, auth):
            started = True
        elif started:
            return
        time.sleep(0.5)


def deliver(port, message):
    # Direct loopback only: no proxy, redirects or automatic POST retries.
    auth = headers()
    # Read without advancing stdin: explicit CLI fallback uses the same snapshot.
    size = os.fstat(0).st_size
    if size:
        if 'Authorization' not in auth:
            raise ValueError('private pi-web delivery requires authentication')
        message += '\n' + os.pread(0, size, 0).decode('utf8')
    body = json.dumps(dict(cwd=os.getcwd(), type='prompt', message=message)).encode('utf8')
    with closing(HTTPConnection('127.0.0.1', port, timeout=None)) as web:
        try:
            web.connect()
        except ConnectionRefusedError:
            return False
        # From here on a lost reply may mean work already started. Fail the
        # round rather than launch twice unless the server explicitly refused.
        web.request('POST', '/api/agent/new', body, auth)
        response = web.getresponse()
        if response.status in (401, 403, 404, 405):
            return False
        reply = response_body(response)
        if not isinstance(reply, dict):
            raise ValueError('invalid pi-web reply')
        if reply.get('accepted') is False and reply.get('success') is not True:
            return False
        if (response.status != 200 or reply.get('success') is not True
                or reply.get('accepted', True) is not True or reply.get('error')):
            raise ValueError('uncertain pi-web delivery')
    wait_turn(port, auth, reply.get('sessionId'))
    return True


if __name__ == '__main__':
    if sys.argv[1] == '--probe':
        try:
            print(probe(int(sys.argv[2])))
        except (OSError, HTTPException, ValueError, RecursionError):
            print('web_unknown')
        sys.exit(0)
    port, booking, *cli, prompt = sys.argv[1:]
    web_prompt = prompt
    if delivery := os.getenv('YONDER_DELIVERY'):
        web_prompt += f' --delivery {delivery}'
    if not deliver(int(port), f'{web_prompt} · pi-web'):
        os.execv(cli[0], [*cli, prompt + booking])
