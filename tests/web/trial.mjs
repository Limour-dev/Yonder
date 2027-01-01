import assert from 'node:assert/strict';
import {spawn} from 'node:child_process';
import {after} from 'node:test';
import {commands} from './commands.mjs';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {once} from 'node:events';
import {createServer} from 'node:http';
import {tmpdir} from 'node:os';
import {setTimeout as wait} from 'node:timers/promises';

export async function until(condition) {
  const deadline = performance.now() + 5000;
  do {
    const result = await condition();
    if (result) return result;
    await wait(5);
  } while (performance.now() < deadline);
  throw Error(`Timed out: ${condition}`);
}

async function bidi(t, call) {
  const {userContext} = await call('browser.createUserContext', {});
  t?.after(() => call('browser.removeUserContext', {userContext}));
  const {context} = await call('browsingContext.create', {type: 'tab', userContext});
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

async function launch(t, home, engine) {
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
  if (!chrome) await call('session.new', {capabilities: {}});
  return chrome ? devTools(call, socket) : t => bidi(t, call);
}

// Each trial serves a new origin. Reuse the first tab, clearing its storage on exit.
const home = mkdtempSync(`${tmpdir()}/yonder-browser-`);
let runner;
after(() => runner?.close());
const firefox = await launch({after}, home, 'firefox');
const primary = await firefox();
after(() => rmSync(home, {recursive: true, force: true, maxRetries: 3}));

async function browser(t, root, engine, first) {
  const dir = engine === 'firefox' ? home : mkdtempSync(`${root}/${engine}-`);
  const {evaluate, navigate, upload, viewport} = engine === 'firefox' ?
    (first ? primary : await firefox(t)) : await launch(t, dir, engine);
  const value = async expr => (await evaluate(expr)).value;
  const install = () => evaluate(`window.confirm = () => true; window.q = id => document.getElementById(id);
    window.visible = id => q(id).checkVisibility()`);
  return {
    async open(url) {
      await navigate(url);
      await install();
    },
    async gate() {
      const gate = await value(`document.getElementById('key')?.checkVisibility()`);
      if (!gate) return false;
      // Logout reloads the document, losing the helpers but leaving the gate ready.
      await install();
      return true;
    },
    upload,
    viewport,
    async click(selector) {
      await evaluate(`(() => {
        const button = document.querySelector('${selector}');
        const links = button.closest('.navLinks');
        if (links?.hidden) document.querySelector('[aria-controls="' + links.id + '"]').click();
        button.click();
        const main = document.querySelector('main');
        if (!main.hasAttribute('aria-busy')) return;
        return new Promise(resolve => {
          const observer = new MutationObserver(() => {
            if (!main.hasAttribute('aria-busy')) {
              observer.disconnect();
              resolve();
            }
          });
          observer.observe(main, {attributeFilter: ['aria-busy']});
        });
      })()`);
    },
    async check(expr) {
      if (!await value(expr)) assert.fail(`${expr}: ${await value(`q('message')?.textContent`)}`);
    },
    evaluate,
    async download(suffix, previous) {
      // Firefox may briefly expose a random *.key before renaming it to member(1).key.
      const name = await until(() => readdirSync(`${dir}/Downloads`).find(n =>
        n.endsWith(suffix) && (suffix !== '.key' || n.startsWith('member')) && `${dir}/Downloads/${n}` !== previous));
      const file = `${dir}/Downloads/${name}`;
      // Firefox may create an empty placeholder before completing the download.
      await until(() => readFileSync(file, 'utf8').endsWith('\n'));
      chmodSync(file, 0o600);
      return file;
    },
  };
}

export async function staticPage(t) {
  const page = await firefox(t);
  await page.navigate(await staticSite(t));
  return page;
}

export async function trial(t, policy = [], engines = ['firefox']) {
  runner ??= commands();
  const root = mkdtempSync('/tmp/yonder-test-');
  const guild = `${root}/guild`;
  t.after(() => {
    runner.call('finish');
    rmSync(root, {recursive: true, force: true, maxRetries: 3});
  });
  const python = runner.call('init', guild, ...policy);
  const url = await staticSite(t);
  let api;
  function start(...args) {
    api = runner.call('start', guild, api ? new URL(api).port : 0, ...args);
  }
  const stop = () => runner.call('stop');
  const advance = ms => runner.call('advance', ms);
  start();
  const cli = (args, input = '', who = 'B') => runner.call('cli', `${root}/${who}`, args, input);
  const skillClient = who => (args, input = '') => runner.call('skill', root, who, args, input);
  const clients = [];
  for (const engine of engines) {
    const ui = await browser(t, root, engine, clients.length === 0);
    if (engine === 'firefox' && !clients.length) t.after(async () => {
      await ui.evaluate(`sessionStorage.clear(); localStorage.clear()`);
      for (const file of readdirSync(`${home}/Downloads`)) rmSync(`${home}/Downloads/${file}`, {force: true});
    });
    const open = (path = '') => ui.open(url + path);
    await open();
    await ui.click('#arrive');
    await ui.check(`q('apiOrigin').value === 'https://yonder.limour.top' && !q('genesisNotice').hidden`);
    await ui.evaluate(`q('apiOrigin').value = '${api}'`);
    await ui.click('#connection button');
    await ui.check(`q('siteOrigin').textContent === '${api}' && q('genesisNotice').hidden`);
    async function login(who) {
      if (!await ui.gate()) {
        await open();
        await ui.click('#arrive');
      }
      await ui.upload('key', `${root}/${who}/member.key`);
      await ui.click('#enter');
    }
    clients.push({...ui, open, login});
  }
  const resident = (...args) => runner.call('resident', root, ...args);
  return {...clients[0], clients, root, guild, cli, skillClient, resident, python, start, stop, advance};
}

async function staticSite(t) {
  // Plain static hosting under a subdirectory, with no rewrites or API proxy.
  const asset = name => readFileSync(new URL('../../web/' + name, import.meta.url), 'utf8');
  const headers = Object.fromEntries(asset('_headers').trim().split('\n').slice(1).map(line => line.trim().split(/: (.*)/)));
  headers['Content-Security-Policy'] = headers['Content-Security-Policy'].replace('https: ', '');
  const site = createServer((request, response) => {
    const {pathname} = new URL(request.url, 'http://localhost');
    if (!pathname.startsWith('/tools/yonder/')) return response.writeHead(404).end();
    const file = pathname === '/tools/yonder/' ? '/index.html' : pathname.slice('/tools/yonder'.length);
    if (!/^\/[a-z-]+\.(html|js|css|svg|webp)$/.test(file)) return response.writeHead(404).end();
    const type = {html: 'text/html', js: 'text/javascript', css: 'text/css', svg: 'image/svg+xml', webp:'image/webp'}[file.split('.')[1]];
    response.writeHead(200, {...headers, 'Content-Type': type}).end(readFileSync(new URL('../../web'+file, import.meta.url)));
  }).listen(0, '127.0.0.1');
  await once(site, 'listening');
  t.after(() => site.close());
  return `http://127.0.0.1:${site.address().port}/tools/yonder/`;
}
