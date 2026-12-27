"""Dedicated loopback pi-web instance. No proxy, redirect or POST retry."""
import base64
from contextlib import closing
from http.client import HTTPConnection
import json
import os
from pathlib import Path
import re
import time
from urllib.parse import quote

from . import THINKING_LEVELS, Session, session_id
from ..residency.settings import private


def unique_fields(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError('duplicate response field')
    return obj


def checked_id(value):
    # Never let an existing-session request address a static route or path segment.
    if session_id(value) in ('.', '..', 'new', 'debug', 'running') or '/' in value or '\\' in value:
        raise ValueError('invalid pi-web session ID')
    return value


def enabled_models(enabled, visible):
    """Intersect explicit grants with the picker for this cwd. Never echo raw settings or errors."""
    if enabled.get('modelError') or visible.get('modelError') or visible.get('missingCwd'):
        raise ValueError('cannot confirm model scope')
    picker = {(m['provider'], m['id']): m for m in visible['modelList']}
    levels = visible.get('thinkingLevels', {})
    default = visible.get('defaultModel')
    result = []
    for group in enabled['providers']:
        provider = group['id']
        for row in group['models']:
            if row['enabled'] is not True:
                continue
            mid = row['id']
            if not all(isinstance(v, str) and v.isprintable() and v.strip() == v and v for v in (provider, mid)):
                raise ValueError('invalid model identifier')
            item = picker.get((provider, mid))
            if item is None:
                raise ValueError('inconsistent model scope')
            model = dict(provider=provider, id=mid)
            if isinstance(row.get('name'), str):
                model['name'] = row['name']
            window = row.get('contextWindow')
            if type(window) is int and window > 0:
                model['contextWindow'] = window
            if isinstance(item.get('input'), list):
                model['input'] = [kind for kind in item['input'] if kind in ('text', 'image')]
            supported = levels.get(f'{provider}:{mid}')
            if isinstance(supported, list):
                model['thinkingLevels'] = [level for level in THINKING_LEVELS if level in supported]
            if 'thinkingPin' in row:
                if row['thinkingPin'] not in THINKING_LEVELS:
                    raise ValueError('unknown thinking pin')
                model['thinkingPin'] = row['thinkingPin']
            if default and (provider, mid) == (default['provider'], default['modelId']):
                model['default'] = True
                if visible.get('defaultThinkingLevel') in THINKING_LEVELS:
                    model['defaultThinkingLevel'] = visible['defaultThinkingLevel']
            result.append(model)
    if len(result) != enabled['enabledTotal']:
        raise ValueError('inconsistent enabled models')
    return dict(models=result, scopeWarning=bool(enabled.get('stalePatterns') or visible.get('modelScopeWarnings')))


class PiWeb:
    def __init__(self, config_dir):
        url = 'http://127.0.0.1:30141'
        self.password = config_dir / 'pi-web.password'
        for path in (config_dir / 'pi-web.url', self.password):
            try:
                private(path)
            except FileNotFoundError:
                continue
            if path != self.password:
                url = path.read_text(encoding='utf8').strip()
        match = re.fullmatch(r'http://127\.0\.0\.1:([0-9]{1,5})/?', url)
        if not match or not 1 <= int(match[1]) <= 65535:
            raise ValueError('expected http://127.0.0.1:PORT in pi-web.url')
        self.target = str(int(match[1]))
        self.auth = {'Accept': 'application/json', 'Content-Type': 'application/json'}

    @staticmethod
    def tool_session():
        return os.getenv('PI_SESSION_ID')

    def _request(self, path, payload=None, *, limit=65536):
        body = None if payload is None else json.dumps(payload).encode('utf8')
        with closing(HTTPConnection('127.0.0.1', int(self.target), timeout=2 if body is None else 30)) as web:
            web.request('GET' if body is None else 'POST', path, body, self.auth)
            response = web.getresponse()
            expected = response.length
            raw = response.read(limit + 1)
            if response.status != 200 or len(raw) > limit or (expected is not None and len(raw) != expected):
                raise ValueError('invalid pi-web response')
        reply = json.loads(raw.decode('utf8'), object_pairs_hook=unique_fields)
        if not isinstance(reply, dict) or reply.get('success', True) is not True or reply.get('error'):
            raise ValueError('invalid pi-web reply')
        if body is not None and (reply.get('success') is not True or reply.get('accepted', True) is not True):
            raise ValueError('uncertain pi-web delivery')
        return reply

    def probe(self):
        try:
            with open(self.password, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
                password = stream.read().rstrip(b'\r\n')
        except FileNotFoundError:
            self.auth.pop('Authorization', None)
        else:
            self.auth['Authorization'] = 'Basic ' + base64.b64encode(b'pi:' + password).decode('ascii')
        state = self._request('/api/web-auth')
        if state.get('authenticated') is not True or state.get('enabled') is not ('Authorization' in self.auth):
            return 'unknown'
        return 'ready'

    def discover_models(self, cwd):
        query = '?cwd=' + quote(str(cwd), safe='')
        enabled = self._request('/api/models/enabled' + query, limit=16 * 1024 * 1024)
        visible = self._request('/api/models' + query, limit=16 * 1024 * 1024)
        return enabled_models(enabled, visible)

    def _activity(self):
        state = self._request('/api/agent/running')
        active = {}
        for field, status in (('subagentsActiveSessionIds', 'subagents'), ('runningSessionIds', 'running'),
                              ('awaitingInputSessionIds', 'awaiting_input')):
            ids = state.get(field)
            if not isinstance(ids, list):
                raise ValueError('invalid pi-web session list')
            for value in ids:
                active[session_id(value)] = status
        return active

    def list_sessions(self):
        rows = self._request('/api/sessions?summary=1', limit=16 * 1024 * 1024).get('sessions')
        if not isinstance(rows, list):
            raise ValueError('invalid pi-web session list')
        active = self._activity()
        result = {}
        for row in rows:
            if not isinstance(row, dict):
                raise ValueError('invalid pi-web session')
            sid = checked_id(row.get('id'))
            cwd, title, modified = row.get('cwd'), row.get('name'), row.get('modified')
            if (sid in result or not isinstance(cwd, str) or not Path(cwd).is_absolute()
                    or any(v is not None and not isinstance(v, str) for v in (title, modified))):
                raise ValueError('invalid pi-web metadata')
            # Never expose firstMessage, transcript, session file or subagent instructions.
            result[sid] = Session(sid, cwd, active.get(sid, 'idle'), title, modified)
        return list(result.values())

    def get_session(self, session_id):
        checked_id(session_id)
        for item in self.list_sessions():
            if item.id == session_id:
                return item
        raise ValueError('session not found')

    def create(self, cwd, message, *, model=None):
        payload = dict(cwd=str(cwd), type='prompt', message=message)
        if model is not None:
            payload.update(provider=model.provider, modelId=model.id)
            if model.thinking is not None:
                payload['thinkingLevel'] = model.thinking
        reply = self._request('/api/agent/new', payload)
        if model is not None and (reply.get('model') != {'provider': model.provider, 'modelId': model.id}
                                  or model.thinking is not None and reply.get('thinkingLevel') != model.thinking):
            raise ValueError('pi-web did not confirm the selected model')
        return checked_id(reply.get('sessionId'))

    def _send(self, sid, mode, message):
        path = '/api/agent/' + quote(checked_id(sid), safe='')
        reply = self._request(path, dict(type=mode, message=message))
        data = reply.get('data')
        if reply.get('sessionId', sid) != sid:
            raise ValueError('unexpected pi-web session')
        if isinstance(data, dict) and (data.get('accepted', True) is not True or data.get('success', True) is not True
                                       or data.get('error') or data.get('sessionId', sid) != sid):
            raise ValueError('uncertain pi-web delivery')

    def prompt(self, session_id, message):
        self._send(session_id, 'prompt', message)

    def steer(self, session_id, message):
        self._send(session_id, 'steer', message)

    def follow_up(self, session_id, message):
        self._send(session_id, 'follow_up', message)

    def wait(self, session_id):
        # Only this session's active -> idle transition counts, including subagents.
        started = False
        deadline = time.monotonic() + 10
        while True:
            if session_id in self._activity():
                started = True
            elif started:
                return
            elif time.monotonic() >= deadline:
                # A short turn may have ended between polls. Never infer success or retry.
                raise ValueError('pi-web activity not observed')
            time.sleep(0.5)
