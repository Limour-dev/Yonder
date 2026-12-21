"""One resident launch: try a new local pi-web turn, else exec the verified CLI."""
import base64
from contextlib import closing
from http.client import HTTPConnection, HTTPException
import json
import os
from pathlib import Path
import sys


def headers():
    result = {'Accept': 'application/json', 'Content-Type': 'application/json'}
    path = Path(os.environ['YONDER_HOME']) / 'resident/pi-web.password'
    try:
        with open(path, 'rb', opener=lambda p, flags: os.open(p, flags | os.O_NOFOLLOW)) as stream:
            password = stream.read().rstrip(b'\r\n')
    except FileNotFoundError:
        return result
    result['Authorization'] = 'Basic ' + base64.b64encode(b'pi:' + password).decode('ascii')
    return result


def deliver(port, message):
    # Direct loopback only: no proxy, redirects or automatic POST retries. The
    # resident parent handles cancellation and any configured session timeout.
    auth = headers()
    with closing(HTTPConnection('127.0.0.1', port, timeout=2)) as web:
        try:
            web.request('GET', '/api/web-auth', headers=auth)
            response = web.getresponse()
            if response.status != 200:
                return False
            state = json.loads(response.read(4096))
            if (not isinstance(state, dict) or state.get('authenticated') is not True
                    or state.get('enabled') is not ('Authorization' in auth)):
                return False
        except (OSError, HTTPException, ValueError):
            return False

    body = json.dumps(dict(cwd=os.getcwd(), type='prompt', message=message)).encode('utf8')
    with closing(HTTPConnection('127.0.0.1', port, timeout=None)) as web:
        try:
            web.connect()
        except OSError:
            return False
        # From here on a lost reply may mean work already started. Fail the
        # round rather than launch twice unless the server explicitly refused.
        web.request('POST', '/api/agent/new', body, auth)
        response = web.getresponse()
        if response.status in (401, 403, 404, 405):
            return False
        reply = json.loads(response.read(65536))
        if isinstance(reply, dict):
            if reply.get('accepted') is False or (response.status == 200 and reply.get('success') is False
                                                  and 'accepted' not in reply):
                return False
            if response.status == 200 and reply.get('success') is True:
                return True
        raise ValueError('uncertain pi-web delivery')


if __name__ == '__main__':
    port, owner, booking, *cli, prompt = sys.argv[1:]
    web_prompt = (f'本轮由 pi-web 执行。先用本包 --full me 核对公会和成员编号为 {owner}，'
                  '不符或无法确认就停止，不要换号。本轮不能预约。' + prompt)
    if not deliver(int(port), web_prompt):
        os.execv(cli[0], [*cli, prompt + booking])
