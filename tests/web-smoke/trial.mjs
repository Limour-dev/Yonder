import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {once} from 'node:events';
import {createServer} from 'node:net';
import {fileURLToPath} from 'node:url';
import {setTimeout as wait} from 'node:timers/promises';

// A developer's portable file must never override the isolated trial homes.
delete process.env.YONDER_KEY;

export async function until(condition) {
  for (let i = 0; i < 100; i++) {
    const result = await condition();
    if (result) return result;
    await wait(50);
  }
  throw Error(`Timed out: ${condition}`);
}

async function bidi(call) {
  await call('session.new', {capabilities: {}});
  const {context} = await call('browsingContext.create', {type: 'tab'});
  async function evaluate(expression) {
    const reply = await call('script.evaluate', {target: {context}, expression, awaitPromise: true});
    if (reply.type === 'exception') throw Error(reply.exceptionDetails.text);
    return reply.result;
  }
  return {
    evaluate,
    navigate: url => call('browsingContext.navigate', {context, url, wait: 'complete'}),
    viewport: width => call('browsingContext.setViewport', {context, viewport: {width, height: 760}}),
    async upload(id, file) {
      const {sharedId} = await evaluate(`q('${id}')`);
      await call('input.setFiles', {context, element: {sharedId}, files: [file]});
    },
  };
}

// Chrome advertises the browser endpoint first; attach to its fresh blank page only.
async function chromePage(endpoint) {
  return until(async () => {
    const response = await fetch(endpoint.replace('ws:', 'http:') + '/json/list');
    const pages = await response.json();
    return pages.find(p => p.type === 'page' && p.url === 'about:blank')?.webSocketDebuggerUrl;
  });
}

async function devTools(call, socket) {
  await call('Page.enable', {});
  // Logout also triggers a reload. Do not mistake its late load for our next login.
  await call('Page.setLifecycleEventsEnabled', {enabled: true});
  const loaded = new Set();
  socket.addEventListener('message', event => {
    const {method, params} = JSON.parse(event.data);
    if (method === 'Page.lifecycleEvent' && params.name === 'load') loaded.add(params.loaderId);
  });
  async function evaluate(expression) {
    const {result, exceptionDetails} = await call('Runtime.evaluate', {expression, awaitPromise: true});
    if (exceptionDetails) throw Error(exceptionDetails.exception?.description ?? exceptionDetails.text);
    return result;
  }
  return {
    evaluate,
    async navigate(url) {
      const {loaderId, errorText} = await call('Page.navigate', {url});
      if (errorText) throw Error(errorText);
      await until(() => loaded.has(loaderId));
    },
    async upload(id, file) {
      const {objectId} = await evaluate(`q('${id}')`);
      await call('DOM.setFileInputFiles', {objectId, files: [file]});
    },
  };
}

// Each client uses a fresh browser profile, even when sharing a trial guild.
async function browser(t, home, engine) {
  mkdirSync(`${home}/profile`);
  mkdirSync(`${home}/Downloads`);
  assert.ok(['chrome', 'firefox'].includes(engine), `Unsupported browser: ${engine}`);
  const chrome = engine === 'chrome';
  const args = chrome
    ? [`--user-data-dir=${home}/profile`, '--no-first-run', '--disable-background-networking', '--remote-debugging-port=0']
    : ['--no-remote', '--profile', `${home}/profile`, '--remote-debugging-port', '0'];
  const child = spawn(chrome ? 'google-chrome' : 'firefox', ['--headless', ...args, 'about:blank'],
    {env: {...process.env, HOME: home, XDG_CONFIG_HOME: home}});
  t.after(async () => {
    if (child.pid && child.kill()) await once(child, 'exit');
  });
  const endpoint = await new Promise((resolve, reject) => {
    child.on('error', reject);
    child.on('exit', (code, signal) => reject(Error(`${engine} stopped (${signal ?? code})`)));
    const timer = setTimeout(() => reject(Error(`${engine} did not start`)), 10000);
    timer.unref();
    for (const stream of [child.stdout, child.stderr]) {
      stream.on('data', line => {
        const match = line.toString().match(/ws:\/\/127.0.0.1:\d+/);
        if (match) {
          clearTimeout(timer);
          resolve(match[0]);
        }
      });
    }
  });
  const socket = new WebSocket(chrome ? await chromePage(endpoint) : endpoint + '/session');
  t.after(() => socket.close());
  await once(socket, 'open', {signal: AbortSignal.timeout(10000)});
  let id = 0;
  async function call(method, params) {
    const signal = AbortSignal.timeout(15000);
    const request = ++id;
    socket.send(JSON.stringify({id: request, method, params}));
    for (;;) {
      const [message] = await once(socket, 'message', {signal});
      const reply = JSON.parse(message.data);
      if (reply.id !== request) continue;
      if (reply.error) throw Error(reply.error.message ?? reply.message);
      return reply.result;
    }
  }
  const {evaluate, navigate, upload, viewport} = chrome ? await devTools(call, socket) : await bidi(call);
  const value = async expr => (await evaluate(expr)).value;
  return {
    async open(url) {
      await navigate(url);
      await evaluate(`window.confirm = () => true; window.q = id => document.getElementById(id)`);
      await evaluate(`window.visible = id => q(id).checkVisibility()`);
    },
    upload,
    viewport,
    async click(selector) {
      await evaluate(`(() => {
        const button = document.querySelector('${selector}');
        const links = button.closest('.navLinks');
        if (links?.hidden) document.querySelector('[aria-controls="' + links.id + '"]').click();
        button.click();
      })()`);
      await until(() => value(`!document.querySelector('main').hasAttribute('aria-busy')`));
    },
    async check(expr) { assert.ok(await value(expr), expr); },
    evaluate,
    async download(suffix, previous) {
      // Firefox may briefly expose a random *.key before renaming it to member(1).key.
      const name = await until(() => readdirSync(`${home}/Downloads`).find(n =>
        n.endsWith(suffix) && (suffix !== '.key' || n.startsWith('member')) && `${home}/Downloads/${n}` !== previous));
      const file = `${home}/Downloads/${name}`;
      // Firefox may create an empty placeholder before completing the download.
      await until(() => readFileSync(file, 'utf8').endsWith('\n'));
      chmodSync(file, 0o600);
      return file;
    },
  };
}

