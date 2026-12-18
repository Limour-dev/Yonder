import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync} from 'node:fs';
import {once} from 'node:events';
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

// Firefox WebDriver BiDi, with a fresh profile and download directory per test.
async function browser(t, home) {
  mkdirSync(`${home}/profile`);
  mkdirSync(`${home}/Downloads`);
  const firefox = spawn('firefox', ['--headless', '--no-remote', '--profile', `${home}/profile`,
    '--remote-debugging-port', '0', 'about:blank'],
    {env: {...process.env, HOME: home, XDG_CONFIG_HOME: home}});
  t.after(async () => {
    if (firefox.pid && firefox.kill()) await once(firefox, 'exit');
  });
  const endpoint = await new Promise((resolve, reject) => {
    firefox.on('error', reject);
    firefox.on('exit', () => reject(Error('Firefox stopped')));
    for (const stream of [firefox.stdout, firefox.stderr]) {
      stream.on('data', line => {
        const match = line.toString().match(/ws:\/\/127.0.0.1:\d+/);
        if (match) resolve(match[0]);
      });
    }
  });
  const socket = new WebSocket(endpoint + '/session');
  t.after(() => socket.close());
  await once(socket, 'open');
  let id = 0;
  async function call(method, params) {
    socket.send(JSON.stringify({id: ++id, method, params}));
    for (;;) {
      const [message] = await once(socket, 'message');
      const reply = JSON.parse(message.data);
      if (reply.id !== id) continue;
      if (reply.error) throw Error(reply.message);
      return reply.result;
    }
  }
  await call('session.new', {capabilities: {}});
  const {context} = await call('browsingContext.create', {type: 'tab'});
  async function evaluate(expression) {
    const reply = await call('script.evaluate', {target: {context}, expression, awaitPromise: true});
    if (reply.type === 'exception') throw Error(reply.exceptionDetails.text);
    return reply.result;
  }
  const value = async expr => (await evaluate(expr)).value;
  return {
    async open(url) {
      await call('browsingContext.navigate', {context, url, wait: 'complete'});
      await evaluate(`window.confirm = () => true; window.q = id => document.getElementById(id)`);
      await evaluate(`window.visible = id => q(id).checkVisibility()`);
    },
    async upload(id, file) {
      const {sharedId} = await evaluate(`q('${id}')`);
      await call('input.setFiles', {context, element: {sharedId}, files: [file]});
    },
    async click(selector) {
      await evaluate(`document.querySelector('${selector}').click()`);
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

export async function trial(t, policy = []) {
  const root = mkdtempSync('/tmp/yonder-test-');
  const guild = `${root}/guild`;
  execFileSync('python3', ['-m', 'yonder.server', 'init', guild, '--grant', '1000', ...policy]);
  let server, url;
  async function start(...args) {
    server = spawn('python3', ['-m', 'yonder.server', 'serve', guild, '--port', '0', ...args]);
    const [out] = await Promise.race([
      once(server.stdout, 'data'),
      once(server, 'exit').then(([code]) => { throw Error(`Test server exited before listening (${code})`); }),
    ]);
    url = out.toString().trim().split(' ').pop() + '/';
  }
  async function stop() {
    if (server.kill()) await once(server, 'exit');
  }
  t.after(stop);
  await start();
  const cli = (args, input = '', who = 'B') => JSON.parse(execFileSync('python3', ['-m', 'yonder',
    '--port', new URL(url).port, '--home', `${root}/${who}`, ...args], {input, timeout: 10000}));
  let ui;
  try {
    ui = await browser(t, root);
  } finally {
    t.after(async () => {
      rmSync(root, {recursive: true, force: true, maxRetries: 3});
    });
  }
  const open = () => ui.open(url);
  async function login(who) {
    await open();
    await ui.click('#returning summary');
    await ui.upload('key', `${root}/${who}/member.key`);
    await ui.click('#enter');
  }
  return {...ui, open, login, root, guild, cli, start, stop};
}
