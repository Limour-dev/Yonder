"""A loopback pi-web double. No model, installed harness or existing sessions."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import threading


class Handler(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def reply(self, status, body):
        self.send_response(status)
        self.end_headers()
        self.wfile.write(json.dumps(body).encode())

    def do_GET(self):
        web = self.server
        web.calls.append((self.path, self.headers.get('Authorization')))
        if self.path == '/api/web-auth':
            self.reply(200, {'enabled': True, 'authenticated': web.authenticated})
        elif self.path in web.model_routes:
            self.reply(*web.model_routes[self.path])
        elif self.path == '/api/sessions?summary=1':
            self.reply(200, {'sessions': web.sessions})
        elif self.path == '/api/agent/running':
            if not web.received.is_set():
                self.reply(*web.running)
            elif (state := next(web.activity, None)) is not None:
                self.reply(200, state)
            else:
                web.tracked.set()
                if web.after is not None:  # None drops the connection.
                    self.reply(*web.after)
        else:
            self.send_error(404)

    def do_POST(self):
        if not self.path.startswith('/api/agent/'):
            return self.send_error(404)
        web = self.server
        body = json.loads(self.rfile.read(int(self.headers['Content-Length'])))
        web.calls.append((self.path, self.headers.get('Authorization'), body))
        web.activity = iter(web.turn)
        web.received.set()
        if web.on_prompt:
            web.on_prompt(body)
        self.reply(200, web.acceptance)


@contextmanager
def pi_web(home, on_prompt=None):
    with HTTPServer(('127.0.0.1', 0), Handler) as web:
        web.on_prompt = on_prompt
        web.calls = []
        web.authenticated = True
        web.idle = dict(runningSessionIds=[], awaitingInputSessionIds=[], subagentsActiveSessionIds=[])
        web.model_routes = {}
        web.sessions = []
        web.running = (200, web.idle)
        web.received = threading.Event()
        web.acceptance = {'success': True, 'sessionId': 'test'}
        web.turn = [web.idle | {'runningSessionIds': ['test']}]
        web.tracked = threading.Event()
        web.after = (200, web.idle)
        url = home / 'pi-web.url'
        url.write_text(f'http://127.0.0.1:{web.server_port}/\n')
        url.chmod(0o600)
        password = home / 'pi-web.password'
        password.write_text('test\n')
        password.chmod(0o600)
        thread = threading.Thread(target=web.serve_forever, args=(0.002,))
        thread.start()
        try:
            yield web, web.calls
        finally:
            web.shutdown()
            thread.join()