export async function trial(t, policy = [], engines = ['firefox']) {
  const root = mkdtempSync('/tmp/yonder-test-');
  const guild = `${root}/guild`;
  execFileSync('python3', ['-m', 'yonder.server', 'init', guild, '--grant', '1000', ...policy]);
  let server, nginx, api, url;
  async function start(...args) {
    server = spawn('python3', ['-m', 'yonder.server', 'serve', guild, '--port', '0', ...args]);
    const [out] = await Promise.race([
      once(server.stdout, 'data'),
      once(server, 'exit').then(([code]) => { throw Error(`Test server exited before listening (${code})`); }),
    ]);
    api = out.toString().trim().split(' ').pop();
    // Exercise the actual static routes, response headers and proxy in isolation.
    const socket = createServer().listen(0, '127.0.0.1');
    await once(socket, 'listening');
    const port = socket.address().port;
    socket.close();
    url = `http://127.0.0.1:${port}/`;
    const site = readFileSync(new URL('../../deploy/nginx.conf', import.meta.url), 'utf8')
      .replace('127.0.0.1:8080', `127.0.0.1:${port}`)
      .replace('http://127.0.0.1:8787', api)
      .replace('/srv/yonder/web', JSON.stringify(fileURLToPath(new URL('../../web', import.meta.url))));
    writeFileSync(`${root}/nginx.conf`, `daemon off; master_process off; pid nginx.pid; error_log stderr;
      events {} http {
        types { text/html html; text/css css; text/javascript js; image/svg+xml svg; }
        client_body_temp_path bodies; proxy_temp_path proxy; fastcgi_temp_path fastcgi;
        uwsgi_temp_path uwsgi; scgi_temp_path scgi;
        ${site}
      }`);
    nginx = spawn('nginx', ['-e', 'stderr', '-p', root, '-c', 'nginx.conf'], {stdio: 'inherit'});
    await once(nginx, 'spawn');
    await until(async () => {
      assert.equal(nginx.exitCode, null, 'nginx exited before listening');
      return fetch(url, {method: 'HEAD'}).then(r => r.ok, () => false);
    });
  }
  async function stop() {
    if (nginx?.kill()) await once(nginx, 'exit');
    if (server.kill()) await once(server, 'exit');
  }
  t.after(stop);
  await start();
  const cli = (args, input = '', who = 'B') => JSON.parse(execFileSync('python3', ['-m', 'skills.yonder.scripts.yonder',
    '--port', new URL(api).port, '--home', `${root}/${who}`, ...args], {input, timeout: 10000}));
  const clients = [];
  try {
    for (const engine of engines) {
      const ui = await browser(t, mkdtempSync(`${root}/${engine}-`), engine);
      const open = (path = '') => ui.open(url + path);
      async function login(who) {
        await open();
        await ui.click('#returning summary');
        await ui.upload('key', `${root}/${who}/member.key`);
        await ui.click('#enter');
      }
      clients.push({...ui, open, login});
    }
  } finally {
    t.after(async () => {
      rmSync(root, {recursive: true, force: true, maxRetries: 3});
    });
  }
  return {...clients[0], clients, root, guild, cli, start, stop};
}
