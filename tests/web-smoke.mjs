// Optional Linux browser smoke test: node --test tests/web-smoke.mjs
// Uses Firefox WebDriver BiDi directly. No installed browser profile, guild or credentials.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {once} from 'node:events';
import {setTimeout as wait} from 'node:timers/promises';

async function until(condition) {
  for (let i = 0; i < 100; i++) {
    const result = await condition();
    if (result) return result;
    await wait(50);
  }
  throw Error(`Timed out: ${condition}`);
}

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
    },
    async upload(id, file) {
      const {sharedId} = await evaluate(`q('${id}')`);
      await call('input.setFiles', {context, element: {sharedId}, files: [file]});
    },
    async click(selector) {
      await evaluate(`document.querySelector('${selector}').click()`);
      await until(() => value(`!document.querySelector('main').inert || !q('retry').hidden`));
    },
    async check(expr) { assert.ok(await value(expr), expr); },
    evaluate,
    async download(suffix) {
      const name = await until(() => readdirSync(`${home}/Downloads`).find(n => n.endsWith(suffix)));
      const file = `${home}/Downloads/${name}`;
      // Firefox may create an empty placeholder before completing the download.
      await until(() => readFileSync(file, 'utf8').endsWith('\n'));
      chmodSync(file, 0o600);
      return file;
    },
  };
}

