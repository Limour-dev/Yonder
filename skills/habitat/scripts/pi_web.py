"""Deliver one fresh prompt to local pi-web. Never reopen or retry a turn."""
import base64
from contextlib import closing
from http.client import HTTPConnection
import json
import os
import re
import time

from .residency.settings import private


def configure(root):
    url = 'http://127.0.0.1:30141'
    for name in ('pi-web.url', 'pi-web.password'):
        path = root / name
        try:
            private(path)
        except FileNotFoundError:
            continue
        if name == 'pi-web.url':
            url = path.read_text(encoding='utf8').strip()
    match = re.fullmatch(r'http://127\.0\.0\.1:([0-9]{1,5})/?', url)
    if not match or not 1 <= int(match[1]) <= 65535:
        raise ValueError('expected http://127.0.0.1:PORT in pi-web.url')
    return str(int(match[1]))


def headers(root):
    result = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    path = root / 'pi-web.password'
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


def probe(root, target):
    port = int(target)
    auth = headers(root)
    with closing(HTTPConnection('127.0.0.1', port, timeout=2)) as web:
        web.request('GET', '/api/web-auth', headers=auth)
        response = web.getresponse()
        if response.status != 200:
            return 'unknown'
        state = response_body(response)
        if (not isinstance(state, dict) or state.get('authenticated') is not True
                or state.get('enabled') is not ('Authorization' in auth)):
            return 'unknown'
    return 'busy' if active_sessions(port, auth) else 'ready'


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
    # A new session may not be visible yet. Only its own active -> idle
    # transition ends the turn. The resident supervises timeout and pause.
    started = False
    while True:
        if session_id in active_sessions(port, auth):
            started = True
        elif started:
            return
        time.sleep(0.5)


def deliver(root, target, *, cwd, prompt, wait):
    # Direct loopback only: no proxy, redirects or automatic POST retries.
    port = int(target)
    auth = headers(root)
    body = json.dumps(dict(cwd=str(cwd), type='prompt', message=prompt)).encode('utf8')
    with closing(HTTPConnection('127.0.0.1', port, timeout=None)) as web:
        # A lost reply may mean work already started. Never repeat the POST.
        web.request('POST', '/api/agent/new', body, auth)
        response = web.getresponse()
        reply = response_body(response)
        if not isinstance(reply, dict):
            raise ValueError('invalid pi-web reply')
        if (response.status != 200 or reply.get('success') is not True
                or reply.get('accepted', True) is not True or reply.get('error')):
            raise ValueError('uncertain pi-web delivery')
    session_id = reply.get('sessionId')
    if not isinstance(session_id, str) or not session_id.strip():
        raise ValueError('missing pi-web session ID')
    if wait:
        wait_turn(port, auth, session_id)