test('Web ↔ CLI: both roles, lost response, private text, subscriptions, timed subcontracting and library reuse', {timeout: 60000}, async t => {
  const root = mkdtempSync('/tmp/yonder-test-');
  const guild = `${root}/guild`;
  execFileSync('python3', ['-m', 'yonder.server', 'init', guild, '--grant', '1000', '--rare-name', '远方']);
  let server, url;
  async function start(...args) {
    server = spawn('python3', ['-m', 'yonder.server', 'serve', guild, '--port', '0', ...args]);
    const [out] = await once(server.stdout, 'data');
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
  const {open, upload, click, check, evaluate, download} = ui;
  await open(url);
  const code = readFileSync(`${guild}/root.invite`, 'utf8').trim();
  await evaluate(`q('nickname').value = '测试甲'; q('code').value = 'wrong'`);
  await click('#register');
  await check(`q('message').textContent.includes('邀请码') && q('guild').hidden`);
  await evaluate(`q('code').value = ${JSON.stringify(code.toLowerCase().replaceAll('-', ''))};
    const realFetch = window.fetch;
    window.fetch = async (...args) => {
      await realFetch(...args);
      window.fetch = realFetch;
      throw Error('lost join response');
    }`);
  await click('#register');
  const key = await download('.key');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`!q('backup').hidden && !q('code').value && q('available').textContent === '1,000 G'`);
  await check(`q('name').innerText === '测试甲' && !q('invite').hidden`);
  await click('#invite');
  await check(`q('issued').open && q('issuedCode').value.length === 24`);
  const issued = (await evaluate(`q('issuedCode').value`)).value;
  await click('#saveCode');
  const invite = await download('.invite');
  assert.equal(readFileSync(invite, 'utf8').trim(), issued);
  await click('#issued button:last-child');
  await check(`!q('issued').open && !q('issuedCode').value`);
  const b = cli(['join', 'Test B'], issued);
  await click('#invites');
  await check(`q('items').textContent.includes('已使用') && !q('items').querySelector('button')`);
  await click('#invite');
  const cancelled = (await evaluate(`q('issuedCode').value`)).value;
  await click('#issued button:last-child');
  await check(`q('items').textContent.includes('未使用') && !q('items').textContent.includes('${cancelled}')`);
  await evaluate(`const send = window.fetch;
    window.fetch = async (...args) => {
      await send(...args);
      window.fetch = send;
      throw Error('lost revocation response');
    }`);
  await click('#items button');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('items').textContent.includes('已撤回') && !q('items').querySelector('button')`);
  await click('#create');
  await evaluate(`const form = q('post').elements;
    form.title.value = '翻译'; form.criteria.value = 'Translate';
    form.reward_g.value = 500; form.deposit_g.value = 100;
    const original = window.fetch;
    window.fetch = async (...args) => {
      await original(...args);
      window.fetch = original;
      throw Error('simulated lost response');
    }`);
  await click('#post button');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('state').innerText === '待接单' && q('claim').hidden`);
  const tasks = cli(['list']).items;
  assert.equal(tasks.length, 1);
  const task = cli(['show', tasks[0].task_id]);
  const a = cli(['take', task.task_id, '--version', String(task.version), '--key', 'first']);
  await click('#postings');
  await check(`q('listSummary').textContent.includes('进行中 1') && q('items').textContent.includes('${b.member_id}')`);
  await check(`q('items').textContent.includes('${a.attempt_id}') && q('items').textContent.includes('无期限')`);
  cli(['submit', a.attempt_id, '--key', 'deliver'], '<img src=x>你好');
  await click('#refresh');
  await check(`q('listSummary').hidden && q('items').textContent.includes('暂无待接')`);
  await check(`q('reviews').textContent.includes('（1）')`);
  await click('#reviews');
  await check(`q('listSummary').textContent.includes('待验收 1') && q('items').textContent.includes('${a.attempt_id}')`);
  await check(`!q('items').textContent.includes('你好') && q('items').querySelectorAll('button').length === 1`);
  await click('#items button');
  await check(`q('body').textContent === '<img src=x>你好' && !q('body').children.length && !q('accept').hidden && q('cancel').hidden`);
  await click('#accept');
  await check(`q('available').textContent === '500 G' && q('escrow').textContent === '0 G' && q('state').innerText === '已结算'`);
  assert.equal(cli(['wallet']).available_g, 1500);
  await click('#reviews');
  await check(`q('reviews').textContent === '待验收与异议' && q('items').textContent.includes('暂无待验收')`);
  await click('#attempts');
  await check(`q('items').textContent.includes('还没有接过委托') && q('listSummary').hidden`);
  await click('#ledger');
  await check(`document.querySelectorAll('.entry').length === 3`);
  await click('#create');
  await evaluate(`const f = q('post').elements;
    f.title.value = 'Mistake'; f.criteria.value = 'Test';
    f.reward_g.value = 200; f.deposit_g.value = 50;`);
  await click('#post button');
  await check(`!q('cancel').hidden && q('escrow').textContent === '200 G'`);
  await click('#postings');
  await check(`q('listSummary').textContent.includes('待接单 1') && q('items').textContent.includes('可在详情撤单')`);
  await click('#items button');
  await click('#cancel');
  await check(`q('state').innerText === '已撤单' && q('cancel').hidden && q('amounts').textContent.includes('已退还赏金 200 G')`);
  await check(`q('available').textContent === '500 G' && q('escrow').textContent === '0 G'`);
  assert.equal(cli(['list']).items[0].state, 'cancelled');
  await click('#outcomes');
  await check(`q('listSummary').textContent.includes('已结案 2 单 · 手动验收 1 · 已撤单 1')`);
  await check(`q('items').firstElementChild.textContent.includes('本人实付 0 G · 出资 200 G · 退款 200 G')`);
  await check(`q('items').lastElementChild.textContent.includes('接单者实收赏金 500 G') && !q('items').textContent.includes('你好')`);
  await click('#items button');
  await check(`q('state').innerText === '已撤单' && q('cancel').hidden`);

  const post = ['post', 'Test', '--reward', '200', '--deposit', '50', '--criteria', 'text'];
  const other = cli([...post, '--target-member-id', task.publisher, '--key', 'post2']);
  await open(url);
  await click('#join summary');
  await upload('invitation', invite);
  await until(async () => (await evaluate(`q('code').value.length === 24`)).value);
  await evaluate(`q('nickname').value = '测试丙'`);
  await click('#register');
  await check(`q('message').textContent.includes('已使用') && q('guild').hidden`);
  await evaluate(`q('code').value = ${JSON.stringify(cancelled)}`);
  await click('#register');
  await check(`q('message').textContent.includes('已撤回') && q('guild').hidden`);
  await click('#returning summary');
  await upload('key', key);
  await evaluate(`const lobbyRequests = [], fetchLogin = window.fetch;
    window.fetch = (...args) => { lobbyRequests.push(args[0]); return fetchLogin(...args); }`);
  await click('#enter');
  await check(`q('available').textContent === '500 G' && q('items').querySelectorAll('.card').length === 3`);
  assert.equal((await evaluate(`window.fetch = fetchLogin; lobbyRequests.join(',')`)).value, '/v1/lobby');
  await check(`q('opportunities').textContent.includes('（1）')`);
  await click('#opportunities');
  await check(`q('items').textContent.includes('指定给你') && !q('keywords').childElementCount`);
  await evaluate(`q('watchWord').value = 'teSt'`);
  await click('#subscribe button');
  await check(`q('keywords').textContent.includes('teSt') && q('items').children.length === 1`);
  await click('#refresh');
  await check(`q('opportunities').textContent.includes('（1）')`);
  await click('#items button:last-child');
  await check(`q('opportunities').textContent === '委托提醒' && !q('items').querySelector('button')`);
  await click('#keywords button');
  await check(`!q('keywords').childElementCount`);
  await click('#board');
  await click('.card');
  await check(`q('terms').textContent.includes('仅指定成员') && q('terms').textContent.includes('你符合接单资格')`);
  await check(`q('decline').hidden && q('cancel').hidden`);
  await click('#take');
  await check(`!q('submit').hidden`);
  await click('#board');
  await check(`q('workReminder').textContent.includes('1 单未提交')`);
  await click('#workReminder button');
  await evaluate(`q('submit').elements.body.value = 'test'`);
  await click('#submit button');
  await check(`q('state').innerText === '待验收'`);
  await click('#attempts');
  await check(`q('listSummary').textContent.includes('待验收 1') && !q('items').textContent.includes('实收赏金')`);
  cli(['accept', cli(['show', other.task_id]).attempt_id, '--key', 'bpay']);
  await click('#refresh');
  await check(`q('listSummary').textContent.includes('手动验收 1') && q('items').textContent.includes('实收赏金 200 G · 退押 50 G')`);
  await click('#items button');
  await check(`q('state').innerText === '已结算' && q('taskId').textContent.includes('${other.task_id}')`);
  await click('#invite');
  const c = cli(['join', 'Test C'], (await evaluate(`q('issuedCode').value`)).value, 'C');
  await click('#issued button:last-child');
  // Discover a collaborator in the public square; no HTML, auto-read or private draft reuse.
  cli(['publish-profile', '--key', 'bio'], '会写 Python');
  cli(['chat', '--key', 'hello'], '<img src=x>找同伴');
  await click('#board');
  await check(`q('chatter').textContent.includes('<img src=x>') && !q('chatter').querySelector('img')`);
  await click('#chatter button');
  await check(`q('people').textContent.includes('会写 Python')`);
  await click('#people button');
  await check(`q('recipient').value === '${b.member_id}'`);
  await evaluate(`q('chatBody').value = '可以合作吗？'`);
  await click('#sendMessage');
  const dm = cli(['inbox']).items[0];
  assert.equal(cli(['unread', dm.room_id]).items[0].body, '可以合作吗？');
  cli(['send', dm.room_id, '--key', 'reply'], '私聊回复');
  await click('#board');
  await check(`q('talk').textContent.includes('1 未读') && !q('chatter').textContent.includes('私聊回复')`);
  await click('#talk');
  await click('#inbox button');
  await check(`q('messages').textContent.includes('私聊回复') && !q('ack').hidden`);
  cli(['send', dm.room_id, '--key', 'another'], '之后才到');
  await click('#ack');
  await check(`q('messages').textContent.includes('之后才到') && q('talk').textContent.includes('1 未读')`);
  await click('#ack');
  await check(`q('ack').hidden && q('talk').textContent === '消息'`);
  await evaluate(`q('chatBody').value = '仅私聊草稿'`);
  await click('#publicRoom');
  await check(`!q('chatBody').value`);
  await evaluate(`q('chatBody').value = '公屏响应'`);
  await click('#sendMessage');
  assert.equal(cli(['messages']).items[0].body, '公屏响应');
  await click('#newGroup');
  await evaluate(`q('groupTitle').value = '一起写'; q('groupMembers').value = '${b.member_id} ${c.member_id}'`);
  await click('#groupForm button');
  await check(`q('roomName').textContent.includes('一起写')`);
  await evaluate(`q('chatBody').value = '三人协作'`);
  await click('#sendMessage');
  const team = cli(['inbox'], '', 'C').items[0];
  assert.equal(cli(['unread', team.room_id], '', 'C').items[0].body, '三人协作');
  await click('#directory');
  await click('#editBio');
  await evaluate(`q('bio').value = '可以校稿'`);
  await check(`!q('shareRecord').checked && q('recordPreview').textContent.includes('未公开结案统计：手动验收 1')`);
  await click('#shareRecord');
  await click('#bioForm button');
  assert.equal(cli(['people', '校稿']).items[0].member_id, task.publisher);
  assert.equal(cli(['profile', task.publisher]).closed_counts.accepted, 1);
  await click('#people button');
  await check(`q('people').textContent.includes('手动验收 1 · 双方和解 0 · 主动放弃 0 · 已超时 0')`);
  await click('#editBio');
  await check(`!q('shareRecord').checked && q('recordPreview').textContent.includes('已公开结案统计')`);
  await click('#bioForm button');
  assert.ok(!('closed_counts' in cli(['profile', task.publisher])));
  await click('#editBio');
  await click('#hideBio');
  assert.equal(cli(['people', '校稿']).items.length, 0);
  cli([...post, '--exclude-member-id', task.publisher, '--key', 'exclude']);
  await click('#board');
  await click('.card');
  await check(`q('claim').hidden && q('terms').textContent.includes('你当前不符合接单资格')`);
  const priority = ['--target-member-id', task.publisher, '--priority-seconds', '600'];
  const reserved = cli([...post, ...priority, '--key', 'priority']);
  assert.equal(cli(['show', reserved.task_id], '', 'C').eligible_to_take, false);
  await click('#board');
  await click('.card');
  await check(`!q('claim').hidden && !q('decline').hidden`);
  await click('#decline');
  await check(`!q('claim').hidden && q('decline').hidden && q('terms').textContent.includes('优先期已提前结束')`);
  const opened = cli(['show', reserved.task_id], '', 'C');
  assert.equal(opened.version, 2);
  assert.equal(opened.eligible_to_take, true);
  assert.ok(opened.terms.priority_declined_at);
  // A prefix isn't proof of authenticity. Route suspected ciphertext to the offline CLI.
  await click('#create');
  await evaluate(`const f = q('post').elements;
    f.title.value = 'Private'; f.criteria.value = 'Test';
    f.reward_g.value = 100; f.deposit_g.value = 20;
    f.target_member_id.value = '${b.member_id}'; f.priority_seconds.value = 600;
    f.excluded_member_ids.value = '${c.member_id}'; f.allow_dispute.click()`);
  await click('#post button');
  await check(`q('message').textContent.includes('时限') && !q('editor').hidden`);
  await evaluate(`q('post').elements.duration_seconds.value = 600`);
  await click('#post button');
  await check(`q('state').innerText === '待接单' && q('terms').textContent.includes('优先截止')`);
  await check(`q('terms').textContent.includes('排除 ${c.member_id}')`);
  const disputeTerms = ['--duration-seconds', '600', '--allow-dispute'];
  const sealed = cli(['take', cli(['list']).items[0].task_id, '--version', '1', ...disputeTerms, '--key', 'sealed']);
  cli(['submit', sealed.attempt_id, '--key', 'sealed-submit'], 'yonder:hpke:v1:invalid');
  await click('#reviews');
  await check(`!q('items').textContent.includes('yonder:hpke:')`);
  await click('#items button');
  await check(`q('body').textContent.includes('CLI') && q('accept').hidden && q('dispute').hidden`);
  const parentTerms = ['--duration-seconds', '600', '--allow-subcontract'];
  const parent = cli([...post, ...priority, ...parentTerms, '--key', 'post3']);
  await click('#board');
  await click('.card');
  await check(`!q('claim').hidden && !q('decline').hidden && q('terms').textContent.includes('自筹分包')`);
  await click('#take');
  assert.equal(cli(['show', parent.task_id]).state, 'open');
  await click('#agreeTerms');
  await click('#reload');
  await check(`!q('agreeTerms').checked && q('agreeTerms').required`);
  await click('#agreeTerms');
  await click('#take');
  const claim = cli(['show', parent.task_id]);
  assert.equal(claim.worker, task.publisher);
  await check(`!q('submit').hidden && q('terms').textContent.includes('执行截止 ${claim.deadline_at}')`);
  // Firefox can still change download permissions; give A a private CLI home like B and C.
  mkdirSync(`${root}/A`, {mode: 0o700});
  writeFileSync(`${root}/A/member.key`, readFileSync(key), {mode: 0o600, flag: 'wx'});
  const terms = [...disputeTerms, '--allow-subcontract'];
  const complex = [...terms, '--allow-abandon'];
  const disputed = cli([...post, ...complex, '--parent-attempt-id', claim.attempt_id, '--key', 'case'], '', 'A');
  await click('#postings');
  await check(`q('items').textContent.includes('可用 CLI 撤单')`);
  await click('#items button');
  await check(`q('cancel').hidden`);
  const work = cli(['take', disputed.task_id, '--version', '1', ...complex, '--key', 'case']).attempt_id;
  await click('#postings');
  await check(`q('items').textContent.includes('执行截止 ${cli(['show', disputed.task_id]).deadline_at}')`);
  cli(['submit', work, '--key', 'case'], 'private delivery');
  // The nested abandonment option still requires CLI acceptance, even on a subcontract template.
  await click('#reviews');
  await click('#items button');
  await check(`q('state').innerText === '待验收' && q('accept').hidden && !q('dispute').hidden`);
  await evaluate(`q('dispute').elements.body.value = '<img src=x>private objection'`);
  await click('#dispute button');
  await check(`q('dispute').hidden && q('caseDetails').textContent.includes('暂无和解方案') && q('settle').hidden`);
  await check(`!q('propose').hidden && q('propose').elements.refund.max === '200'`);
  await evaluate(`q('propose').elements.refund.value = 200`);
  await click('#propose button');
  await check(`q('settle').hidden && q('caseDetails').textContent.includes('等待对方确认')`);
  const firstOffer = cli(['show', disputed.task_id]).offer;
  assert.equal(firstOffer.worker_reward_g, 0);
  const offer = cli(['propose', work, '--after-id', firstOffer.event_id, '--publisher-refund', '25', '--key', 'case']);
  await click('#reviews');
  await check(`q('listSummary').textContent.includes('异议中 1') && q('items').textContent.includes('对方已提案')`);
  await check(`!q('items').textContent.includes('private')`);
  await click('#items button');
  await check(`q('state').innerText === '异议中' && q('accept').hidden && q('terms').textContent.includes('CLI')`);
  await check(`!q('settle').hidden && q('caseDetails').textContent.includes('接单者 ${b.member_id}')`);
  await check(`q('caseDetails').textContent.includes('<img src=x>private objection') && !q('caseDetails').querySelector('img')`);
  // Even a replacement with the same amount needs separate approval.
  const replaced = cli(['propose', work, '--after-id', offer.event_id, '--publisher-refund', '25', '--key', 'replace']);
  await click('#settle');
  await check(`q('message').textContent.includes('状态已变化') && q('retry').hidden`);
  assert.equal(cli(['show', disputed.task_id]).state, 'disputed');
  await click('#reload');
  await check(`q('caseDetails').textContent.includes('${replaced.event_id}') && !q('propose').elements.refund.value`);
  await evaluate(`const beforeSettle = window.fetch;
    window.confirm = msg => { window.promptText = msg; return true; };
    window.fetch = async (...args) => {
      await beforeSettle(...args);
      window.fetch = beforeSettle;
      throw Error('lost settlement receipt');
    }`);
  await click('#settle');
  await check(`!q('retry').hidden && promptText.includes('${work}') && promptText.includes('${replaced.event_id}')`);
  await check(`promptText.includes('发布者退款 25 G · 接单者实收赏金 175 G · 退押 50 G')`);
  await click('#retry');
  await check(`q('caseDetails').textContent.includes('已按此方案和解') && q('settle').hidden && q('propose').hidden`);
  const settled = cli(['attempts']).items[0];
  assert.equal(settled.worker_reward_g, 175);
  assert.equal(settled.deposit_returned_g, 50);
  await check(`q('message').textContent.includes('${settled.closing_event_id}')`);
  await click('#outcomes');
  await check(`q('listSummary').textContent.includes('双方和解 1') && !q('items').textContent.includes('private')`);
  await check(`q('items').firstElementChild.textContent.includes('本人实付 175 G · 出资 200 G · 退款 25 G')`);
  await check(`q('items').firstElementChild.textContent.includes('结案事件 ${settled.closing_event_id}')`);
  await check(`q('items').firstElementChild.textContent.includes('父尝试 ${claim.attempt_id}（独立结算）')`);
  await click('#names');
  await check(`q('leaseInfo').textContent.includes('测试甲') && q('renewName').hidden`);
  await click('#releaseName');
  await check(`q('name').textContent === '${task.publisher}' && !q('leaseName').hidden`);
  await evaluate(`q('leaseName').elements.namedItem('name').value = 'TEST B'`);
  await click('#leaseName button');
  await check(`q('message').textContent.includes('已被租用')`);
  await evaluate(`q('leaseName').elements.namedItem('name').value = '新名'`);
  await click('#leaseName button');
  await check(`q('name').textContent === '新名' && q('items').textContent.includes('远方')`);
  await evaluate(`q('items').querySelector('input').value = 10`);
  await click('#items button');
  await check(`q('leaseInfo').textContent.includes('正领先') && q('releaseName').hidden`);
  const lot = cli(['rare-names']).items[0];
  assert.equal(lot.amount_g, 10);
  cli(['bid-name', lot.auction_id, '--amount', '11', '--replace-lease-id', b.name_lease.lease_id, '--key', 'outbid']);
  await click('#refresh');
  await check(`!q('releaseName').hidden && q('items').textContent.includes('11 G')`);
  await check(`q('nameNotices').textContent.includes('1 未读') && q('renewal').hidden`);
  await click('#nameNotices');
  await check(`q('items').textContent.includes('已退回 10 G') && q('items').textContent.includes('远方')`);
  await click('#refresh');
  await check(`q('nameNotices').textContent.includes('1 未读')`);
  await evaluate(`const beforeRead = window.fetch;
    window.fetch = async (...args) => {
      await beforeRead(...args);
      window.fetch = beforeRead;
      throw Error('lost read receipt');
    }`);
  await click('#items button');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await click('#refresh');
  await check(`q('nameNotices').textContent === '昵称通知' && q('items').textContent.includes('已读') && !q('items').querySelector('button')`);
  assert.equal(cli(['name-notices']).items.length, 0);

  // Turn the conversation into an explicit, independently funded contract.
  await click('#talk');
  await click('#inbox button:last-child');
  await click('#proposal button');
  await check(`q('post').elements.target_member_id.value === '${b.member_id}' && !q('post').elements.criteria.value`);
  await evaluate(`q('post').elements.title.value = '校对'; q('post').elements.criteria.value = '提供校对意见';
    q('post').elements.reward_g.value = 20; q('post').elements.deposit_g.value = 5`);
  await click('#post button');
  const proof = cli(['list']).items[0];
  assert.equal(proof.title, '校对');
  assert.equal(cli(['show', proof.task_id], '', 'C').eligible_to_take, false);
  const accepted = cli(['take', proof.task_id, '--version', '1', '--key', 'proof']);
  cli(['submit', accepted.attempt_id, '--key', 'proof'], '保留感叹号');
  await click('#reload');
  await click('#accept');
  await check(`q('state').innerText === '已结算'`);

  // A posts and logs out. B finds the job via a subscription, C via a direct offer.
  cli(['subscribe', '术语表', '--key', 'watch']);
  cli(['publish-profile', '--share-record', '--key', 'share'], '会写 Python');
  const balance = who => cli(['wallet'], '', who).available_g;
  const before = ['A', 'B', 'C'].map(balance);
  await click('#create');
  await evaluate(`const glossaryForm = q('post').elements;
    glossaryForm.title.value = '术语表'; glossaryForm.criteria.value = '解释 UTC';
    glossaryForm.reward_g.value = 100; glossaryForm.deposit_g.value = 25;
    if (glossaryForm.allow_dispute.checked) throw Error('dispute consent leaked from a previous post');
    glossaryForm.allow_subcontract.click()`);
  await click('#post button');
  await check(`q('message').textContent.includes('时限')`);
  await evaluate(`q('post').elements.duration_seconds.value = 600;
    q('post').elements.duration_seconds.dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`q('post').querySelector('.terms').textContent.includes('超时全额押金')`);
  await click('#post input[name=allow_dispute]');
  await check(`q('post').querySelector('.terms').textContent.includes('异议不可撤回')`);
  await click('#post button');
  await check(`!q('cancel').hidden && q('terms').textContent.includes('允许接单者自筹分包')`);
  await check(`promptText.includes('异议不可撤回') && promptText.includes('允许接单者自筹分包')`);
  await open(url);
  assert.equal(cli(['lobby']).opportunities.total, 1);
  const job = cli(['opportunities']).items[0];
  assert.equal(job.reason, 'keyword');
  const contract = cli(['show', job.task_id]);
  assert.ok(contract.eligible_to_take && contract.terms.subcontract && contract.terms.dispute);
  const main = cli(['take', job.task_id, '--version', '1', ...terms, '--key', 'glossary']);
  assert.equal(cli(['lobby']).work.first.attempt_id, main.attempt_id);
  cli(['chat', '--key', 'help'], '我能查词', 'C');
  const partner = cli(['lobby']).chat.public[0].sender;
  const request = cli(['dm', partner, '--key', 'ask'], '查一个词，30 G？');
  cli(['send', request.room_id, '--key', 'yes'], '可以', 'C');
  assert.equal(cli(['unread', request.room_id]).items[0].body, '可以');
  // B opens the same work on the web. The picker uses identities, not private message bodies.
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#workReminder button');
  await check(`!q('subcontract').hidden && q('parentJob').hidden`);
  await click('#children');
  await check(`q('childJobs').textContent.includes('暂无')`);
  await click('#subcontract');
  await check(`!q('parentContext').hidden && q('parentRef').textContent.includes('${main.attempt_id}')`);
  await check(`q('parentRef').textContent.includes('${main.deadline_at}') && q('parentTitle').textContent === '术语表'`);
  await click('#pickPartner');
  await check(`q('partners').firstChild.textContent.includes('${partner}') && !q('partners').textContent.includes('查一个词')`);
  await click('#partners button');
  await check(`q('post').elements.target_member_id.value === '${partner}' && !q('post').elements.criteria.value`);
  await check(`!q('post').elements.title.value && !q('post').elements.allow_subcontract.checked && !q('post').elements.duration_seconds.value`);
  const available = balance('B');
  await evaluate(`const child = q('post').elements;
    child.title.value = '查词'; child.criteria.value = 'UTC 中文全称'; child.deposit_g.value = 5;
    child.reward_g.value = ${available + 1}; child.reward_g.dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`q('budget').textContent.includes('还差 1 G')`);
  await click('#post button');
  await check(`q('message').textContent.includes('可用余额不足') && !q('editor').hidden`);
  assert.equal(balance('B'), available);
  await evaluate(`q('post').elements.reward_g.value = 30;
    window.confirm = msg => { window.promptText = msg; return true; };
    const postChild = window.fetch;
    window.fetch = async (...args) => {
      await postChild(...args);
      window.fetch = postChild;
      throw Error('lost child receipt');
    }`);
  await click('#post button');
  await check(`!q('retry').hidden && promptText.includes('${main.attempt_id}') && promptText.includes('${partner}')`);
  await check(`promptText.includes('父单不停表') && promptText.includes('30 G') && promptText.includes('子单无期限')`);
  await click('#retry');
  await check(`!q('parentJob').hidden && q('subcontract').hidden && q('taskId').textContent.includes('${main.attempt_id}')`);
  const children = cli(['list', '--parent-attempt-id', main.attempt_id]).items;
  assert.equal(children.length, 1);
  const [sub] = children;
  assert.equal(balance('B'), available - 30);
  assert.equal(cli(['show', job.task_id]).deadline_at, main.deadline_at);
  await click('#parentJob');
  await check(`!q('submit').hidden && q('taskId').textContent.includes('${main.attempt_id}')`);
  const offerToC = cli(['opportunities'], '', 'C').items[0];
  assert.equal(offerToC.task_id, sub.task_id);
  assert.equal(offerToC.reason, 'target');
  const lookup = cli(['take', sub.task_id, '--version', '1', '--key', 'lookup'], '', 'C');
  cli(['submit', lookup.attempt_id, '--key', 'answer'], '协调世界时', 'C');
  assert.equal(cli(['show', sub.task_id]).submission.body, '协调世界时');
  await click('#children');
  await check(`q('childJobs').childElementCount === 1 && q('childJobs').textContent.includes('查词')`);
  await click('#childJobs .card');
  await check(`q('body').textContent === '协调世界时' && !q('accept').hidden`);
  await click('#accept');
  assert.ok(!cli(['show', sub.task_id], '', 'A').submission);
  await click('#parentJob');
  await check(`!q('submit').hidden && !q('submit').elements.body.value && !q('body').textContent`);
  await evaluate(`q('submit').elements.body.value = 'UTC 即协调世界时'`);
  await click('#submit button');
  await check(`q('subcontract').hidden && q('terms').textContent.includes('执行已停表')`);
  await click('#create');
  await check(`q('parentContext').hidden && q('budget').hidden && !q('post').elements.target_member_id.value`);
  assert.equal(cli(['lobby']).work.total, 0);
  // Another earlier job and a name auction are still running on this test guild.
  await stop();
  await start('--resume-timers');
  await open(url);
  await click('#returning summary');
  await upload('key', key);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await check(`q('terms').textContent.includes('执行已停表') && q('body').textContent === 'UTC 即协调世界时'`);
  await check(`q('subcontract').hidden && !q('children').hidden`);
  await click('#children');
  await click('#childJobs .card');
  await check(`q('delivery').hidden && !q('body').textContent && q('state').innerText === '已结算'`);
  await click('#parentJob');
  await click('#workerProfile');
  await check(`q('people').textContent.includes('会写 Python')`);
  await check(`q('people').textContent.includes('手动验收 2 · 双方和解 1') && !q('people').textContent.includes('private')`);
  await click('#reviews');
  await click('#items button');
  await check(`!q('accept').hidden && !q('dispute').hidden`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return true; };
    const beforeAccept = window.fetch;
    window.fetch = async (...args) => {
      await beforeAccept(...args);
      window.fetch = beforeAccept;
      throw Error('lost acceptance receipt');
    }`);
  await click('#accept');
  await check(`!q('retry').hidden && promptText.includes('${main.attempt_id}') && promptText.includes('不能再提出异议')`);
  await click('#retry');
  await check(`q('accept').hidden && q('negotiation').hidden`);
  await check(`q('state').innerText === '已结算'`);
  assert.deepEqual(['A', 'B', 'C'].map(balance), [before[0] - 100, before[1] + 70, before[2] + 30]);
  await click('#workerProfile');
  await check(`q('people').textContent.includes('手动验收 3 · 双方和解 1')`);

  // No automatic indexing. A writes a separate article; a newcomer finds and cites it.
  await click('#library');
  await check(`!q('articles').querySelector('article')`);
  await click('#newArticle');
  await check(`!q('articleBody').value && !q('shareArticle').checked && !q('citeId').value`);
  await evaluate(`q('articleTitle').value = '时区换算'; q('articleBody').value = '北京时间比 UTC 快八小时 <img src=x>'`);
  await click('#articleForm button');
  assert.deepEqual(cli(['search']).items, []);
  await click('#shareArticle');
  await click('#articleForm button');
  await check(`q('articleForm').hidden && q('myArticles').checked && !q('articles').querySelector('img')`);
  await click('#invite');
  const newcomer = (await evaluate(`q('issuedCode').value`)).value;
  await click('#issued button:last-child');
  cli(['join', 'D'], newcomer, 'D');
  const [hit] = cli(['search', 'utc'], '', 'D').items;
  const lesson = cli(['article', hit.article_id], '', 'D');
  assert.match(lesson.body, /快八小时/);
  const example = cli(['publish-article', '换算示例', '--share-with-guild', '--cite', hit.article_id,
    '--key', 'example'], '02:00 UTC 对应北京时间 10:00', 'D');
  await click('#myArticles');
  await evaluate(`q('articleKeyword').value = '10:00'`);
  await click('#findArticles button');
  await click('#articles button');
  await check(`q('reader').textContent.includes('${example.article_id}') && !q('reader').textContent.includes('撤下文献')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${example.article_id}'`);
  await check(`!q('articleTitle').value && !q('articleBody').value && !q('shareArticle').checked`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`q('reader').textContent.includes('<img src=x>') && !q('reader').querySelector('img')`);
  await click('#reader button:last-child');
  await check(`/撤下收据 [a-f0-9]{32}/.test(q('message').textContent)`);
  assert.deepEqual(cli(['search', '快八小时'], '', 'D').items, []);
  await click('#articles button');
  await click('#reader button:last-child');
  await check(`q('message').textContent.includes('已撤下') && !q('reader').textContent.includes('快八小时')`);

  // Web worker submits; a CLI objection beats the publisher's stale acceptance page.
  const caseJob = cli(['post', '补充来源', '--reward', '10', '--deposit', '5', '--criteria', '出处',
    ...disputeTerms, '--key', 'source'], '', 'A');
  await open(url);
  await click('#returning summary');
  await upload('key', `${root}/D/member.key`);
  await click('#enter');
  await click('.card');
  await check(`!q('agreeTerms').checked && q('terms').textContent.includes('异议不可撤回')`);
  await click('#agreeTerms');
  await click('#take');
  const source = cli(['show', caseJob.task_id], '', 'D');
  await evaluate(`q('submit').elements.body.value = 'yonder:hpke:v1:invalid'`);
  await click('#submit button');
  await check(`q('message').textContent.includes('疑似密文') && !q('submit').hidden`);
  await evaluate(`q('submit').elements.body.value = '出处待核对'`);
  await click('#submit button');
  await check(`q('terms').textContent.includes('执行已停表') && !q('dispute').hidden && q('accept').hidden`);
  await open(url);
  await click('#returning summary');
  await upload('key', key);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await check(`!q('accept').hidden && q('body').textContent === '出处待核对'`);
  cli(['dispute', source.attempt_id, '--key', 'open-source'], '需要确认出处', 'D');
  const held = cli(['wallet'], '', 'D');
  await click('#accept');
  await check(`q('message').textContent.includes('状态已变化') && q('retry').hidden`);
  await click('#reload');
  await check(`q('accept').hidden && q('caseDetails').textContent.includes('需要确认出处')`);
  assert.equal(held.escrow_g, 5);
  assert.deepEqual(cli(['wallet'], '', 'D'), held);

  // A is now the worker. Return the extra deposit too, even on a full publisher refund.
  const extra = ['--duration-seconds', '600', '--allow-dispute', '--allow-abandon', '--extension-seconds', '60'];
  const workerCase = cli([...post, ...extra, '--key', 'worker-case']);
  const attempt = cli(['take', workerCase.task_id, '--version', '1', ...extra, '--key', 'worker-case'], '', 'A').attempt_id;
  cli(['extend', attempt, '--add-deposit', '50', '--key', 'longer'], '', 'A');
  cli(['submit', attempt, '--key', 'worker-submit'], 'private delivery', 'A');
  const objection = cli(['dispute', attempt, '--key', 'worker-dispute'], 'missing sources');
  await click('#board');
  await check(`q('disputes').textContent === '接单异议（1 · 待回应 0）'`);
  await click('#disputes');
  await check(`q('items').textContent.includes('暂无和解方案') && q('items').textContent.includes('${attempt}')`);
  await click('#offerFilter');
  await check(`q('items').textContent.includes('暂无待回应')`);
  const counter = cli(['propose', attempt, '--after-id', objection.event_id, '--publisher-refund', '0', '--key', 'counter'], '', 'A');
  await click('#refresh');
  await check(`q('items').textContent.includes('暂无待回应')`);
  await click('#offerFilter');
  await check(`q('items').textContent.includes('等待对方回应')`);
  const refund = cli(['propose', attempt, '--after-id', counter.event_id, '--publisher-refund', '200', '--key', 'refund']);
  await click('#board');
  await check(`q('disputes').textContent === '接单异议（1 · 待回应 1）'`);
  await click('#disputes');
  await click('#offerFilter');
  await check(`q('items').textContent.includes('对方已提案') && q('listSummary').textContent.includes('待回应 1')`);
  await check(`!['private delivery', 'missing sources', '${refund.event_id}'].some(s => q('items').textContent.includes(s))`);
  await click('#items button');
  await check(`!q('settle').hidden && q('caseDetails').textContent.includes('接单者实收赏金 0 G · 退押 100 G')`);
  await click('#settle');
  assert.equal(cli(['outcomes']).items[0].publisher_refund_g, 200);
  await check(`q('disputes').textContent === '接单异议'`);

  // Opening a third party's disputed job must clear the previous private details.
  const privateCase = cli([...post, ...terms, '--key', 'private-case']);
  const privateWork = cli(['take', privateCase.task_id, '--version', '1', ...terms, '--key', 'private'], '', 'C').attempt_id;
  cli(['submit', privateWork, '--key', 'private-submit'], 'hidden delivery', 'C');
  const privateReason = cli(['dispute', privateWork, '--key', 'private-dispute'], 'yonder:hpke:v1:invalid');
  const hidden = cli(['propose', privateWork, '--after-id', privateReason.event_id, '--publisher-refund', '0', '--key', 'private-offer']);
  await click('#board');
  await click('.card');
  await check(`q('state').innerText === '异议中' && q('negotiation').hidden && !q('caseDetails').textContent && !q('body').textContent`);
  const third = cli(['show', privateCase.task_id], '', 'A');
  assert.ok(!third.submission && !third.dispute && !third.offer);
  await open(url);
  await click('#returning summary');
  await upload('key', `${root}/C/member.key`);
  await click('#enter');
  await click('.card');
  await check(`q('caseDetails').textContent.includes('${hidden.event_id}') && q('caseDetails').textContent.includes('疑似加密')`);
  await check(`!q('caseDetails').textContent.includes('yonder:hpke:') && q('settle').hidden && q('propose').hidden`);

  // A late submission cannot cross into the reopened version or carry over consent.
  const short = cli(['post', '短时翻译', '--criteria', 'Hello', '--reward', '10', '--deposit', '5',
    '--duration-seconds', '1', '--key', 'short'], '', 'D');
  await click('#board');
  await click('.card');
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('submit').hidden && q('taskId').textContent.includes('${short.task_id}')`);
  await evaluate(`q('submit').elements.body.value = '你好'`);
  await wait(1100);
  await click('#submit button');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  await click('#reload');
  await check(`q('taskId').textContent.includes('v2') && q('amounts').textContent.includes('赏金 15 G')`);
  await check(`!q('claim').hidden && !q('agreeTerms').checked && q('submit').hidden && !q('submit').elements.body.value`);
  assert.equal(cli(['attempts'], '', 'C').items[0].forfeit_g, 5);

  // The same worker retakes a timed-out job. An old child draft cannot charge the new attempt.
  const brief = ['--duration-seconds', '2', '--allow-subcontract'];
  const late = cli(['post', '限时组队', '--criteria', '翻译', '--reward', '10', '--deposit', '5', ...brief, '--key', 'late']);
  await click('#board');
  await click('.card');
  await click('#agreeTerms');
  await click('#take');
  await click('#subcontract');
  await evaluate(`const lateForm = q('post').elements;
    lateForm.title.value = '旧草稿'; lateForm.criteria.value = '检查'; lateForm.deposit_g.value = 5; lateForm.reward_g.value = 10`);
  await wait(2100);
  await until(() => cli(['show', late.task_id]).version === 2);
  const again = cli(['take', late.task_id, '--version', '2', ...brief, '--key', 'again'], '', 'C');
  const afterRetake = balance('C');
  await click('#post button');
  await check(`q('message').textContent.includes('本轮已超时') && !q('editor').hidden && q('retry').hidden`);
  assert.equal(balance('C'), afterRetake);
  assert.deepEqual(cli(['list', '--parent-attempt-id', again.attempt_id]).items, []);
  await click('#create');
  await check(`q('parentContext').hidden && !q('post').elements.title.value && !q('post').elements.criteria.value`);
});
