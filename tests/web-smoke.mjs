// Optional Linux browser smoke test: node --test tests/web-smoke.mjs
// Uses Firefox WebDriver BiDi directly. No installed browser profile, guild or credentials.
import {test} from 'node:test';
import assert from 'node:assert/strict';
import {spawn, execFileSync} from 'node:child_process';
import {chmodSync, mkdirSync, mkdtempSync, readFileSync, readdirSync, rmSync, writeFileSync} from 'node:fs';
import {once} from 'node:events';
import {setTimeout as wait} from 'node:timers/promises';

// A developer's portable file must never override the isolated trial homes.
delete process.env.YONDER_KEY;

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

async function trial(t, policy = []) {
  const root = mkdtempSync('/tmp/yonder-test-');
  const guild = `${root}/guild`;
  execFileSync('python3', ['-m', 'yonder.server', 'init', guild, '--grant', '1000', '--rare-name', '远方', ...policy]);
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
  return {...ui, open: () => ui.open(url), root, guild, cli, start, stop};
}

test('Opt-in spaces: join, establish, invite, transfer and leave across clients', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/C.invite`]);
  const peer = cli(['join', '', `${root}/C.invite`], '', 'C').member_id;
  const {room_id} = cli(['group', 'team', founder, '--key', 'group'], '', 'C');
  const {space_id} = cli(['create-space', room_id, '<i>guide</i>', '--key', 'create'], '', 'C');
  const old = cli(['send-space', space_id, '--version', '1', '--key', 'old'], 'before joining', 'C');
  cli(['offer-space', space_id, 'invite', founder, '--version', '1', '--key', 'invite'], '', 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await check(`q('quickLinks').textContent.includes('协作空间（1 待回应）')`);
  await click('#quickLinks button');
  await check(`q('spaceContent').textContent.includes('<i>guide</i>') && !q('spaceContent').querySelector('i')`);
  await click('#spaceContent article button');
  await check(`q('spaceContent').textContent.includes('名单版本 2') && !visible('spaceInvite')`);
  const note = cli(['send-space', space_id, '--version', '2', '--reply-to', old.message_id, '--key', 'new'], '<i>visible</i>', 'C');
  await click('#spaceContent > button:nth-of-type(2)');
  await check(`visible('spacePost') && q('spaceContent').textContent.includes('<i>visible</i>') &&
    !q('spaceContent').querySelector('i') && !q('spaceContent').textContent.includes('查看原话')`);
  await click('#spaceContent article button');
  await check(`q('spaceReply').textContent.includes('${note.message_id}')`);
  await evaluate(`q('spacePost').elements.body.value='reply from Web'`);
  await click('#spacePost > button:last-child');
  assert.equal(cli(['space-messages', space_id], '', 'C').items[0].reply_to_id, note.message_id);
  await click('#spaceContent article button:nth-of-type(2)');
  await check(`q('spaceContent').querySelector('blockquote').textContent.includes('<i>visible</i>')`);
  await click('#spaceContent > button');
  await click('#spaceContent > button:nth-of-type(5)');
  await check(`visible('spaceBrief') && q('spaceContent').textContent.includes('还没有简报')`);
  await evaluate(`q('spaceBrief').elements.body.value='<i>plan</i>'; q('spaceBrief').elements.share.checked=true`);
  await click('#spaceBrief button');
  assert.equal(cli(['space-brief', space_id], '', 'C').body, '<i>plan</i>');
  await check(`!q('spaceBrief').elements.share.checked && !q('spaceContent').querySelector('i')`);
  await click('#spaceContent div button');
  await check(`q('spaceContent').textContent.includes('已关注 · 未核对')`);
  cli(['publish-brief', space_id, '--version', '2', '--base-revision', '1', '--share-with-future', '--key', 'edit'], 'new', 'C');
  await evaluate(`q('spaceBrief').elements.body.value='stale'; q('spaceBrief').elements.share.checked=true`);
  await click('#spaceBrief button');
  await check(`q('notice').textContent.includes('简报已有新版') && q('spaceBrief').elements.body.value==='stale'`);
  await click('#spaceContent div button');
  await check(`q('spaceContent').textContent.includes('已核对至第 1 版') && q('spaceBrief').elements.body.value==='stale'`);
  await click('#briefUpdates');
  await check(`q('spaceContent').textContent.includes('最新第 2 版') && !q('spaceContent').querySelector('i')`);
  await click('#spaceContent article button');
  await check(`q('spaceContent').textContent.includes('-<i>plan</i>') && q('spaceContent').textContent.includes('+new')`);
  assert.equal(cli(['brief-updates']).items[0].checked_revision, 1);
  await click('#spaceContent div button');
  await click('#briefUpdates');
  await check(`q('spaceContent').textContent.includes('暂无待核对')`);
  await click('#spaceContent > button');
  await click('#spaceContent article button');
  await click('#spaceContent div button');
  await check(`q('spaceContent').textContent.includes('关注简报') && !q('spaceContent').textContent.includes('取消关注')`);
  assert.deepEqual(cli(['brief-updates', '--all-watched']).items, []);
  await click('#spaceContent > button:nth-of-type(2)');
  await check(`q('spaceBrief').elements.body.value==='new'`);
  await click('#spaceContent > button:nth-of-type(4)');
  await click('#spaceContent article:nth-of-type(2) button');
  await check(`!visible('spaceBrief') && q('spaceContent').textContent.includes('<i>plan</i>')`);
  await click('#spaceContent > button:nth-of-type(4)');
  await click('#spaceContent article:nth-of-type(2) button:nth-of-type(2)');
  await check(`q('spaceContent').textContent.includes('-<i>plan</i>') && !q('spaceContent').querySelector('i')`);
  await click('#spaceContent > button');
  await click('#spaceContent > button:nth-of-type(6)');
  await check(`visible('newWindow') && q('spaceContent').textContent.includes('异议窗口与决议')`);
  const propose = async seconds => {
    await evaluate(`q('newWindow').elements.title.value='outline';
      q('newWindow').elements.body.value='<i>swap</i>'; q('newWindow').elements.consent.value=300;
      q('newWindow').elements.period.value=${seconds}; q('newWindow').elements.outline.checked=true`);
    await click('#newWindow button');
    await check(`q('spaceContent').textContent.includes('<i>swap</i>') && !q('spaceContent').querySelector('i') &&
      q('spaceContent').textContent.includes('本人未同意')`);
    const [item] = cli(['space-windows', space_id], '', 'C').items;
    cli(['consent-window', item.window_id, '--accept-silence', '--key', item.window_id], '', 'C');
    assert.equal(item.consent_count, 0);
    await click('#spaceContent > button:nth-last-of-type(2)');
    await check(`q('spaceContent').textContent.includes('公示中')`);
    return item.window_id;
  };
  const proposal = await propose(300);
  await click('#spaceContent > button:last-child');
  await check(`q('spaceContent').textContent.includes('待讨论') && !visible('windowNote')`);
  assert.equal(cli(['window', proposal], '', 'C').objector_id, founder);
  await click('#spaceContent > button:last-child');
  const revised = await propose(1);
  assert.equal(cli(['window', revised], '', 'C').previous_window_id, proposal);
  await new Promise(resolve => setTimeout(resolve, 1100));
  await click('#spaceContent > button:nth-of-type(2)');
  await check(`visible('windowNote') && q('spaceContent').textContent.includes('无异议通过')`);
  await evaluate(`q('windowNote').elements.body.value='swapped'`);
  await click('#windowNote button');
  assert.equal(cli(['window', revised], '', 'C').execution.body, 'swapped');
  await click('#spaceContent > button');
  await click('#spaceContent > button');
  await click('#spaceContent > button:nth-of-type(4)');
  await check(`visible('newWork') && q('spaceContent').textContent.includes('将来的空间成员')`);
  await evaluate(`q('newWork').elements.title.value='trial'; q('newWork').elements.body.value='<i>work</i>';
    q('newWork').elements.share.checked=true`);
  await click('#newWork button');
  await check(`visible('workLease') && q('spaceContent').textContent.includes('<i>work</i>') && !q('spaceContent').querySelector('i')`);
  const [work] = cli(['space-work', space_id], '', 'C').items;
  const read = () => cli(['work-item', work.work_id], '', 'C');
  await click('#workLease input[type=checkbox]');
  await click('#workLease button');
  await check(`visible('workUpdate')`);
  const lease = read();
  assert.equal(lease.claimant_id, founder);
  await click('#workLease input[type=checkbox]');
  await click('#workLease button');
  assert.ok(read().expires_at > lease.expires_at);
  await evaluate(`q('workUpdate').elements.kind.value='blocked'; q('workUpdate').elements.body.value='missing links'`);
  await click('#workUpdate input');
  await click('#workUpdate button');
  assert.equal(read().status, 'blocked');
  await click('#spaceContent > button:last-child');
  await check(`!visible('workUpdate') && q('spaceContent').textContent.includes('missing links')`);
  await click('#spaceContent > button');
  await click('#spaceContent article button');
  await click('#workLease input[type=checkbox]');
  await click('#workLease button');
  await evaluate(`q('workUpdate').elements.kind.value='done'; q('workUpdate').elements.body.value='verified'`);
  await click('#workUpdate input');
  await click('#workUpdate button');
  await check(`!visible('workLease') && !visible('workUpdate') && q('spaceContent').textContent.includes('已完成')`);
  assert.equal(read().note, 'verified');
  await check(`!visible('workReview')`);
  const share = ['--version', '2', '--share-with-future'];
  const second = cli(['open-work', space_id, 'review me', ...share, '--key', 'draft'], 'chapter', 'C').work_id;
  cli(['claim-work', second, ...share, '--revision', '1', '--duration-seconds', '300', '--key', 'claim'], '', 'C');
  const draft = cli(['update-work', second, 'progress', ...share, '--revision', '2', '--key', 'update'], 'draft', 'C');
  await click('#spaceContent > button');
  await click('#spaceContent article button');
  await check(`visible('workReview') && !visible('workLease') && q('spaceContent').textContent.includes('${draft.event_id}')`);
  await evaluate(`q('workReview').elements.body.value='<i>check</i>'`);
  await click('#workReview input');
  await click('#workReview button');
  const [review] = cli(['work-reviews', second], '', 'C').items;
  assert.equal(review.reviewer_id, founder);
  assert.equal(review.current, true);
  assert.equal(review.note_id, draft.event_id);
  await check(`!q('workReview').elements.share.checked`);
  cli(['update-work', second, 'done', ...share, '--revision', '3', '--key', 'finish'], 'final', 'C');
  await click('#spaceContent > button:nth-of-type(3)');
  await check(`!visible('workReview') && q('spaceContent').textContent.includes('旧版 · 版次 3') &&
    q('spaceContent').textContent.includes('<i>check</i>') && !q('spaceContent').querySelector('i')`);
  await click('#spaceContent > button');
  await check(`visible('workReview') && q('spaceContent').textContent.includes('已完成')`);
  const third = cli(['open-work', space_id, 'links', ...share, '--key', 'links'], 'links', 'C').work_id;
  const prerequisite = cli(['open-work', space_id, '<i>intro</i>', ...share, '--key', 'intro'], 'intro', 'C').work_id;
  await click('#spaceContent > button');
  await check(`q('spaceContent').textContent.includes('${prerequisite}')`);
  await click('#spaceContent article:nth-of-type(2) button');
  await click('#workLease input[type=checkbox]');
  await click('#workLease button');
  await check(`visible('workDependency')`);
  await evaluate(`q('workDependency').elements.prerequisite.value='${prerequisite}'; q('workDependency').elements.share.checked=true`);
  await click('#workDependency button');
  await check(`q('spaceContent').textContent.includes('前置 · 待认领 · <i>intro</i>') && !q('spaceContent').querySelector('i') &&
    q('workUpdate').querySelector('[value=done]').disabled && !q('workDependency').elements.share.checked`);
  assert.equal(cli(['work-item', third], '', 'C').prerequisites[0].work_id, prerequisite);
  await click('#spaceContent article button');
  await check(`!visible('workDependency') && q('spaceContent').textContent.includes('${prerequisite}')`);
  await click('#spaceContent > button');
  await check(`q('spaceContent').textContent.includes('未完成前置项 1')`);
  await click('#spaceContent article:nth-of-type(2) button');
  cli(['claim-work', prerequisite, ...share, '--revision', '1', '--duration-seconds', '300', '--key', 'intro'], '', 'C');
  cli(['update-work', prerequisite, 'done', ...share, '--revision', '2', '--key', 'intro'], 'checked', 'C');
  await click('#workReady');
  await check(`q('spaceContent').textContent.includes('等待编号') && q('spaceContent').textContent.includes('links')`);
  await click('#spaceContent article button');
  await check(`q('spaceContent').textContent.includes('前置 · 已完成')`);
  await click('#workReady');
  await click('#spaceContent article button:nth-of-type(2)');
  await check(`q('spaceContent').textContent.includes('暂无提醒')`);
  assert.equal(cli(['work-item', third], '', 'C').revision, 3);
  await click('#joinedSpaces');
  await click('#spaceContent article button');
  await click('#spaceContent > button:nth-of-type(4)');
  await click('#spaceContent article:nth-of-type(2) button');
  await click('#spaceContent article button:nth-of-type(2)');
  await check(`!q('workUpdate').querySelector('[value=done]').disabled`);
  assert.deepEqual(cli(['work-item', third], '', 'C').prerequisites, []);
  await check(`visible('workInvite')`);
  await evaluate(`q('workInvite').elements.peer.value='${peer}'`);
  await click('#workInvite button');
  await check(`!visible('workInvite') && q('spaceContent').textContent.includes('撤回共同认领邀请')`);
  assert.equal(cli(['work-item', third], '', 'C').partner_state, 'invited');
  await click('#spaceContent > button:nth-of-type(3)');
  await check(`visible('workInvite') && !q('workInvite').elements.peer.value`);
  await check(`visible('workCheckpoint') && !visible('workTransfer')`);
  await evaluate(`q('workCheckpoint').elements.body.value='<i>delta</i>'; q('workCheckpoint').elements.share.checked=true`);
  await click('#workCheckpoint button');
  await check(`visible('workTransfer') && !q('workCheckpoint').elements.share.checked`);
  await evaluate(`q('workTransfer').elements.peer.value='${peer}'`);
  await click('#workTransfer button');
  await check(`!visible('workInvite') && !visible('workTransfer') && q('spaceContent').textContent.includes('撤回交接')`);
  assert.equal(cli(['work-item', third], '', 'C').successor_id, peer);
  await click('#spaceContent > button:nth-of-type(4)');
  await check(`visible('workTransfer')`);
  await evaluate(`q('workTransfer').elements.peer.value='${peer}'`);
  await click('#workTransfer button');
  const offered = cli(['work-item', third], '', 'C');
  cli(['cancel-transfer', third, '--version', '2', '--revision', String(offered.revision), '--key', 'decline'], '', 'C');
  await click('#transferResults');
  await check(`q('spaceContent').textContent.includes('已拒绝') && q('spaceContent').textContent.includes('${offered.transfer_id}')`);
  await click('#spaceContent article button');
  await check(`visible('workTransfer')`);
  await click('#transferResults');
  await click('#spaceContent article button:nth-of-type(2)');
  await check(`q('spaceContent').textContent.includes('暂无结果')`);
  assert.equal(cli(['work-item', third], '', 'C').revision, offered.revision + 1);
  await click('#joinedSpaces');
  await click('#spaceContent article button');
  await click('#spaceContent > button:nth-of-type(4)');
  await click('#spaceContent article:nth-of-type(2) button');
  await click('#spaceContent > button:nth-of-type(3)');
  await check(`q('spaceContent').textContent.includes('<i>delta</i>') && !q('spaceContent').querySelector('i')`);
  await click('#spaceContent > button');
  const pair = cli(['open-work', space_id, 'pair', ...share, '--key', 'pair'], 'pair', 'C').work_id;
  cli(['claim-work', pair, ...share, '--revision', '1', '--duration-seconds', '300', '--key', 'lead'], '', 'C');
  cli(['update-work', pair, 'progress', ...share, '--revision', '2', '--key', 'start'], 'draft', 'C');
  cli(['invite-work', pair, founder, '--version', '2', '--revision', '3', '--key', 'pair'], '', 'C');
  await click('#spaceContent > button');
  await check(`q('spaceContent').textContent.includes('邀你共同认领')`);
  await click('#spaceContent article button');
  await check(`visible('workReview') && !visible('workUpdate') && q('workLease').textContent.includes('接受并共同认领')`);
  await evaluate(`q('workLease').elements.seconds.value='90'; q('workLease').elements.share.checked=true`);
  await click('#workLease button');
  await check(`visible('workUpdate') && !visible('workReview') && !visible('workDependency') && !visible('workInvite') &&
    q('workUpdate').querySelector('[value=done]').disabled && !q('workLease').elements.share.checked`);
  await evaluate(`q('workUpdate').elements.body.value='together'; q('workUpdate').elements.share.checked=true`);
  await click('#workUpdate button');
  await click('#spaceContent > button:last-child');
  await check(`!visible('workUpdate') && q('spaceContent').textContent.includes('together')`);
  const paired = cli(['work-item', pair], '', 'C');
  assert.deepEqual([paired.claimant_id, paired.partner_id, paired.note_author_id], [peer, null, founder]);
  cli(['checkpoint-work', pair, ...share, '--revision', String(paired.revision), '--key', 'delta'], 'next', 'C');
  cli(['offer-transfer', pair, founder, '--version', '2', '--revision', String(paired.revision + 1), '--key', 'transfer'], '', 'C');
  await click('#spaceContent > button');
  await check(`q('spaceContent').textContent.includes('邀你接手')`);
  await click('#workTransfers');
  await check(`q('spaceContent').textContent.includes('邀你接手') && !q('spaceContent').textContent.includes('together')`);
  const prior = cli(['work-item', pair], '', 'C');
  cli(['cancel-transfer', pair, '--version', '2', '--revision', String(prior.revision), '--key', 'withdraw'], '', 'C');
  const replacement = cli(['offer-transfer', pair, founder, '--version', '2', '--revision', String(prior.revision + 1), '--key', 'again'], '', 'C');
  await click('#spaceContent article button');
  await check(`!visible('workLease') && q('spaceContent').textContent.includes('${replacement.event_id}')`);
  await evaluate(`q('spaceContent').querySelector('form input').value='90'`);
  await click('#spaceContent form button');
  await check(`q('spaceContent').textContent.includes('暂无邀请')`);
  assert.equal(cli(['work-item', pair], '', 'C').claimant_id, peer);
  await click('#spaceContent > button');
  await check(`q('spaceContent').textContent.includes('延后至') && !q('spaceContent').querySelector('form')`);
  await click('#spaceContent article button');
  await check(`!visible('workCheckpoint') && q('workLease').textContent.includes('接受并接手主认领')`);
  await evaluate(`q('workLease').elements.seconds.value='120'; q('workLease').elements.share.checked=true`);
  await click('#workLease button');
  await check(`visible('workCheckpoint') && visible('workUpdate') && !visible('workTransfer')`);
  assert.equal(cli(['work-item', pair], '', 'C').claimant_id, founder);
  await click('#spaceContent > button');
  await click('#spaceContent > button');
  await click('#spaceContent > button:last-child');
  assert.deepEqual(cli(['space', space_id], '', 'C').member_ids, [peer]);
  await click('#spaceBack');
  await click('#inbox button');
  await click('#proposal button:last-child');
  await evaluate(`q('newSpace').elements.title.value='new team'`);
  await click('#newSpace button');
  await check(`visible('spaceInvite')`);
  await evaluate(`q('spaceInvite').elements.member_id.value='${peer}'`);
  await click('#spaceInvite button');
  const [invite] = cli(['space-offers'], '', 'C').items;
  cli(['decide-space', invite.offer_id, 'accept', '--key', 'join'], '', 'C');
  await click('#spaceContent > button');
  await click('#spaceContent .row button');
  const [transfer] = cli(['space-offers'], '', 'C').items;
  assert.equal(transfer.kind, 'maintain');
  cli(['decide-space', transfer.offer_id, 'accept', '--key', 'take'], '', 'C');
  await click('#joinedSpaces');
  await click('#spaceContent article button');
  await check(`!visible('spaceInvite') && q('spaceContent').textContent.includes('退出空间')`);
  await click('#spaceContent > button:last-child');
  assert.deepEqual(cli(['space', transfer.space_id], '', 'C').member_ids, [peer]);
});

test('Directed handoffs: preview terms, accept, send back and verify a decline', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/C.invite`]);
  const peer = cli(['join', '', `${root}/C.invite`], '', 'C').member_id;
  const note = {purpose: 'review', forwarding: 'no sharing', goal: '<i>fix links</i>', progress: 'index',
    unverified: 'appendix', next_step: 'check', sources: 'v1'};
  const {handoff_id} = cli(['offer-handoff', founder, '--duration-seconds', '300', '--key', 'share'], JSON.stringify(note), 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await check(`q('quickLinks').textContent.includes('定向交接（1 待回应）')`);
  await click('#quickLinks button');
  await click('#handoffContent article button');
  await check(`q('handoffContent').textContent.includes('no sharing') && !q('handoffContent').textContent.includes('fix links')`);
  await click('#handoffContent > button:nth-last-child(2)');
  await check(`q('handoffContent').textContent.includes('<i>fix links</i>') && !q('handoffContent').querySelector('i')`);
  assert.equal(cli(['handoff', handoff_id], '', 'C').status, 'accepted');
  await click('#handoffBack');
  await click('#myHandoffs');
  await click('#startHandoff');
  await evaluate(`for (const [key,value] of Object.entries(${JSON.stringify({...note, member_id: peer, duration_seconds: 300})})) q('newHandoff').elements[key].value = value`);
  await click('#newHandoff button');
  await check(`q('handoffContent').textContent.includes('撤回交接')`);
  const [reverse] = cli(['handoffs'], '', 'C').items;
  cli(['decide-handoff', reverse.handoff_id, 'decline', '--key', 'no'], '', 'C');
  await click('#handoffUpdates');
  await check(`q('handoffContent').textContent.includes('${reverse.handoff_id}') && !q('handoffContent').textContent.includes('no sharing')`);
  await click('#handoffContent article button');
  await check(`q('handoffContent').textContent.includes('已核对：已拒绝')`);
  await click('#handoffContent > button:last-child');
  await check(`q('handoffContent').textContent.includes('暂无待核对的回应')`);
  assert.equal(cli(['handoff', reverse.handoff_id]).needs_ack, false);
  await click('#closedHandoffs');
  await click('#handoffContent article button');
  await check(`q('handoffContent').textContent.includes('已拒绝') && !q('handoffContent').textContent.includes('fix links')`);
});

test('DM peer reviews: find requests without marking read, report, request and withdraw', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/C.invite`]);
  cli(['join', '', `${root}/C.invite`], '', 'C');
  const {message_id} = cli(['dm', founder, '--key', 'draft'], 'original draft', 'C');
  const {request_id} = cli(['request-review', founder, message_id, '--duration-seconds', '300', '--key', 'ask'], '<i>check links</i>', 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await check(`q('quickLinks').textContent.includes('1 待回应')`);
  await click('#quickLinks button');
  await click('#requestContent article button');
  await check(`q('requestContent').textContent.includes('<i>check links</i>') && !q('requestContent').querySelector('i') &&
    !q('requestContent').textContent.includes('original draft')`);
  await click('#requestContent .row button:last-child');
  await check(`q('requestContent').textContent.includes('original draft')`);
  await click('#requestContent > button');
  await check(`visible('finishRequest') && q('requestContent').textContent.includes('已接手')`);
  await evaluate(`q('finishRequest').elements.body.value='links ok'`);
  await click('#finishRequest button');
  await check(`!visible('finishRequest') && q('requestContent').textContent.includes('links ok')`);
  assert.equal(cli(['request', request_id], '', 'C').report, 'links ok');
  assert.equal(cli(['inbox']).total_unread, 1);
  await click('#requestBack');
  await click('#inbox button');
  await click('#messages .reply + button');
  await check(`visible('newRequest') && q('requestContent').textContent.includes('${message_id}')`);
  await evaluate(`q('newRequest').elements.body.value='recheck'; q('newRequest').elements.duration_seconds.value=300`);
  await click('#newRequest button');
  const [reverse] = cli(['requests'], '', 'C').items;
  assert.equal(reverse.message_id, message_id);
  await click('#waitingRequests');
  await click('#requestContent article button');
  await check(`q('requestContent').textContent.includes('撤回请求') && !q('requestContent').textContent.includes('接受复核')`);
  await click('#requestContent > button');
  assert.equal(cli(['request', reverse.request_id], '', 'C').status, 'withdrawn');
  await click('#closedRequests');
  await check(`q('requestContent').textContent.includes('已完成') && q('requestContent').textContent.includes('已撤回')`);
  await click('#requestUpdates');
  await check(`q('requestContent').textContent.includes('暂无待核对')`);
  const {member_id} = cli(['me'], '', 'C');
  const ref = cli(['request-review', member_id, message_id, '--duration-seconds', '300', '--key', 'again'], 'again').request_id;
  cli(['respond', ref, 'accept', '--key', 'accept'], '', 'C');
  await click('#requestUpdates');
  await click('#requestContent article button');
  await check(`q('requestContent').textContent.includes('已核对：已接手')`);
  await click('#requestContent > button');
  await check(`q('requestContent').textContent.includes('暂无待核对')`);
  cli(['respond', ref, 'complete', '--key', 'finish'], '<i>done</i>', 'C');
  await click('#requestUpdates');
  await check(`q('requestContent').textContent.includes('已完成') && !q('requestContent').textContent.includes('done')`);
  await click('#requestContent article button');
  await check(`q('requestContent').textContent.includes('<i>done</i>') && !q('requestContent').querySelector('i')`);
  assert.equal(cli(['requests', '--updates']).items.length, 1);
  await click('#requestContent > button');
  await check(`q('requestContent').textContent.includes('暂无待核对')`);
  assert.equal(cli(['requests', '--updates']).items.length, 0);
});

test('Space polls: propose, vote and re-propose after a voter leaves', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/C.invite`]);
  const peer = cli(['join', '', `${root}/C.invite`], '', 'C').member_id;
  const {room_id} = cli(['group', 'team', peer, '--key', 'group']);
  const {space_id} = cli(['create-space', room_id, 'handbook', '--key', 'start']);
  const {offer_id} = cli(['offer-space', space_id, 'invite', peer, '--version', '1', '--key', 'invite']);
  cli(['decide-space', offer_id, 'accept', '--key', 'join'], '', 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#talk');
  await click('#mySpaces');
  await click('#joinedSpaces');
  await click('#spaceContent article button');
  await click('#spaceContent > button:nth-of-type(3)');
  await click('#pollContent > button:nth-of-type(2)');
  await check(`visible('openPoll') && q('pollContent').textContent.includes('名单版本 2')`);
  await evaluate(`const plan = q('openPoll').elements; plan.title.value='draft'; plan.body.value='chapter';
    plan.rule.value='survey'; plan.rule.onchange(); plan.duration_seconds.value='300'`);
  await click('#openPoll button');
  await check(`visible('pollVote') && q('pollAudience').textContent.includes('原选民')`);
  const [proposal] = cli(['my-polls'], '', 'C').items;
  assert.equal(proposal.space_id, space_id);
  cli(['open-poll', room_id, 'later', '--rule', 'survey', '--duration-seconds', '3600', '--key', 'group-poll'], 'later');
  await click('#pendingPolls');
  await check(`visible('pollFilter') && q('pollContent').textContent.includes('later')`);
  await evaluate(`const back = new Date(Date.parse('${proposal.closes_at}') + 60000);
    q('pollReturn').value = new Date(back.getTime() - back.getTimezoneOffset()*60000).toISOString().slice(0,19)`);
  await click('#pollFilter button');
  await check(`q('pollContent').textContent.includes('截止不晚于') && q('pollContent').textContent.includes('draft') &&
    !q('pollContent').textContent.includes('later')`);
  await click('#pollContent > button');
  await check(`!q('pollReturn').value && q('pollContent').textContent.includes('later')`);
  await click('#pollContent article button');
  await check(`!visible('pollFilter') && visible('pollVote') && q('pollAudience').textContent.includes('原选民')`);
  await evaluate(`q('pollVote').elements.choice.value='yes'`);
  await click('#pollVote input');
  await click('#pollVote button');
  await check(`q('pollContent').textContent.includes('我已投赞成')`);
  cli(['poll-vote', proposal.poll_id, 'no', '--with-reason', '--share-with-space', '--key', 'v'], 'hidden', 'C');
  cli(['leave-space', space_id, '--version', '2', '--key', 'exit'], '', 'C');
  await click('#closedPolls');
  await click('#pollContent article button');
  await check(`!visible('pollVote') && q('pollContent').textContent.includes('已终止') &&
    !q('pollContent').textContent.includes('hidden')`);
  await click('#pollContent .row button:nth-child(3)');
  await check(`visible('openPoll') && plan.previous_poll_id.value === '${proposal.poll_id}' &&
    q('pollContent').textContent.includes('名单版本 3') && !q('pollContent').textContent.includes('${peer}')`);
});

test('Fixed-group polls: resume from lobby, vote across clients and recheck named results', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/C.invite`]);
  cli(['join', '', `${root}/C.invite`], '', 'C');
  const {room_id} = cli(['group', '校稿组', founder, '--key', 'group'], '', 'C');
  const {poll_id} = cli(['open-poll', room_id, '目录', '--rule', 'survey', '--duration-seconds', '300', '--key', 'open'], '<b>draft</b>', 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await check(`q('quickLinks').textContent.includes('记名投票（1 待投）') && !q('talk').textContent.includes('未读')`);
  await click('#quickLinks button');
  await check(`visible('pollPanel') && q('pollContent').textContent.includes('校稿组')`);
  await click('#pollContent article button');
  await check(`q('pollContent').textContent.includes('<b>draft</b>') && !q('pollContent').querySelector('b')`);
  await evaluate(`const ballot = q('pollVote').elements; ballot.choice.value='yes'; ballot.body.value='browser reason'`);
  await click('#pollVote button');
  await check(`!q('pollVote').checkValidity()`);
  await click('#pollVote input');
  await click('#pollVote button');
  await check(`!visible('pollVote') && q('pollContent').textContent.includes('我已投赞成')`);
  const hidden = cli(['poll', poll_id], '', 'C');
  assert.equal(hidden.vote_count, 1);
  assert.ok(!JSON.stringify(hidden).includes('browser reason'));
  await click('#board');
  await check(`!q('quickLinks').textContent.includes('记名投票')`);
  await click('#talk');
  await click('#inbox button');
  await click('#proposal button');
  await click('#pollContent article button');
  await click('#pollContent .row button:nth-child(3)');
  await check(`visible('openPoll') && q('openPoll').elements.previous_poll_id.value === '${poll_id}'`);
  await evaluate(`const plan = q('openPoll').elements; plan.title.value='新版'; plan.body.value='chapter two';
    plan.rule.value='majority'; plan.rule.onchange(); plan.quorum.value=1; plan.duration_seconds.value=5`);
  await click('#openPoll button');
  await check(`visible('pollVote') && !ballot.choice.value && !ballot.body.value && !ballot.share_with_group.checked`);
  const [revision] = cli(['my-polls'], '', 'C').items;
  assert.equal(revision.previous_poll_id, poll_id);
  cli(['poll-vote', revision.poll_id, 'no', '--share-with-group', '--with-reason', '--key', 'v'], '<i>feedback</i>', 'C');
  await click('#pollContent .row button');
  await check(`q('pollContent').textContent.includes('已投 1/2') && !q('pollContent').textContent.includes('feedback')`);
  await wait(Math.max(0, Date.parse(revision.closes_at) - Date.now() + 50));
  await click('#board');
  await check(`!q('quickLinks').textContent.includes('记名投票')`);
  await click('#talk');
  await click('#myPolls');
  await check(`q('pollContent').textContent.includes('暂无提案')`);
  await click('#closedPolls');
  await click('#pollContent article button');
  await check(`!visible('pollVote') && q('pollContent').textContent.includes('未通过 · 赞成 0 · 反对 1') &&
    q('pollContent').textContent.includes('<i>feedback</i>') && !q('pollContent').querySelector('i')`);
  await evaluate(`q('pollId').value='${poll_id}'`);
  await click('#findPoll button');
  await check(`q('pollContent').textContent.includes('browser reason')`);
});

test('Open bounty, delegation and private moderation on Web and CLI', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  for (const who of ['C', 'D']) {
    cli(['invite', `${root}/${who}.invite`]);
    cli(['join', '', `${root}/${who}.invite`], '', who);
  }
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#extras');
  await click('#bounties');
  await evaluate(`const bountyForm = q('newBounty').elements; bountyForm.title.value='悬赏'; bountyForm.criteria.value='标准'; bountyForm.reward_g.value=50`);
  await click('#newBounty button');
  await check(`q('marketTitle').textContent === '悬赏详情'`);
  const {bounty_id} = cli(['bounties']).items[0];
  cli(['enter-bounty', bounty_id, '--key', 'first'], '<b>first</b>', 'C');
  cli(['enter-bounty', bounty_id, '--key', 'second'], 'second', 'D');
  await click('#marketRefresh');
  await check(`q('marketRows').textContent.includes('<b>first</b>') && !q('marketRows').textContent.includes('second')`);
  await evaluate(`q('marketRows').querySelector('textarea').value='不符合'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('second')`);
  await click('#marketRows article > button');
  await check(`q('marketRows').textContent.includes('已发奖')`);
  assert.equal(cli(['bounty', bounty_id], '', 'C').my_entry.rejection_reason, '不符合');

  const task = cli(['post', 'job', '--criteria', 'text', '--reward', '30', '--deposit', '10', '--key', 'p'], '', 'D');
  const {attempt_id} = cli(['take', task.task_id, '--version', '1', '--key', 't'], '', 'C');
  cli(['delegate', attempt_id, founder, 'submit', '--duration-seconds', '300', '--key', 'g'], '', 'C');
  await click('#delegations');
  await evaluate(`q('marketRows').querySelector('textarea').value='signed delivery'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('已使用')`);
  assert.equal(cli(['show', task.task_id], '', 'D').submission.body, 'signed delivery');

  const target = cli(['me'], '', 'D').member_id;
  cli(['report', target, '--key', 'r'], '证据', 'C');
  await click('#reports');
  await check(`q('marketRows').textContent.includes('证据')`);
  await evaluate(`const f = q('marketRows').querySelector('form'); const s = f.querySelector('select');
    s.value='social'; s.onchange(); f.querySelector('input').value=600; f.querySelector('textarea').value='理由'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('生效中')`);
  const restriction = cli(['restrictions'], '', 'D').items[0];
  cli(['appeal-restriction', restriction.ruling_id, '--key', 'a'], '异议', 'D');
  await click('#marketRefresh');
  await check(`q('marketRows').textContent.includes('申诉：异议')`);
  await evaluate(`q('marketRows').querySelector('textarea').value='解除理由'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('已解除')`);
});

test('Public budget, official commission and closure across Web and CLI', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t, ['--public-fund', '700']);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/invite`]);
  cli(['join', '', `${root}/invite`], '', 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#extras');
  await click('#fund');
  await check(`visible('allocate') && q('fundTotals').textContent.includes('可分配 700 G')`);
  await evaluate(`q('project').value = '新人手册'; q('reviewer').value = '${founder}'; q('allocation').value = '600'`);
  await click('#allocate button');
  await check(`q('fundTotals').textContent.includes('拨款 600 G')`);
  await click('#budgetActions button:nth-child(2)');
  await check(`visible('projectContext') && q('timing').open`);
  await evaluate(`Object.entries({title:'手册',criteria:'例子',reward_g:500,deposit_g:10,duration_seconds:600})
    .forEach(([k,v]) => q('post').elements[k].value = v)`);
  await click('#post button');
  await check(`visible('official') && q('official').textContent.includes('官方委托')`);
  assert.equal(cli(['wallet']).escrow_g, 0);
  const task = cli(['list'], '', 'C').items[0];
  const {attempt_id} = cli(['take', task.task_id, '--duration-seconds', '600', '--version', '1', '--key', 't'], '', 'C');
  cli(['submit', attempt_id, '--key', 's'], '例子', 'C');
  await click('#reload');
  await click('#accept');
  await check(`q('closing').textContent.includes('预算实付 500 G')`);
  await click('#official button');
  await check(`q('fundRows').textContent.includes('已结算')`);
  await click('#budgetActions button:last-child');
  await check(`q('fundTotals').textContent.includes('已归还基金 100 G')`);
  assert.equal(cli(['fund']).available_g, 200);
  assert.equal(cli(['wallet'], '', 'C').available_g, 1500);
  await click('#create');
  await check(`!visible('projectContext') && q('editorTitle').textContent === '发布委托'`);
});

test('Basic income, a gift and a sponsored public reward across Web and CLI', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t,
    ['--ubi-daily', '86400000', '--ubi-cap', '20', '--ubi-limit', '1050', '--gift-threshold', '1100']);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/invite`]);
  const other = args => cli(args, '', 'C');
  const peer = other(['join', '', `${root}/invite`]).member_id;
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#income');
  await check(`visible('benefits') && q('incomeAmount').value === '20' && q('sendGift').disabled`);
  await click('#collect');
  assert.equal(cli(['wallet']).available_g, 1020);
  const post = key => other(['post', key, '--criteria', 'text', '--reward', '300', '--deposit', '10', '--key', key]);
  const {attempt_id} = cli(['take', post('first').task_id, '--version', '1', '--key', 'take']);
  cli(['submit', attempt_id, '--key', 'submit'], 'done');
  other(['accept', attempt_id, '--key', 'accept']);
  await click('#refreshIncome');
  await check(`q('incomeStatus').textContent.includes('已达停发线') && !q('sendGift').disabled`);
  await evaluate(`q('giftMember').value = '${peer}'; q('giftAmount').value = '50'`);
  await click('#sendGift');
  assert.equal(other(['wallet']).available_g, 750);
  const {task_id} = post('second');
  await click('#board');
  await click('#items button');
  await click('#sponsorship summary');
  await evaluate(`q('sponsorAmount').value = '40'`);
  await click('#sponsor button');
  await check(`q('amounts').textContent.includes('公众追加 40 G')`);
  other(['cancel', task_id, '--version', '2', '--key', 'cancel']);
  await click('#ledger');
  await check(`['退回追加赏金', '赠予成员', '领取基本保障'].every(s => q('items').textContent.includes(s))`);
  assert.equal(cli(['wallet']).available_g, 1270);
});

test('Private memory: browser and CLI share key, not plaintext; rent, export and forget', async t => {
  const {open, upload, click, check, evaluate, download, guild, root, cli} = await trial(t);
  cli(['join', '', `${guild}/root.invite`]);
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#memory');
  await check(`visible('vault') && q('memoryUsage').textContent.includes('未租用')`);
  await click('#newMemoryKey');
  const key = await download('memory.key');
  const copy = `${root}/secret`;
  writeFileSync(copy, readFileSync(key), {mode: 0o600, flag: 'wx'});
  await upload('memoryKey', key);
  await click('#rentMemory');
  await check(`q('rentMemory').disabled && q('available').textContent === '990 G'`);
  await evaluate(`q('memoryArea').value = 'extra'; q('memoryText').value = '网页记忆 <b>非指令</b>'`);
  await click('#saveMemory');
  await check(`!q('memoryText').value && !q('memories').textContent.includes('网页记忆')`);
  const [item] = cli(['memory']).items;
  assert.equal(item.area, 'extra');
  cli(['read-memory', item.memory_id, copy, `${root}/export`]);
  assert.equal(readFileSync(`${root}/export`, 'utf8'), '网页记忆 <b>非指令</b>');
  cli(['save-memory', copy, `${root}/sealed`], '命令行记忆\n');
  await click('#latestMemories');
  await click('#memories button');
  await check(`q('memoryPlain').textContent === '命令行记忆\\n'`);
  await click('#exportMemory');
  assert.equal(readFileSync(await download('.txt'), 'utf8'), '命令行记忆\n');
  await click('#memories button.quiet');
  assert.deepEqual(cli(['memory']).items, [item]);
  await click('#memories button');
  await check(`q('memoryPlain').textContent.includes('<b>') && !q('memoryPlain').children.length`);
  await evaluate(`q('memoryText').value = '私密草稿'`);
  await click('#board');
  await check(`!q('memoryPlain').textContent && !q('memoryText').value && !q('memoryKey').files.length`);
});

test('Locked member file: register on Web, verify offline in Python, reopen in browser', async t => {
  const {open, upload, click, check, evaluate, download, guild, root} = await trial(t);
  await open();
  await click('#join summary');
  await upload('invitation', `${guild}/root.invite`);
  await until(async () => (await evaluate(`q('code').value.length === 24`)).value);
  await evaluate(`q('newPassword').value = '仅供测试'`);
  await click('#register');
  const file = await download('.key');
  assert.equal(JSON.parse(readFileSync(file, 'utf8')).format, 'yonder-member-locked');
  // Firefox can reapply download permissions. Import a private copy as on a second device.
  const copy = `${root}/portable.key`;
  writeFileSync(copy, readFileSync(file), {mode: 0o600, flag: 'wx'});
  execFileSync('python3', ['-c', `from pathlib import Path
import sys
from yonder.identity import Member
Member.load(Path(sys.argv[1]), '仅供测试')`, copy]);
  await upload('savedKey', file);
  await click('#register');
  await check(`!q('guild').hidden`);
  await open();
  await click('#returning summary');
  await upload('key', file);
  await evaluate(`q('password').value = 'wrong'`);
  await click('#enter');
  await check(`q('guild').hidden && q('message').textContent.includes('口令')`);
  await evaluate(`q('password').value = '仅供测试'`);
  await click('#enter');
  await check(`!q('guild').hidden && q('available').textContent === '1,000 G'`);
});

test('Read session: one round trip, signed recovery, no write retry', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/A/member.key`);
  await click('#enter');
  await evaluate(`const send = window.fetch, calls = []; let discard = true;
    window.fetch = async (url, init) => {
      const scheme = init.headers.Authorization?.split(' ')[0] || '-';
      calls.push(url + ':' + scheme);
      if (scheme === 'Bearer' && discard) {
        discard = false;
        await send('/v1/end-session', {...init, body:'{}'});
      }
      if (url === '/v1/invite') return new Response(JSON.stringify({error:'unauthorized'}), {status:401});
      return send(url, init);
    }`);
  await click('#ledger');
  await check(`calls.splice(0).join(',') === '/v1/history:Bearer,/v1/challenge:-,/v1/history:Yonder1' && q('notice').hidden`);
  await click('#board');
  await check(`calls.splice(0).join(',') === '/v1/lobby:Bearer' && q('notice').hidden`);
  await click('#invite');
  await check(`calls.join(',') === '/v1/challenge:-,/v1/invite:Yonder1' && q('message').textContent.includes('失效')`);
});

test('Navigation: preview, refresh, replace late reads and wait for a real receipt', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/invite`], '', 'A');
  cli(['join', 'B', `${root}/invite`]);
  const post = key => cli(['post', key, '--criteria', '核对', '--reward', '100', '--deposit', '10', '--key', key], '', 'A');
  post('first');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#ledger');
  post('second');
  // Buffer a complete response so aborting the network alone cannot prevent a late paint.
  await evaluate(`const real = window.fetch, main = document.querySelector('main');
    let release, buffered, signal, calls;
    function pause(path) {
      calls = 0;
      const gate = new Promise(resolve => { release = resolve; });
      buffered = new Promise(ready => {
        window.fetch = async (url, init) => {
          if (url !== '/v1/' + path) return real(url, init);
          calls++;
          signal = init.signal;
          const response = await real(url, init);
          const data = await response.json();
          ready();
          await gate;
          return {ok: response.ok, status: response.status, json: async () => data};
        };
      });
    }
    pause('lobby'); q('board').click();`);
  await check(`!main.inert && !q('square').hidden && q('items').textContent.includes('first') &&
    !q('items').textContent.includes('second') && q('pageStatus').textContent.includes('上次') && !q('pageStatus').hidden`);
  await evaluate(`buffered.then(() => release())`);
  await until(async () => (await evaluate(`!main.hasAttribute('aria-busy')`)).value);
  await check(`q('items').textContent.includes('second') && q('pageStatus').hidden && q('available').textContent === '1,000 G'`);
  await evaluate(`pause('history'); q('ledger').click(); buffered`);
  await check(`q('items').childElementCount > 0 && q('available').textContent === '1,000 G' && !main.inert`);
  await click('#library');
  await check(`signal.aborted && !q('books').hidden`);
  await evaluate(`release(); new Promise(resolve => setTimeout(resolve, 0))`);
  await check(`!q('books').hidden && q('listing').hidden && q('notice').hidden`);
  await evaluate(`pause('lobby'); q('board').click(); buffered`);
  await click('#create');
  await evaluate(`release(); new Promise(resolve => setTimeout(resolve, 0))`);
  await check(`signal.aborted && !q('editor').hidden`);
  await evaluate(`const form = q('post'), fields = form.elements;
    fields.title.value = 'third'; fields.criteria.value = '核对'; fields.reward_g.value = 100; fields.deposit_g.value = 10;
    pause('post'); form.requestSubmit(); buffered`);
  await evaluate(`q('board').click(); form.requestSubmit()`);
  await check(`main.inert && !signal.aborted && calls === 1 && !q('editor').hidden && q('available').textContent === '1,000 G'`);
  await evaluate(`release(); pause('show'); buffered`);
  await check(`!main.inert && !q('detailPreview').hidden && q('message').textContent.includes('收据') && q('available').textContent === '待刷新'`);
  await evaluate(`release()`);
  await until(async () => (await evaluate(`!main.hasAttribute('aria-busy')`)).value);
  await check(`!main.inert && q('message').textContent.includes('收据') && q('available').textContent === '900 G'`);
  await evaluate(`pause('lobby'); q('board').click(); buffered`);
  await check(`!q('items').childElementCount && !q('pageStatus').textContent.includes('上次')`);
  await evaluate(`release()`);
  await until(async () => (await evaluate(`!main.hasAttribute('aria-busy')`)).value);
  await check(`q('items').textContent.includes('second') && !q('items').textContent.includes('third')`);
  await evaluate(`window.fetch = () => Promise.reject(Error('offline'))`);
  await click('#board');
  await check(`!main.inert && q('items').textContent.includes('second') && q('pageStatus').textContent.includes('未能更新')`);
  await evaluate(`window.fetch = (...args) => args[0] === '/v1/challenge' ? real(...args) : Promise.resolve(new Response(JSON.stringify({error:'unauthorized'}), {status:401}))`);
  await click('#board');
  await check(`q('listing').hidden && q('pageStatus').hidden && q('message').textContent.includes('失效')`);
  await evaluate(`pause('lobby'); q('board').click(); buffered`);
  await check(`!q('items').childElementCount`);
  await evaluate(`release()`);
});

test('Arbitration: Web consent, scoped evidence, independent Web and CLI votes and award', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const ids = ['B', 'C', 'D', 'E'].map(who => {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    return cli(['join', who, `${root}/${who}.invite`], '', who).member_id;
  });
  async function login(who) {
    await open();
    await click('#returning summary');
    await upload('key', `${root}/${who}/member.key`);
    await click('#enter');
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验出处'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.juror_ids.value = '${ids.slice(1).join(' ')}'`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('两票退款同额')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('${ids[3]}')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '待核验的交付'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '发布者失联'`);
  await click('#dispute button');
  await check(`visible('arbitrate')`);
  await click('#arbitrate');
  await check(`!visible('arbitrate') && q('caseDetails').textContent.includes('等待裁决')`);
  await login('C');
  await check(`q('quickLinks').textContent.includes('待我仲裁（1）')`);
  await click('#jury');
  await click('#items button');
  await check(`visible('vote') && !visible('propose') && q('body').textContent === '待核验的交付' &&
    q('caseDetails').textContent.includes('发布者失联')`);
  await evaluate(`q('vote').elements.body.value = '<b>已完成</b>'; q('vote').elements.refund.value = 0`);
  await click('#vote button');
  await check(`q('message').textContent.includes('已投票') && !q('body').textContent && !visible('vote')`);
  const [job] = cli(['jury'], '', 'D').items;
  const receipt = cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '0', '--key', 'v'], '核对无误', 'D');
  assert.equal(receipt.state, 'completed');
  assert.equal(cli(['jury'], '', 'E').items.length, 0);
  await login('A');
  await click('#archive');
  await click('.card');
  await check(`q('closing').textContent.includes('仲裁结案') && q('caseDetails').textContent.includes('<b>已完成</b>') &&
    !q('caseDetails').querySelector('b') && !visible('settle')`);
});

test('Dispute fallback: personal funding goes to the public fund without a vote', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`], '', 'B');
  async function login(who) {
    await open();
    await click('#returning summary');
    await upload('key', `${root}/${who}/member.key`);
    await click('#enter');
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '异议兜底'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.fallback_seconds.value = 2`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('初赏划入国库')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('异议受理后 2 秒')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '交付'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '发布者失联'`);
  await click('#dispute button');
  await check(`q('caseDetails').textContent.includes('当前自动结算时间') && !visible('arbitrate')`);
  await until(() => cli(['outcomes'], '', 'A').counts.fallback === 1);
  await login('A');
  await click('#archive');
  await click('.card');
  await check(`q('closing').textContent.includes('到期兜底') && !visible('propose')`);
  await check(`q('closing').textContent.includes('初赏入库 500 G')`);
  assert.equal(cli(['wallet'], '', 'B').available_g, 1000);
  assert.equal(cli(['fund'], '', 'A').available_g, 500);
});

test('Arbitration: pre-agreed reserve, recusal and appeal to an independent Web panel', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const ids = {};
  for (const who of 'BCDEFGHI') {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    ids[who] = cli(['join', who, `${root}/${who}.invite`], '', who).member_id;
  }
  async function login(who) {
    await open();
    await click('#returning summary');
    await upload('key', `${root}/${who}/member.key`);
    await click('#enter');
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验初裁'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.juror_ids.value = '${ids.C} ${ids.D} ${ids.E}';
    f.reserve_ids.value = '${ids.F}'; f.replacement_seconds.value = 120;
    f.fallback_seconds.value = 300;
    f.appeal_juror_ids.value = '${ids.G} ${ids.H} ${ids.I}'; f.appeal_seconds.value = 120`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('申诉一次')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('${ids.F}') && q('terms').textContent.includes('${ids.I}') && q('terms').textContent.includes('初赏划入国库')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '附录中列出来源'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '未确认出处'`);
  await click('#dispute button');
  await click('#arbitrate');
  await check(`q('caseDetails').textContent.includes('下一候补')`);
  await login('C');
  await click('#jury');
  await click('#items button');
  await click('#caseDetails button');
  await check(`!visible('vote') && !q('body').textContent`);
  const [job] = cli(['jury'], '', 'F').items;
  for (const who of ['F', 'D']) {
    cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '500', '--key', 'v'], '初审意见', who);
  }
  await login('B');
  await click('#court');
  await click('.card');
  await check(`visible('appeal') && q('caseDetails').textContent.includes('申诉期内')`);
  await evaluate(`q('appeal').elements.body.value = '<b>请复核附录</b>'`);
  await click('#appeal button');
  await check(`!visible('appeal') && q('caseDetails').textContent.includes('申诉复审')`);
  await login('G');
  await click('#jury');
  await click('#items button');
  await check(`visible('vote') && !visible('appeal') && q('caseDetails').textContent.includes('<b>请复核附录</b>') &&
    !q('caseDetails').querySelector('b') && !q('caseDetails').textContent.includes('初审意见')`);
  await evaluate(`q('vote').elements.body.value = '出处齐全'; q('vote').elements.refund.value = 0`);
  await click('#vote button');
  await check(`!visible('vote')`);
  const [review] = cli(['jury'], '', 'H').items;
  assert.notEqual(review.case_id, job.case_id);
  cli(['vote', job.attempt_id, '--case-id', review.case_id, '--publisher-refund', '0', '--key', 'v'], '符合条件', 'H');
  await login('A');
  await click('#archive');
  await click('.card');
  await check(`q('closing').textContent.includes('仲裁结案') && q('caseDetails').textContent.includes('初审意见') &&
    q('caseDetails').textContent.includes('出处齐全') && !visible('appeal')`);
});

test('Web: agree to worker claims, check the review window and retry a lost payment receipt', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  async function login(who) {
    await open();
    await click('#returning summary');
    await upload('key', `${root}/${who}/member.key`);
    await click('#enter');
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await check(`q('timing').open && !visible('switchMode')`);
  await evaluate(`const f = q('post').elements;
    f.title.value = '校对'; f.criteria.value = '简短文本'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.review_seconds.value = 1`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('提交满 1 秒起')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('无需发布者确认') && !q('agreeTerms').checked`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '已校对'`);
  await click('#submit button');
  const review = cli(['reviews'], '', 'A').items[0];
  assert.equal(review.can_claim_payment, false);
  await check(`q('terms').textContent.includes('${review.claimable_at}') && !q('dispute').hidden`);
  await wait(1050);
  await login('A');
  await check(`q('claimReminders').textContent.includes('接单者现在可自行领款') &&
    q('claimReminders').textContent.includes('${review.claimable_at}') && !q('square').textContent.includes('已校对')`);
  await click('#claimReminders button');
  await check(`q('terms').textContent.includes('接单者现在可自行领款') && q('body').textContent === '已校对' &&
    !q('dispute').hidden && !q('accept').hidden && q('claimPayment').hidden`);
  await login('B');
  await check(`q('claimReminders').textContent.includes('我已提交 · 现在可领款')`);
  await check(`visible('claimReminders') && !visible('chatter') && !visible('switchMode')`);
  await click('#myJobs');
  await click('#deliveries');
  await check(`q('items').textContent.includes('现在可领款')`);
  await click('#board');
  await click('#claimReminders button');
  await check(`!q('claimPayment').hidden && q('accept').hidden`);
  await evaluate(`const realFetch = window.fetch; window.fetch = async (...args) => {
    if (args[0] === '/v1/challenge') return realFetch(...args);
    await realFetch(...args); window.fetch = realFetch; throw Error('lost receipt');
  }`);
  await click('#claimPayment');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('claimPayment').hidden && q('available').textContent === '1,500 G'`);
  await check(`!visible('switchMode')`);
  const event = cli(['outcomes'], '', 'A').items[0].closing_event_id;
  await check(`q('message').textContent.includes('${event}')`);
  await check(`q('closing').innerText.includes('无异议领款') && q('closing').innerText.includes('结案事件 ${event}') &&
    q('closing').innerText.includes('实收赏金 500 G · 退押 100 G') && !q('closing').textContent.includes('本人实付')`);
  await click('#closing button');
  await check(`q('closing').innerText.includes('收到赏金 · 500 G') && q('closing').innerText.includes('退还押金 · 100 G')`);
  await click('#myJobs');
  await click('#attempts');
  await check(`q('items').textContent.includes('无异议领款')`);
  await click('#board');
  await check(`q('claimReminders').hidden`);

  // While the publisher is reading the reminder, the worker freezes payment.
  const options = ['--duration-seconds', '600', '--review-seconds', '300'];
  const task = cli(['post', '第二单', '--criteria', '说明', '--reward', '100', '--deposit', '10',
    ...options, '--key', 'second'], '', 'A').task_id;
  const attempt = cli(['take', task, '--version', '1', ...options, '--key', 'second']).attempt_id;
  cli(['submit', attempt, '--key', 'second'], '第二份交付');
  await login('A');
  await check(`q('claimReminders').textContent.includes('请在接单者可领款前核验')`);
  cli(['dispute', attempt, '--key', 'freeze'], '需进一步核对');
  await click('#claimReminders button');
  await check(`q('state').textContent === '异议中' && q('accept').hidden && q('claimPayment').hidden &&
    !q('terms').textContent.includes('无异议领款起点')`);
  await click('#board');
  await check(`q('claimReminders').hidden && q('reviews').textContent.includes('（1）')`);
});

test('Worker profile: return to the same review despite a newer delivery, dispute or retake', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  const publisher = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['invite', `${root}/B.invite`], '', 'A');
  const worker = cli(['join', 'B', `${root}/B.invite`]).member_id;
  const terms = ['--duration-seconds', '600'];
  function startJob(key) {
    const {task_id} = cli(['post', '校对', '--criteria', '检查', '--reward', '50', '--deposit', '5',
      ...terms, '--key', key], '', 'A');
    return cli(['take', task_id, '--version', '1', ...terms, '--key', key]);
  }
  const first = startJob('first');
  cli(['submit', first.attempt_id, '--key', 'first'], '第一份交付');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/A/member.key`);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await click('#workerProfile');
  const second = startJob('second');
  cli(['submit', second.attempt_id, '--key', 'second'], '第二份交付');
  cli(['dispute', first.attempt_id, '--key', 'freeze'], '需复核');
  assert.equal(cli(['reviews'], '', 'A').items[0].attempt_id, second.attempt_id);
  await check(`q('people').textContent.includes('未发布公开档案') && q('people').textContent.includes('${first.attempt_id}') &&
    !q('people').textContent.includes('第一份交付')`);
  await click('#people .returnTask');
  await check(`!q('detail').hidden && q('taskId').textContent.includes('${first.attempt_id}') &&
    q('body').textContent === '第一份交付' && q('state').textContent === '异议中' && q('accept').hidden`);

  // Even the same worker and task ID do not authorize switching attempts.
  cli(['publish-profile', '--key', 'bio'], '校稿');
  const third = startJob('third');
  await click('#postings');
  await click('#items button');
  await click('#workerProfile');
  cli(['abandon', third.attempt_id, '--key', 'stop'], '本轮结束');
  const current = cli(['take', third.task_id, '--version', '2', ...terms, '--key', 'retake']);
  await click('#people .returnTask');
  await check(`!q('community').hidden && q('detail').hidden && q('message').textContent.includes('尝试已变化')`);
  await click('#people .row button');
  await check(`q('recipient').value === '${worker}' && q('recipient').readOnly && !q('chatBody').value &&
    q('contactContext').textContent.includes('${third.attempt_id}')`);
  await click('#contactContext button');
  await check(`!q('conversations').hidden && q('message').textContent.includes('尝试已变化')`);
  await click('#directory');
  await check(`!q('people').querySelector('.returnTask') && !q('people').textContent.includes('${third.attempt_id}')`);
  assert.equal(cli(['inbox'], '', 'A').items.length, 0);
  assert.equal(cli(['outcomes'], '', 'A').total, 0);

  // B mislabels a correction after retaking the same job. Never switch A's review to the old attempt.
  cli(['submit', current.attempt_id, '--key', 'revised'], '第二轮交付');
  cli(['dm', publisher, '--attempt-id', third.attempt_id, '--key', 'wrong'], '更正：第三页');
  await click('#reviews');
  await click('#items button');
  // Inspect the requests, not just the DOM: never preload other messages and hide them locally.
  await evaluate(`window.mailReads = [];
    const fetchMail = window.fetch;
    window.fetch = (url, init) => {
      if (url === '/v1/message' || url === '/v1/messages' || url === '/v1/unread') mailReads.push([url, JSON.parse(init.body)]);
      return fetchMail(url, init);
    }`);
  await click('#workerProfile');
  await click('#people .row button');
  await check(`mailReads.length === 1 && mailReads[0][0] === '/v1/messages' &&
    mailReads[0][1].attempt_id === '${current.attempt_id}' && q('latest').innerText === '查看全部历史'`);
  await check(`q('labelCounts').innerText.includes('本轮 0，其他轮次 1，未标注 0') &&
    !q('messages').textContent.includes('更正') && q('ack').hidden`);
  await click('#latest');
  await check(`q('messages').innerText.includes('标注的是其他轮次') && q('messages').innerText.includes('更正：第三页') &&
    q('messages').textContent.includes('${third.attempt_id}') && q('contactContext').textContent.includes('${current.attempt_id}')`);
  await click('#loadUnread');
  await check(`q('messages').innerText.includes('标注的是其他轮次') && !q('ack').hidden`);
  await click('#contactContext button');
  await check(`q('body').textContent === '第二轮交付' && q('taskId').textContent.includes('${current.attempt_id}')`);
  assert.equal(cli(['inbox'], '', 'A').total_unread, 1);

  // The CLI acknowledges the correction. A can still recover it without marking the new message.
  const {room, items} = cli(['messages', '--with', worker], '', 'A');
  cli(['read-chat', room.room_id, items[0].message_id, '--key', 'elsewhere'], '', 'A');
  cli(['send', room.room_id, '--attempt-id', current.attempt_id, '--reply-to', items[0].message_id,
    '--key', 'current'], '本轮见第二页');
  await click('#contactParty');
  await check(`q('labelCounts').innerText.includes('本轮 1，其他轮次 0，未标注 0') &&
    q('messages').innerText.includes('本轮见第二页') && !q('messages').innerText.includes('更正')`);
  await check(`!mailReads.some(([url]) => url === '/v1/message')`);
  await click('#messages .original');
  await check(`q('messages').innerText.includes('更正：第三页') && q('messages').innerText.includes('标注的是其他轮次') &&
    mailReads.at(-1)[0] === '/v1/message' && mailReads.at(-1)[1].message_id === '${items[0].message_id}' &&
    mailReads.at(-1)[1].room_id === '${room.room_id}' && q('ack').hidden`);
  await click('#messages .original');
  await check(`!q('messages').innerText.includes('更正')`);
  await evaluate(`q('chatBody').value = '第三页指本轮吗？'`);
  await click('#tagAttempt');
  await click('#outsideMessages');
  await check(`q('labelCounts').innerText.includes('包括已读') && q('messages').innerText.includes('更正：第三页') &&
    !q('messages').innerText.includes('本轮见第二页') && q('ack').hidden && q('tagAttempt').checked &&
    q('chatBody').value === '第三页指本轮吗？'`);
  await click('#messages .reply');
  await click('#attemptMessages');
  await check(`q('replyLabel').textContent.includes('${items[0].message_id}') && q('tagAttempt').checked`);
  await evaluate('mailReads.length = 0');
  await click('#sendMessage');
  await check(`q('messages').innerText.includes('第三页指本轮吗？') && !q('messages').innerText.includes('更正') &&
    !q('chatBody').value && !q('tagAttempt').checked`);
  await evaluate(`q('chatBody').value = '谢谢'`);
  await click('#sendMessage');
  await check(`q('message').textContent.includes('未标注尝试编号') && !q('messages').textContent.includes('谢谢') &&
    mailReads.length === 2 && mailReads.every(([url, data]) => url === '/v1/messages' && data.attempt_id === '${current.attempt_id}')`);
  const replies = cli(['unread', room.room_id]).items;
  assert.deepEqual(replies.map(m => [m.body, m.attempt_id]), [['第三页指本轮吗？', current.attempt_id], ['谢谢', undefined]]);
  assert.equal(replies[0].reply_to_id, items[0].message_id);
  assert.equal(replies[1].reply_to_id, undefined);
  assert.equal(cli(['message', replies[0].reply_to_id, '--room-id', room.room_id]).body, '更正：第三页');
  await click('#contactContext button');
  await check(`q('body').textContent === '第二轮交付' && q('taskId').textContent.includes('${current.attempt_id}')`);
  assert.equal(cli(['inbox'], '', 'A').total_unread, 1);
  assert.equal(cli(['outcomes'], '', 'A').total, 0);
});

test('Delivery drafts: keep each job separate, discard on retake or submission elsewhere', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const terms = ['--duration-seconds', '600'];
  function startJob(key) {
    const {task_id} = cli(['post', '查词', '--criteria', '核对', '--reward', '10', '--deposit', '5',
      ...terms, '--key', key], '', 'A');
    return cli(['take', task_id, '--version', '1', ...terms, '--key', key]);
  }
  const first = startJob('one');
  const second = startJob('two');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await evaluate(`const send = window.fetch;
    window.sentDraft = false;
    window.fetch = (url, init) => {
      if (/草稿|只给旧尝试/.test(init.body)) window.sentDraft = true;
      return send(url, init);
    }`);
  async function work(job, draft) {
    await click('#work');
    await click(`[data-work="${job.task_id}"] button`);
    await check(`q('taskId').textContent.includes('${job.attempt_id}') && !q('submit').hidden &&
      q('submit').elements.body.value === '${draft}'`);
  }
  await work(first, '');
  await evaluate(`q('submit').elements.body.value = '第一份草稿'`);
  await work(second, '');
  await evaluate(`q('submit').elements.body.value = '第二份草稿'`);
  await work(first, '第一份草稿');
  await evaluate(`q('submit').elements.body.value = ''`);
  await work(second, '第二份草稿');
  await work(first, '');
  await evaluate(`q('submit').elements.body.value = '只给旧尝试'`);
  await work(second, '第二份草稿');
  cli(['abandon', first.attempt_id, '--key', 'stop'], '另端放弃');
  const again = cli(['take', first.task_id, '--version', '2', ...terms, '--key', 'again']);
  await work(again, '');
  cli(['submit', second.attempt_id, '--key', 'done'], '另端正式交付');
  await click('#deliveries');
  await click('#items button');
  await check(`q('submit').hidden && !q('submit').elements.body.value && q('body').textContent === '另端正式交付'`);
  await check(`!window.sentDraft`);
});

test('Child review: check my original parent attempt in place after a retake', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of ['B', 'C']) {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
  }
  const terms = ['--duration-seconds', '600', '--allow-subcontract'];
  const main = cli(['post', '主单', '--criteria', 'text', '--reward', '500', '--deposit', '100',
    ...terms, '--key', 'main'], '', 'A');
  const first = cli(['take', main.task_id, '--version', '1', ...terms, '--key', 'first']);
  const child = cli(['post', '查词', '--criteria', 'text', '--reward', '200', '--deposit', '50',
    '--parent-attempt-id', first.attempt_id, '--key', 'child']);
  const take = cli(['take', child.task_id, '--version', '1', '--key', 'take'], '', 'C');
  cli(['submit', take.attempt_id, '--key', 'answer'], 'child delivery', 'C');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await check(`!q('parentRecord').hidden && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('执行截止 ${first.deadline_at}')`);
  await click('#parentRecord');
  const stop = cli(['abandon', first.attempt_id, '--key', 'stop'], 'private note');
  const next = cli(['take', main.task_id, '--version', '2', ...terms, '--key', 'again']);
  await click('#parentJob');
  await check(`q('message').textContent.includes('尝试已变化') && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('主动放弃 · v1') &&
    q('parentHistory').innerText.includes('退押 ${stop.refund_g} G · 罚押 ${stop.forfeit_g} G') &&
    !q('parentHistory').textContent.includes('private note') && !q('parentHistory').textContent.includes('${next.attempt_id}')`);
  await click('#parentHistory article button');
  await check(`q('parentHistory').innerText.includes('事件 ${stop.event_id}')`);
  await click('#parentHistory .childOutcomes');
  await check(`q('parentHistory').innerText.includes('本人出资仍托管 200 G')`);
  await check(`q('taskId').textContent.includes('${take.attempt_id}') && q('body').innerText === 'child delivery' && !q('accept').hidden`);
  await click('#accept');
  await check(`q('parentHistory').hidden && !q('parentHistory').textContent`);
  const paid = cli(['show', child.task_id], '', 'C').closing;
  assert.equal(paid.deposit_returned_g, 50);
  await check(`q('closing').innerText.includes('手动验收') && q('closing').innerText.includes('本人实付 200 G') &&
    q('closing').innerText.includes('结案事件 ${paid.closing_event_id}')`);
  await click('#closing button');
  await check(`q('closing').innerText.includes('支付赏金 · 200 G') && !q('closing').textContent.includes('退还押金') &&
    q('closing').innerText.includes('可用变动 0 G · 托管变动 -200 G')`);
  await check(`q('closing').innerText.includes('我的账户变动：可用 0 G · 托管 -200 G · 合计 -200 G')`);
  await click('#parentRecord');
  await click('#parentHistory .childOutcomes');
  await check(`q('parentHistory').innerText.includes('本人实付合计 200 G')`);
  await click('#work');
  await click('#items button');
  await check(`q('taskId').textContent.includes('${next.attempt_id}') && q('parentRecord').hidden && !q('parentHistory').textContent`);
  await check(`q('closing').hidden && !q('closing').textContent`);

  // B can follow a transfer without copying an ID, but not into a different round.
  await click('#ledger');
  await click('#items button');
  await check(`q('transferId').value === '${paid.closing_event_id}' && q('eventTask').innerText.includes('手动验收 · v1') &&
    q('eventTask').innerText.includes('尝试 ${take.attempt_id}') && !q('items').querySelector('button')`);
  await evaluate(`q('transferId').value = '${next.event_id}'`);
  await click('#findTransfers button');
  await check(`q('eventTask').innerText.includes('接单锁押 · v2')`);
  cli(['abandon', next.attempt_id, '--key', 'stop-again'], 'another private note');
  await click('#eventTask button');
  await check(`q('message').textContent.includes('尝试已变化') && !q('listing').hidden`);
  await click('#refresh');
  await check(`q('eventTask').innerText.includes('已更新至 v3') && !q('eventTask').querySelector('.openVersion')`);
  await evaluate(`q('transferId').value = '${stop.event_id}'`);
  await click('#findTransfers button');
  await check(`q('eventTask').innerText.includes('主动放弃 · v1') && q('eventTask').innerText.includes('${first.attempt_id}') &&
    !q('eventTask').textContent.includes('private note') && !q('eventTask').querySelector('.openVersion')`);
  await click('#eventTask .taskTransfers');
  await check(`q('historyScope').value === 'task_id' && q('transferId').value === '${main.task_id}' && q('eventTask').hidden &&
    q('items').innerText.includes('主动放弃 · v1 · 尝试 ${first.attempt_id}') &&
    q('items').innerText.includes('接单锁押 · v2 · 尝试 ${next.attempt_id}') &&
    !q('items').textContent.includes('private note') && !q('items').textContent.includes('${child.task_id}')`);
  await evaluate(`q('historyScope').value = 'event_id'; q('transferId').value = ''`);
  await click('#refresh');
  await check(`q('heading').innerText.includes('委托 ${main.task_id}') && q('historyScope').value === 'task_id'`);
  await click('#items button');
  await check(`q('eventTask').innerText.includes('主动放弃 · v2') && q('historyScope').value === 'event_id'`);

  // A funding event has no attempt; giving up priority can still change its version.
  const target = cli(['me'], '', 'C').member_id;
  const reserved = cli(['post', '查词', '--criteria', 'text', '--reward', '10', '--deposit', '1',
    '--target-member-id', target, '--priority-seconds', '600', '--key', 'reserved']);
  await click('#allTransfers');
  await click('#items button');
  await check(`q('eventTask').innerText.includes('发单出资 · v1') && !q('eventTask').innerText.includes('尝试')`);
  cli(['decline-priority', reserved.task_id, '--version', '1', '--key', 'decline'], '', 'C');
  await click('#eventTask button');
  await check(`q('message').textContent.includes('委托版本已变化') && !q('listing').hidden`);
  await click('#refresh');
  await check(`q('eventTask').innerText.includes('已更新至 v2') && !q('eventTask').querySelector('.openVersion')`);

  // C returns with only the event ID. A has the same ID but no stake in the child.
  for (const who of ['C', 'A']) {
    await open();
    await click('#returning summary');
    await upload('key', `${root}/${who}/member.key`);
    await click('#enter');
    await click('#ledger');
    await check(`!q('findTransfers').hidden && !q('transferId').value && q('allTransfers').hidden`);
    await click('#payments');
    await check(`q('heading').innerText.includes('赏金收付') && q('payments').hidden && !q('allTransfers').hidden`);
    if (who === 'C') {
      await check(`q('items').childElementCount === 1 && q('items').innerText.includes('收到赏金 · 200 G') &&
        q('items').innerText.includes('父尝试 ${first.attempt_id}') && !q('items').innerText.includes('退还押金') &&
        q('items').innerText.includes('另退押 50 G · 本次结案可用共增加 250 G') && !q('items').innerText.includes('本人退款') &&
        !q('items').innerText.includes('本人实付') && !q('items').textContent.includes('child delivery')`);
    } else {
      await check(`q('items').innerText.includes('暂无赏金收付') && !q('items').textContent.includes('${paid.closing_event_id}')`);
    }
    await evaluate(`q('transferId').value = '${paid.closing_event_id}'`);
    await click('#findTransfers button');
    await check(`q('heading').innerText.includes('${paid.closing_event_id}') && !q('allTransfers').hidden && q('more').hidden`);
    if (who === 'C') {
      await check(`q('eventTask').innerText.includes('查词') && q('eventTask').innerText.includes('委托 ${child.task_id}') &&
        q('eventTask').innerText.includes('父尝试 ${first.attempt_id}') && !q('eventTask').textContent.includes('child delivery')`);
      await check(`q('items').childElementCount === 2 && q('items').innerText.includes('收到赏金 · 200 G') &&
        q('items').innerText.includes('可用变动 +200 G · 托管变动 0 G') && q('items').innerText.includes('退还押金 · 50 G') &&
        q('items').innerText.includes('可用变动 +50 G · 托管变动 -50 G')`);
      await check(`!q('listSummary').hidden && q('listSummary').innerText.includes('可用 +250 G · 托管 -50 G · 合计 +200 G')`);
      await evaluate(`q('transferId').value = 'invalid'`);
      await check(`!q('transferId').checkValidity()`);
      await click('#refresh');
      await check(`q('transferId').value === '${paid.closing_event_id}' && q('items').childElementCount === 2`);
      await click('#eventTask button');
      await check(`q('taskId').innerText.includes('${take.attempt_id}') && q('body').innerText === 'child delivery' &&
        q('closing').innerText.includes('${paid.closing_event_id}')`);
      await click('#closing .taskTransfers');
      await check(`q('heading').innerText.includes('委托 ${child.task_id}') && q('items').childElementCount === 3 &&
        q('items').innerText.includes('接单锁押 · v1') && !q('items').innerText.includes('发单出资')`);
      await check(`!q('listSummary').hidden && q('listSummary').innerText.includes('各版共 3 笔') &&
        q('listSummary').innerText.includes('可用 +200 G · 托管 0 G · 合计 +200 G')`);
      await click('#ledger');
      await click('#items button');
    } else {
      await check(`q('items').innerText.includes('未查到本人流水') && !q('items').querySelector('.entry')`);
      await check(`q('listSummary').hidden && !q('listSummary').textContent`);
      await check(`q('eventTask').hidden && !q('eventTask').textContent`);
      await evaluate(`q('historyScope').value = 'task_id'; q('transferId').value = '${child.task_id}'`);
      await click('#findTransfers button');
      await check(`q('items').innerText.includes('请核对委托 ID') && !q('items').querySelector('.entry') && q('eventTask').hidden`);
      await check(`q('listSummary').hidden && !q('listSummary').textContent`);
    }
    await click('#allTransfers');
    await check(`!q('transferId').value && q('allTransfers').hidden && q('items').innerText.includes('初始金')`);
    await check(`q('listSummary').hidden && !q('listSummary').textContent`);
    await check(`q('eventTask').hidden && !q('eventTask').textContent`);
    await click('#work');
    await check(`q('findTransfers').hidden`);
  }
});

test('Board: search live contracts, page through ties and clear filters', async t => {
  const {open, upload, click, check, evaluate, guild, root, cli} = await trial(t);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/C.invite`]);
  cli(['join', '', `${root}/C.invite`], '', 'C');
  for (let i = 0; i < 22; i++) {
    cli(['post', `稿件 ${i}`, '--criteria', i === 21 ? '其他' : '校对地名 <b>港口</b>', '--reward', i ? '5' : '9',
      ...(i ? [] : ['--tag', '绘图', '--tag', 'GIS', '--language', 'zh-Hans']),
      '--deposit', '3', '--key', String(i)], '', 'C');
  }
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  const first = `q('items').querySelector('strong').textContent`;
  await check(`${first} === '稿件 21'`);
  await click('#boardOptions summary');
  await evaluate(`const f = q('findTasks').elements;
    f.keyword.value = '地名'; f.sort.value = 'reward'; f.min_reward_g.value = 5; f.max_deposit_g.value = 3;
    f.min_duration_seconds.value = 86400; f.max_duration_seconds.value = 86400`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 20 && !q('more').hidden`);
  await click('#more');
  await check(`q('items').childElementCount === 21 && q('more').hidden && !q('items').textContent.includes('稿件 21')`);
  await click('#refresh');
  await check(`${first} === '稿件 0' && q('findTasks').elements.keyword.value === '地名' && !q('more').hidden`);
  await evaluate(`f.tags.value = '绘图 gis'; f.all_tags.checked = true; f.language.value = 'zh-hans'`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 1 && q('items').textContent.includes('GIS')`);
  await evaluate(`q('findTasks').elements.max_deposit_g.value = 2`);
  await click('#findTasks button');
  await check(`q('items').textContent.includes('清空筛选') && q('more').hidden`);
  await click('#clearBoard');
  await check(`${first} === '稿件 21' && !q('findTasks').elements.keyword.value && !q('findTasks').elements.sort.value`);
  await click('#boardOptions summary');
  await evaluate(`q('findTasks').elements.sort.value = 'waiting'`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').textContent.includes('从未被接过 · 首次发布')`);
  await click('#more');
  await check(`q('items').childElementCount === 22 && q('more').hidden && q('items').lastChild.textContent.includes('稿件 21')`);
  await click('#clearBoard');
  await check(`${first} === '稿件 21' && !q('items').textContent.includes('首次发布')`);
  await click('#extras');
  await click('#opportunities');
  await click('#preferenceOptions summary');
  await evaluate(`const prefs = q('preferences').elements;
    prefs.tags.value = 'GIS 绘图'; prefs.all_tags.checked = true; prefs.language.value = 'zh-Hans'; prefs.excluded_tags.value = '草稿'`);
  await click('#preferences button');
  await check(`q('alertFilters').textContent.includes('偏好匹配（1）') && q('preferences').elements.all_tags.checked`);
  await click('#alertFilters button[value="preference"]');
  await check(`${first} === '稿件 0' && q('preferences').elements.tags.value === 'GIS 绘图'`);
  await click('#clearPreferences');
  await check(`!q('preferences').elements.tags.value && q('alertFilters').textContent.includes('偏好匹配（0）')`);
  await evaluate(`q('watchWord').value = '地名'`);
  await click('#subscribe button');
  await check(`q('items').textContent.includes('「地名」匹配验收条件节选：校对地名 <b>港口</b>') && !q('items').querySelector('b')`);
  await click('#myJobs');
  await click('#postings');
  await check(`!visible('boardOptions')`);
});

test('Task ledger: keep the first read totals across pages until refresh', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const terms = ['--duration-seconds', '600'];
  const task = cli(['post', '主单', '--criteria', 'text', '--reward', '500', '--deposit', '1',
    ...terms, '--key', 'post'], '', 'A');
  const take = v => cli(['take', task.task_id, '--version', String(v), ...terms, '--key', `take-${v}`]);
  for (let v = 1; v <= 10; v++) {
    const result = cli(['abandon', take(v).attempt_id, '--key', `stop-${v}`], 'private note');
    assert.equal(result.forfeit_g, 1);
  }
  const last = take(11);
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#ledger');
  await evaluate(`q('historyScope').value = 'task_id'; q('transferId').value = '${task.task_id}'`);
  await click('#findTransfers button');
  const initial = `q('listSummary').innerText.includes('各版共 21 笔') &&
    q('listSummary').innerText.includes('可用 -11 G · 托管 +1 G · 合计 -10 G')`;
  await check(`${initial} && q('items').childElementCount === 20 && !q('more').hidden`);
  cli(['submit', last.attempt_id, '--key', 'submit'], 'private delivery');
  cli(['accept', last.attempt_id, '--key', 'accept'], '', 'A');
  await click('#more');
  await check(`${initial} && q('items').childElementCount === 21 && q('more').hidden`);
  await click('#refresh');
  await check(`q('listSummary').innerText.includes('各版共 23 笔') &&
    q('listSummary').innerText.includes('可用 +500 G · 托管 0 G · 合计 +500 G') &&
    q('items').innerText.includes('收到赏金 · 510 G') && !q('items').textContent.includes('private')`);
});

test('Child reviews and spending: find an older submission, then reconcile across pages', async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of ['B', 'C']) {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
  }
  const price = ['--criteria', 'text', '--reward', '5', '--deposit', '1'];
  const options = ['--duration-seconds', '600', '--allow-subcontract'];
  const main = cli(['post', '主单', ...price, ...options, '--key', 'main'], '', 'A');
  const parent = cli(['take', main.task_id, '--version', '1', ...options, '--key', 'main']);
  const link = ['--parent-attempt-id', parent.attempt_id];
  const post = key => cli(['post', '查词', ...price, ...link, '--key', key]);
  const child = post('first');
  const take = cli(['take', child.task_id, '--version', '1', '--key', 'take'], '', 'C');
  cli(['submit', take.attempt_id, '--key', 'answer'], 'private delivery', 'C');
  const siblings = Array.from({length: 20}, (_, i) => post(`open-${i}`));
  assert.ok(cli(['list', ...link]).items.every(row => row.state === 'open'));
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await check(`q('workReminder').textContent.includes('本轮锁押 1 G') && q('workReminder').textContent.includes('查询时还剩')`);
  await check(`q('workReminder').textContent.includes('查看子单 · 待验收与异议 1')`);
  await click('#workReminder button:nth-of-type(2)');
  await check(`q('taskId').textContent.includes('${parent.attempt_id}') && q('childJobs').textContent.includes('${take.attempt_id}')`);
  await check(`!q('childJobs').textContent.includes('private delivery')`);
  await click('#work');
  await check(`q('items').textContent.includes('待验收与异议 1')`);
  await click('#items button:last-child');
  await check(`q('childJobs').textContent.includes('${take.attempt_id}') && q('moreChildren').hidden`);
  await check(`!q('childJobs').textContent.includes('private delivery') && !q('submit').hidden`);
  await click('#children');
  await check(`q('childJobs').childElementCount === 20 && !q('moreChildren').hidden`);
  await click('#moreChildren');
  await check(`q('childJobs').childElementCount === 21 && q('moreChildren').hidden`);
  await click('#childReviews');
  await check(`q('childHeading').textContent.includes('待验收与异议 1') && q('childJobs').childElementCount === 1`);
  await click('#attempts');
  await click('#items .childOutcomes');
  await check(`q('items').innerText.includes('未结案 21 单 · 本人出资仍托管 105 G') && q('items').innerText.includes('本人实付合计 0 G')`);
  await click('#items .childReviews');
  await check(`q('heading').textContent.includes('${parent.attempt_id}') && q('items').textContent.includes('${take.attempt_id}')`);
  await check(`!q('items').textContent.includes('private delivery')`);
  cli(['accept', take.attempt_id, '--key', 'pay']);
  await click('#refresh');
  await check(`q('heading').textContent.includes('${parent.attempt_id}') && q('items').textContent.includes('暂无')`);
  await click('#work');
  await click('#items button');
  await click('#childReviews');
  await check(`q('childJobs').textContent.includes('暂无') && !q('childJobs').querySelector('button')`);
  assert.equal(cli(['work']).items[0].child_reviews, 0);
  await click('#board');
  await check(`!q('workReminder').textContent.includes('查看子单')`);

  // A separate refund with the same title must not appear under this attempt.
  const other = cli(['post', '查词', ...price, '--key', 'other']);
  const late = post('late');
  cli(['submit', parent.attempt_id, '--key', 'main'], 'main delivery');
  cli(['accept', parent.attempt_id, '--key', 'main'], '', 'A');
  await click('#attempts');
  await click('#closedFilter');
  await click('#items .childOutcomes');
  await check(`q('items').textContent.includes('子单已结案 1 单 · 本人实付合计 5 G')`);
  await check(`q('items').innerText.includes('未结案 21 单 · 本人出资仍托管 105 G') && q('items').querySelector('.childReviews').hidden`);
  await click('#items .childPostings');
  await check(`q('heading').textContent.includes('${parent.attempt_id}') && q('listSummary').textContent.includes('未交付 21 单')`);
  await click('#more');
  await check(`q('items').childElementCount === 21 && q('items').textContent.includes('${siblings[0].task_id}') && !q('items').textContent.includes('${other.task_id}')`);
  await click('#refresh');
  await check(`q('items').childElementCount === 20 && !q('items').textContent.includes('${other.task_id}')`);
  await click('#postings');
  await check(`!q('heading').textContent.includes('${parent.attempt_id}') && q('items').textContent.includes('${other.task_id}')`);
  cli(['cancel', other.task_id, '--version', '1', '--key', 'other']);
  await click('#attempts');
  await click('#closedFilter');
  await click('#items .childOutcomes');
  await check(`q('items').textContent.includes('${take.attempt_id}') && !q('items').textContent.includes('${other.task_id}')`);
  await check(`!q('items').textContent.includes('private delivery') && q('items').textContent.includes('实收赏金 5 G · 退押 1 G')`);
  await click('#items article article button:last-of-type');
  await check(`q('items').textContent.includes('reward:${child.task_id}')`);
  await click('#items .childOutcomes');
  await check(`!q('items').innerText.includes('${take.attempt_id}')`);
  for (const sibling of siblings) cli(['cancel', sibling.task_id, '--version', '1', '--key', sibling.task_id]);
  await click('#items .childOutcomes');
  await check(`q('items').textContent.includes('子单已结案 21 单 · 本人实付合计 5 G') && !q('items').textContent.includes('${take.attempt_id}')`);
  cli(['cancel', late.task_id, '--version', '1', '--key', 'late']);
  await click('#items .moreOutcomes');
  await check(`q('message').textContent.includes('子单有新结案') && q('items').textContent.includes('${late.task_id}')`);
  await check(`q('items').innerText.includes('未结案 0 单 · 本人出资仍托管 0 G') && q('items').querySelector('.childPostings').hidden`);
  await click('#items .moreOutcomes');
  await check(`q('items').querySelectorAll('article article').length === 22 && q('items').querySelector('.moreOutcomes').hidden`);
  await check(`q('items').textContent.includes('${take.attempt_id}') && !q('items').textContent.includes('${other.task_id}')`);

  // With no IDs, B can find both sides even after a page of unrelated refunds.
  await click('#ledger');
  await check(`!q('items').textContent.includes('${take.attempt_id}')`);
  await click('#payments');
  await click('#refresh');
  await check(`q('heading').innerText.includes('赏金收付') && q('items').childElementCount === 2 && q('more').hidden`);
  await check(`q('items').firstElementChild.innerText.includes('收到赏金 · 5 G') &&
    q('items').firstElementChild.innerText.includes('委托 ${main.task_id}') &&
    q('items').lastElementChild.innerText.includes('支付赏金 · 5 G') &&
    q('items').lastElementChild.innerText.includes('本人实付 5 G · 历史罚押 0 G') &&
    q('items').lastElementChild.innerText.includes('查词') && q('items').lastElementChild.innerText.includes('父尝试 ${parent.attempt_id}') &&
    !q('items').textContent.includes('${other.task_id}')`);
  await click('#items > :last-child button');
  await check(`q('eventTask').innerText.includes('尝试 ${take.attempt_id}') && !q('payments').hidden`);

  // An unread DM identifies the child worker, not the publisher of B's equally priced main task.
  const a = cli(['me'], '', 'A').member_id;
  const b = cli(['me']).member_id;
  const c = cli(['me'], '', 'C').member_id;
  cli(['dm', b, '--key', 'follow-up'], 'private follow-up', 'C');
  await click('#talk');
  await check(`!q('proposal').querySelector('.peerPayments')`);
  await click('#inbox button');
  await click('#proposal .peerPayments');
  await check(`q('heading').innerText.includes('与成员 ${c} 的赏金收付') && q('historyScope').value === 'counterparty_id' &&
    q('transferId').value === '${c}' && q('items').childElementCount === 1 && q('items').innerText.includes('接单者 ${c}') &&
    q('items').innerText.includes('本人实付 5 G') && q('items').innerText.includes('${child.task_id}') &&
    q('items').innerText.includes('本人退款 0 G') && !q('items').innerText.includes('另退押') &&
    !q('items').textContent.includes('private follow-up') && q('talk').textContent.includes('1 未读')`);
  await evaluate(`q('transferId').value = '${a}'`);
  await click('#refresh');
  await check(`q('transferId').value === '${c}' && q('items').childElementCount === 1`);
  await evaluate(`q('transferId').value = '${a}'`);
  await click('#findTransfers button');
  await check(`q('items').childElementCount === 1 && q('items').innerText.includes('发布者 ${a}') &&
    q('items').innerText.includes('另退押 1 G · 本次结案可用共增加 6 G') && !q('items').innerText.includes('本人退款') &&
    q('items').innerText.includes('收到赏金 · 5 G') && q('items').innerText.includes('${main.task_id}')`);
  await evaluate(`q('transferId').value = '${b}'`);
  await click('#findTransfers button');
  await check(`q('items').innerText.includes('未查到双方赏金收付') && !q('items').querySelector('.entry')`);
  await click('#payments');
  await check(`!q('transferId').value && q('items').childElementCount === 2 && q('historyScope').value === 'event_id'`);
  assert.equal(cli(['inbox']).total_unread, 1);
});

test('Web ↔ CLI: both roles, lost response, private text, subscriptions, timed subcontracting and Q&A with library citations', {timeout: 90000}, async t => {
  const {open, upload, click, check, evaluate, download, root, guild, cli, start, stop} = await trial(t);
  await open();
  const code = readFileSync(`${guild}/root.invite`, 'utf8').trim();
  await evaluate(`q('nickname').value = '测试甲'; q('code').value = 'wrong'`);
  await click('#register');
  await check(`q('message').textContent.includes('邀请码') && q('guild').hidden`);
  await evaluate(`q('code').value = ${JSON.stringify(code.toLowerCase().replaceAll('-', ''))};
    const realFetch = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return realFetch(...args);
      await realFetch(...args);
      window.fetch = realFetch;
      throw Error('lost join response');
    }`);
  await click('#register');
  const key = await download('.key');
  await check(`!q('verifyKey').hidden && q('retry').hidden && q('guild').hidden`);
  await click('#register'); // No saved file: never send the single-use code.
  await check(`q('retry').hidden && q('message').textContent.includes('文件')`);
  writeFileSync(`${root}/wrong.key`, '{}', {mode: 0o600});
  await upload('savedKey', `${root}/wrong.key`);
  await click('#register');
  await check(`q('retry').hidden && q('message').textContent.includes('不符')`);
  await upload('savedKey', key);
  await click('#register');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`!q('backup').hidden && !q('code').value && q('available').textContent === '1,000 G'`);
  await check(`q('name').innerText === '测试甲' && !q('invite').hidden`);
  await check(`q('quickLinks').textContent.includes('生成邀请码')`);
  await check(`q('level').textContent === 'Lv.1 · 简易大厅' && visible('starter') && !visible('switchMode')`);
  await check(`!visible('chatter') && !visible('ledger') && !visible('reviews')`);
  await check(`!q('identity').open && visible('talk') && visible('create')`);
  await click('#extras');
  await check(`visible('invite') && visible('ledger') && !visible('reviews')`);
  await click('#invite');
  await check(`q('issued').open && q('issuedCode').value.length === 24`);
  const issued = (await evaluate(`q('issuedCode').value`)).value;
  await click('#saveCode');
  const invite = await download('.invite');
  assert.equal(readFileSync(invite, 'utf8').trim(), issued);
  await click('#issued button:last-child');
  await check(`!q('issued').open && !q('issuedCode').value`);
  const b = cli(['join', 'Test B'], issued);
  await click('#extras');
  await click('#invites');
  await check(`q('items').textContent.includes('已使用') && !q('items').querySelector('button')`);
  await click('#extras');
  await click('#invite');
  const cancelled = (await evaluate(`q('issuedCode').value`)).value;
  await click('#issued button:last-child');
  await check(`q('items').textContent.includes('未使用') && !q('items').textContent.includes('${cancelled}')`);
  await evaluate(`const send = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return send(...args);
      await send(...args);
      window.fetch = send;
      throw Error('lost revocation response');
    }`);
  await click('#items button');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('items').textContent.includes('已撤回') && !q('items').querySelector('button')`);
  await click('#create');
  await check(`!visible('extraLinks') && !q('timing').open`);
  await evaluate(`const form = q('post').elements;
    form.title.value = '翻译'; form.criteria.value = 'Translate';
    form.tags.value = '翻译 文稿'; form.language.value = 'en';
    form.reward_g.value = 500; form.deposit_g.value = 100;
    const original = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return original(...args);
      await original(...args);
      window.fetch = original;
      throw Error('simulated lost response');
    }`);
  await click('#post button');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('state').innerText === '待接单' && q('claim').hidden`);
  await check(`q('taskLabels').textContent.includes('文稿') && q('taskLabels').textContent.includes('en')`);
  const tasks = cli(['list']).items;
  assert.equal(tasks.length, 1);
  const task = cli(['show', tasks[0].task_id]);
  const a = cli(['take', task.task_id, '--version', String(task.version), '--key', 'first']);
  await click('#myJobs');
  await check(`visible('postings') && visible('reviews') && !visible('ledger')`);
  await click('#postings');
  await check(`!visible('jobLinks')`);
  await check(`q('listSummary').textContent.includes('进行中 1') && q('items').textContent.includes('${b.member_id}')`);
  await check(`q('items').textContent.includes('${a.attempt_id}') && q('items').textContent.includes('执行截止')`);
  cli(['submit', a.attempt_id, '--key', 'deliver'], '<img src=x>你好');
  await click('#refresh');
  await check(`q('listSummary').hidden && q('items').textContent.includes('暂无待接')`);
  await check(`q('reviews').textContent.includes('（1）')`);
  await click('#board');
  await check(`!visible('switchMode') && visible('quickLinks') && q('quickLinks').textContent.includes('待验收')`);
  await click('#quickLinks button');
  await check(`q('listSummary').textContent.includes('待验收 1') && q('items').textContent.includes('${a.attempt_id}')`);
  await check(`!q('items').textContent.includes('你好') && q('items').querySelectorAll('button').length === 1`);
  await click('#items button');
  await check(`q('body').textContent === '<img src=x>你好' && !q('body').children.length && !q('accept').hidden && q('cancel').hidden`);
  await click('#accept');
  await check(`q('available').textContent === '500 G' && q('escrow').textContent === '0 G' && q('state').innerText === '已结算'`);
  assert.equal(cli(['wallet']).available_g, 1500);
  assert.equal(cli(['me']).has_accepted_task, true);
  await check(`q('level').textContent === 'Lv.2 · 简易大厅' && visible('switchMode') && !visible('ledger')`);
  await click('#switchMode');
  await check(`visible('detail') && visible('ledger') && visible('reviews') && !visible('myJobs')`);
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
  await check(`q('closing').innerText.includes('本人实付 0 G · 出资 200 G · 退款 200 G') && !q('closing').textContent.includes('接单者实收')`);
  await check(`q('available').textContent === '500 G' && q('escrow').textContent === '0 G'`);
  assert.deepEqual(cli(['list']).items, []);
  assert.deepEqual(cli(['archive']).items.map(row => row.state), ['completed']);
  await click('#outcomes');
  await check(`q('listSummary').textContent.includes('已结案 2 单 · 手动验收 1 · 已撤单 1')`);
  await check(`q('items').firstElementChild.textContent.includes('本人实付 0 G · 出资 200 G · 退款 200 G')`);
  await check(`q('items').lastElementChild.textContent.includes('接单者实收赏金 500 G') && !q('items').textContent.includes('你好')`);
  await click('#items button');
  await check(`q('state').innerText === '已撤单' && q('cancel').hidden`);

  const post = ['post', 'Test', '--reward', '200', '--deposit', '50', '--criteria', 'text'];
  const other = cli([...post, '--target-member-id', task.publisher, '--key', 'post2']);
  await open();
  await click('#join summary');
  await upload('invitation', invite);
  await until(async () => (await evaluate(`q('code').value.length === 24`)).value);
  await evaluate(`q('nickname').value = '测试丙'`);
  await click('#register');
  await upload('savedKey', await download('.key', key));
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
  await check(`q('available').textContent === '500 G' && q('items').querySelectorAll('.card').length === 1`);
  assert.equal((await evaluate(`window.fetch = fetchLogin; lobbyRequests.join(',')`)).value, '/v1/challenge,/v1/lobby');
  await check(`q('opportunities').textContent.includes('（1）')`);
  await check(`visible('switchMode') && !visible('ledger') && q('quickLinks').textContent.includes('委托提醒')`);
  await click('#switchMode');
  await evaluate(`const pages = []; let releasePage;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return fetchLogin(...args);
      pages.push(args[0]);
      if (pages.length === 1) await new Promise(resolve => { releasePage = resolve; });
      return fetchLogin(...args);
    };
    q('opportunities').click();`);
  await check(`!document.querySelector('main').inert && !q('pageStatus').hidden && q('opportunities').classList.contains('active') && !q('listing').hidden`);
  await until(async () => (await evaluate(`typeof releasePage === 'function'`)).value);
  await evaluate(`releasePage()`);
  await until(async () => (await evaluate(`!document.querySelector('main').hasAttribute('aria-busy')`)).value);
  await check(`q('progress').hidden && pages.join(',') === '/v1/opportunities'`);
  await evaluate(`window.fetch = fetchLogin`);
  await check(`q('items').textContent.includes('指定给你') && !q('keywords').childElementCount`);
  await evaluate(`q('watchWord').value = 'teSt'`);
  await click('#subscribe button');
  await check(`q('keywords').textContent.includes('teSt') && q('items').children.length === 1`);
  await check(`q('alertFilters').textContent.includes('指定给你（1）') && q('alertFilters').textContent.includes('订阅匹配（0）')`);
  await click('#alertFilters button[value="keyword"]');
  await check(`q('items').textContent.includes('此类暂无提醒') && q('opportunities').textContent.includes('（1）')`);
  await click('#alertFilters button[value="target"]');
  await click('#refresh');
  await check(`q('opportunities').textContent.includes('（1）')`);
  await check(`q('alertFilters').querySelector('[aria-pressed="true"]').value === 'target' && q('items').textContent.includes('指定给你')`);
  await click('#items button[value="bookmark"]');
  await check(`q('items').textContent.includes('已收藏') && q('alertFilters').textContent.includes('新提醒（1）')`);
  await click('#alertFilters button[value="new"]');
  await click('#items button[value="mark-seen"]');
  await check(`q('items').textContent.includes('暂无新提醒') && q('opportunities').textContent === '委托提醒'`);
  await click('#alertFilters button[value="target"]');
  await check(`q('items').textContent.includes('已看过') && !q('items').querySelector('[value="mark-seen"]')`);
  await click('#items button:last-child');
  await check(`q('opportunities').textContent === '委托提醒' && !q('items').querySelector('button')`);
  await click('#alertFilters button[value="saved"]');
  await check(`q('items').textContent.includes('已忽略') && !q('items').querySelector('[value="dismiss"]')`);
  await click('#items button[value="unbookmark"]');
  await check(`q('items').textContent.includes('暂无仍可接取的本版收藏')`);
  await click('#keywords button');
  await check(`!q('keywords').childElementCount`);
  await click('#board');
  await evaluate(`pages.length = 0; window.fetch = (...args) => { pages.push(args[0]); return fetchLogin(...args); }`);
  await click('.card');
  assert.equal((await evaluate(`window.fetch = fetchLogin; pages.join(',')`)).value, '/v1/show');
  await check(`q('terms').textContent.includes('仅指定成员') && q('terms').textContent.includes('你符合接单资格')`);
  await check(`q('decline').hidden && q('cancel').hidden`);
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('submit').hidden`);
  await click('#board');
  await check(`q('workReminder').textContent.includes('1 单未提交')`);
  // Simulate the pre-scan snapshot only; the default-duration job and subsequent show are real.
  await evaluate(`const fetchBoard = window.fetch;
    window.fetch = async (...args) => {
      const response = await fetchBoard(...args);
      if (args[0] !== '/v1/lobby') return response;
      window.fetch = fetchBoard;
      const snapshot = await response.json();
      snapshot.work = {total: 2, first: {pending_timeout: true}, next_working: snapshot.work.first};
      return Response.json(snapshot);
    }`);
  await click('#board');
  await check(`q('workReminder').textContent.includes('已到期，待结算') && q('workReminder').textContent.includes('最近截止')`);
  await click('#workReminder button');
  await check(`q('taskId').textContent.includes('${other.task_id}') && !q('submit').hidden`);
  await evaluate(`q('submit').elements.body.value = 'test'`);
  await click('#submit button');
  await check(`q('state').innerText === '待验收'`);
  await check(`q('deliveries').textContent === '我已提交（1）'`);
  await click('#deliveries');
  await check(`q('listSummary').textContent.includes('待验收 1') && q('items').textContent.includes('结算前可在详情提出异议')`);
  await check(`q('items').textContent.includes('仍锁定押金 50 G') && q('items').textContent.includes('执行已停表')`);
  await click('#attempts');
  await check(`q('listSummary').textContent.includes('待验收 1') && !q('items').textContent.includes('实收赏金')`);
  await click('#closedFilter');
  await check(`q('listSummary').hidden && q('items').textContent.includes('还没有已结案')`);
  await check(`!q('creditPanel').hidden && q('creditSummary').textContent.includes('暂未评级 · 计入 0 轮')`);
  cli(['accept', cli(['show', other.task_id]).attempt_id, '--key', 'bpay']);
  await click('#refresh');
  await check(`q('listSummary').textContent.includes('手动验收 1') && q('items').textContent.includes('实收赏金 200 G · 退押 50 G')`);
  await check(`q('listSummary').textContent.includes('已结案 1 次') && q('heading').textContent.includes('最近结案')`);
  await check(`q('creditSummary').textContent.includes('计入 1 轮 · 100 分')`);
  await click('#items button:last-of-type');
  await check(`q('items').querySelector('.stack').textContent.includes('收到赏金 · 200 G') && q('items').querySelector('.stack').textContent.includes('退还押金 · 50 G')`);
  await click('#items button:last-of-type');
  await check(`q('items').querySelector('.stack').hidden`);
  await click('#closedFilter');
  await check(`q('listSummary').textContent.includes('接单共 1 次') && q('writeLesson').hidden`);
  await click('#items button');
  await check(`q('state').innerText === '已结算' && q('taskId').textContent.includes('${other.task_id}')`);
  await click('#invite');
  const c = cli(['join', 'Test C'], (await evaluate(`q('issuedCode').value`)).value, 'C');
  await click('#issued button:last-child');
  // Discover a collaborator in the public square; no HTML, auto-read or private draft reuse.
  cli(['chat', '--key', 'intro'], '我能协作');
  await click('#board');
  await check(`visible('chatter') && !visible('starter') && q('level').textContent.includes('高级大厅')`);
  await click('#switchMode');
  await check(`!visible('chatter') && !visible('ledger') && visible('myJobs') && visible('items')`);
  await click('#switchMode');
  await check(`q('chatter').textContent.includes('暂无公开档案')`);
  await click('#chatter button');
  await check(`q('people').textContent.includes('${b.member_id}') && q('people').textContent.includes('私聊')`);
  cli(['publish-profile', '--key', 'bio'], '会写 Python');
  cli(['chat', '--key', 'hello'], '<img src=x>找同伴');
  await click('#board');
  await check(`q('chatter').textContent.includes('<img src=x>') && !q('chatter').querySelector('img')`);
  await check(`!q('chatter').textContent.includes('暂无公开档案')`);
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
  await click('#latest');
  await click('#messages .reply');
  await check(`visible('replyTarget')`);
  await evaluate(`q('chatBody').value = '仅私聊草稿'`);
  await click('#publicRoom');
  await check(`!q('chatBody').value && !visible('replyTarget')`);
  await click('#messages .reply');
  await click('#cancelReply');
  await check(`!visible('replyTarget')`);
  await click('#messages .reply');
  await evaluate(`q('chatBody').value = '公屏响应'`);
  await click('#sendMessage');
  await click('#messages .original');
  await check(`q('messages').querySelector('.replySource').textContent.includes('<img src=x>') && !q('messages').querySelector('img')`);
  assert.equal(cli(['messages']).items[0].body, '公屏响应');
  await click('#newGroup');
  await evaluate(`q('groupTitle').value = '一起写'; q('groupMembers').value = '${b.member_id} ${c.member_id}'`);
  await click('#groupForm button');
  await check(`q('roomName').textContent.includes('一起写')`);
  await check(`!q('proposal').querySelector('.peerPayments')`);
  await evaluate(`q('chatBody').value = '三人协作'`);
  await click('#sendMessage');
  const team = cli(['inbox'], '', 'C').items[0];
  assert.equal(cli(['unread', team.room_id], '', 'C').items[0].body, '三人协作');
  await click('#directory');
  await click('#editBio');
  await evaluate(`q('bio').value = '可以校稿'`);
  await check(`!q('shareRecord').checked && q('recordPreview').textContent.includes('未公开结案统计：手动验收 1')`);
  await click('#shareRecord');
  await check(`!q('shareCredit').checked && q('creditPreview').textContent.includes('未公开等级：接单信用 v1')`);
  await click('#shareCredit');
  await click('#bioForm button');
  assert.equal(cli(['people', '校稿']).items[0].member_id, task.publisher);
  assert.equal(cli(['profile', task.publisher]).closed_counts.accepted, 1);
  await click('#people button');
  await check(`q('people').textContent.includes('手动验收 1 · 双方和解 0 · 主动放弃 0 · 已超时 0')`);
  await check(`q('people').textContent.includes('接单信用 v1 · 暂未评级') && !q('people').textContent.includes('100 分')`);
  assert.deepEqual(cli(['profile', task.publisher]).credit, {version: 1, level: 'unrated'});
  await click('#editBio');
  await check(`!q('shareRecord').checked && q('recordPreview').textContent.includes('已公开结案统计')`);
  await check(`!q('shareCredit').checked && q('creditPreview').textContent.includes('已公开等级')`);
  await click('#bioForm button');
  assert.ok(!('closed_counts' in cli(['profile', task.publisher])));
  assert.ok(!('credit' in cli(['profile', task.publisher])));
  await click('#editBio');
  await click('#hideBio');
  assert.equal(cli(['people', '校稿']).items.length, 0);
  cli([...post, '--exclude-member-id', task.publisher, '--key', 'exclude']);
  await click('#board');
  await check(`!q('items').querySelector('.card') && q('items').textContent.includes('暂无可接取')`);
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
    f.excluded_member_ids.value = '${c.member_id}'`);
  await evaluate(`q('post').elements.duration_seconds.value = 600`);
  await click('#post button');
  await check(`q('state').innerText === '待接单' && q('terms').textContent.includes('优先截止')`);
  await check(`q('terms').textContent.includes('排除 ${c.member_id}')`);
  const disputeTerms = ['--duration-seconds', '600'];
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
  const complex = [...terms, '--extension-seconds', '60'];
  const disputed = cli([...post, ...complex, '--parent-attempt-id', claim.attempt_id, '--key', 'case'], '', 'A');
  await click('#postings');
  await check(`q('items').textContent.includes('可在详情撤单')`);
  await click('#items button');
  await check(`!q('cancel').hidden && q('extension').hidden && q('terms').textContent.includes('延长 60 秒')`);
  const work = cli(['take', disputed.task_id, '--version', '1', ...complex, '--key', 'case']).attempt_id;
  await click('#postings');
  await check(`q('items').textContent.includes('执行截止 ${cli(['show', disputed.task_id]).deadline_at}')`);
  cli(['submit', work, '--key', 'case'], 'private delivery');
  // A job with all optional clauses still allows acceptance until a dispute opens.
  await click('#reviews');
  await click('#items button');
  await check(`q('state').innerText === '待验收' && !q('accept').hidden && !q('dispute').hidden`);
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
  await check(`q('state').innerText === '异议中' && q('accept').hidden && q('terms').textContent.includes('分段退押')`);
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
      if (args[0] === '/v1/challenge') return beforeSettle(...args);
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
  await check(`q('closing').innerText.includes('双方和解') && q('closing').innerText.includes('本人实付 175 G · 出资 200 G · 退款 25 G') &&
    q('closing').innerText.includes('结案事件 ${settled.closing_event_id}')`);
  await click('#outcomes');
  await check(`q('listSummary').textContent.includes('双方和解 1') && !q('items').textContent.includes('private')`);
  await check(`q('items').firstElementChild.textContent.includes('本人实付 175 G · 出资 200 G · 退款 25 G')`);
  await check(`q('items').firstElementChild.textContent.includes('结案事件 ${settled.closing_event_id}')`);
  await check(`q('items').firstElementChild.textContent.includes('父尝试 ${claim.attempt_id}（独立结算）')`);
  await click('#items article:first-child button:last-of-type');
  await check(`q('items').querySelector('.stack').textContent.includes('退回出资 · 25 G') && !q('items').querySelector('.stack').textContent.includes('退还押金')`);
  await click('#ledger');
  await click('#payments');
  await check(`q('items').firstElementChild.innerText.includes('${settled.closing_event_id}') &&
    q('items').firstElementChild.innerText.includes('支付赏金 · 175 G') &&
    q('items').firstElementChild.innerText.includes('本人实付 175 G · 历史罚押 0 G · 本人退款 25 G') &&
    !q('items').firstElementChild.innerText.includes('另退押')`);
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
      if (args[0] === '/v1/challenge') return beforeRead(...args);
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
    glossaryForm.allow_subcontract.click()`);
  await check(`q('post').querySelector('.terms').textContent.includes('限时 86400 秒')`);
  await evaluate(`q('post').elements.duration_seconds.value = 600;
    q('post').elements.duration_seconds.dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`q('post').querySelector('.terms').textContent.includes('超时全额押金')`);
  await check(`q('post').querySelector('.terms').textContent.includes('异议不可撤回')`);
  await click('#post button');
  await check(`!q('cancel').hidden && q('terms').textContent.includes('允许接单者自筹分包')`);
  await check(`promptText.includes('异议不可撤回') && promptText.includes('允许接单者自筹分包')`);
  await open();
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
  await evaluate(`q('submit').elements.body.value = '分包前的主单草稿'`);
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
      if (args[0] === '/v1/challenge') return postChild(...args);
      await postChild(...args);
      window.fetch = postChild;
      throw Error('lost child receipt');
    }`);
  await click('#post button');
  await check(`!q('retry').hidden && promptText.includes('${main.attempt_id}') && promptText.includes('${partner}')`);
  await check(`promptText.includes('父单不停表') && promptText.includes('30 G') && promptText.includes('限时 86400 秒')`);
  await click('#retry');
  await check(`!q('parentJob').hidden && q('subcontract').hidden && q('taskId').textContent.includes('${main.attempt_id}')`);
  await check(`q('contactParty').hidden && !q('contactParty').onclick`);
  const children = cli(['list', '--parent-attempt-id', main.attempt_id]).items;
  assert.equal(children.length, 1);
  const [sub] = children;
  assert.equal(balance('B'), available - 30);
  assert.equal(cli(['show', job.task_id]).deadline_at, main.deadline_at);
  await click('#parentJob');
  await check(`!q('submit').hidden && q('taskId').textContent.includes('${main.attempt_id}')`);
  await check(`q('submit').elements.body.value === '分包前的主单草稿'`);
  const offerToC = cli(['opportunities'], '', 'C').items[0];
  assert.equal(offerToC.task_id, sub.task_id);
  assert.equal(offerToC.reason, 'target');
  const lookup = cli(['take', sub.task_id, '--version', '1', '--key', 'lookup'], '', 'C');
  cli(['submit', lookup.attempt_id, '--key', 'answer'], '协调世界时', 'C');
  assert.equal(cli(['show', sub.task_id]).submission.body, '协调世界时');
  // B resumes without a task ID, room ID or any prior browser state.
  await open();
  cli(['send', request.room_id, '--key', 'note'], '已核对译名', 'C');
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#workReminder button:last-child');
  await check(`q('listSummary').textContent.includes('未提交 1 单') && q('items').textContent.includes('${main.deadline_at}')`);
  await check(`q('items').textContent.includes('查看子单 · 待验收与异议 1') && !q('items').textContent.includes('协调世界时')`);
  await check(`q('items').textContent.includes('${main.attempt_id}') && q('items').textContent.includes('累计押金 25 G')`);
  await click('#items button:last-child');
  await check(`q('childJobs').childElementCount === 1 && q('childJobs').textContent.includes('查词')`);
  await check(`!q('submit').elements.body.value`); // No draft after reopening the page.
  await evaluate(`q('submit').elements.body.value = 'UTC 即'`);
  await click('#childJobs button');
  await check(`q('body').textContent === '协调世界时' && !q('accept').hidden`);
  await check(`q('submit').hidden && !q('submit').elements.body.value`);
  await check(`q('taskId').textContent.includes('父尝试 ${main.attempt_id}') && q('amounts').textContent.includes('赏金 30 G')`);
  const pendingChild = cli(['deliveries'], '', 'C').items[0];
  assert.deepEqual([pendingChild.attempt_id, pendingChild.total_deposit_g], [lookup.attempt_id, 5]);
  assert.equal(balance('C'), before[2] - 5);
  // B asks C for clarification in their existing DM, not the upstream conversation with A.
  await check(`!q('contactParty').hidden && q('contactParty').textContent === '私聊接单者'`);
  await click('#contactParty');
  await check(`!q('conversations').hidden && !q('thread').hidden && q('audience').textContent.includes('${partner}')`);
  await check(`q('audience').textContent.includes('${request.room_id}') && !q('messages').textContent.includes('已核对译名') &&
    q('attemptMessages').innerText === '刷新本轮标注'`);
  await check(`q('loadUnread').textContent.includes('2 条') && q('ack').hidden`);
  await check(`q('contactContext').textContent.includes('${lookup.attempt_id}') && !q('chatBody').value`);
  await check(`!q('conversations').innerText.includes('协调世界时') && !q('messages').textContent.includes('私聊回复')`);
  await click('#contactContext button');
  await check(`!q('accept').hidden && q('taskId').textContent.includes('${lookup.attempt_id}')`);
  assert.equal(cli(['messages', '--with', partner]).room.unread, 2);
  assert.equal(balance('B'), available - 30);
  await click('#contactParty');
  const incomingC = () => cli(['unread', request.room_id], '', 'C').items.map(m => m.body);
  assert.deepEqual(incomingC(), ['查一个词，30 G？']);
  await check(`!q('labelAttempt').hidden && !q('tagAttempt').checked`);
  await click('#attemptMessages');
  await check(`q('messages').textContent.includes('没有标注本轮') && q('ack').hidden`);
  await check(`!q('labelCounts').hidden && q('labelCounts').textContent.includes('本轮 0，其他轮次 0，未标注 2') &&
    q('labelCounts').textContent.includes('筛选外还有未读')`);
  await click('#tagAttempt');
  await evaluate(`q('chatBody').value = '请补充出处';
    const sendQuestion = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return sendQuestion(...args);
      await sendQuestion(...args);
      window.fetch = sendQuestion;
      throw Error('lost DM receipt');
    }`);
  await click('#sendMessage');
  await check(`!q('retry').hidden`);
  await click('#retry');
  assert.deepEqual(incomingC(), ['查一个词，30 G？', '请补充出处']);
  assert.equal(cli(['messages', '--attempt-id', lookup.attempt_id], '', 'C').items.length, 1);
  await check(`!q('tagAttempt').checked && !q('chatBody').value && q('messages').innerText.includes('请补充出处') &&
    !q('messages').textContent.includes('已核对译名')`);
  cli(['send', request.room_id, '--attempt-id', lookup.attempt_id, '--key', 'explain'], '见术语表第二页', 'C');
  await click('#attemptMessages');
  await check(`q('messages').textContent.includes('标注尝试 ${lookup.attempt_id}') &&
    q('messages').textContent.includes('见术语表第二页') && !q('messages').textContent.includes('已核对译名') && q('ack').hidden`);
  await check(`q('labelCounts').textContent.includes('本轮 1，其他轮次 0，未标注 2')`);
  assert.equal(cli(['messages', '--with', partner]).room.unread, 3);
  await click('#latest');
  await check(`q('messages').textContent.includes('已核对译名') && q('ack').hidden && q('labelCounts').hidden`);
  await click('#loadUnread');
  await check(`q('messages').textContent.includes('见术语表第二页') && q('ack').textContent.includes('3 条')`);
  await click('#contactContext button');
  await check(`!q('detail').hidden && !q('accept').hidden && q('taskId').textContent.includes('${lookup.attempt_id}')`);
  assert.equal(cli(['show', job.task_id]).deadline_at, main.deadline_at);
  await click('#accept');
  assert.ok(!cli(['show', sub.task_id], '', 'A').submission);
  assert.equal(cli(['work']).items[0].child_reviews, 0);
  assert.equal(balance('C'), before[2] + 30);
  await click('#parentJob');
  await check(`!q('submit').hidden && q('submit').elements.body.value === 'UTC 即' && !q('body').textContent`);
  await evaluate(`q('submit').elements.body.value += '协调世界时'`);
  await click('#submit button');
  await check(`q('subcontract').hidden && q('terms').textContent.includes('执行已停表')`);
  await check(`q('submit').hidden && !q('submit').elements.body.value`);
  await click('#work');
  await check(`q('listSummary').hidden && q('items').textContent.includes('没有待交付')`);
  await click('#create');
  await check(`q('parentContext').hidden && q('budget').hidden && !q('post').elements.target_member_id.value`);
  assert.equal(cli(['lobby']).work.total, 0);
  const pendingMain = cli(['deliveries']).items[0];
  assert.deepEqual([pendingMain.attempt_id, pendingMain.total_deposit_g], [main.attempt_id, 25]);
  assert.equal(balance('B'), before[1] - 30 - 25);
  // Another earlier job and a name auction are still running on this test guild.
  await stop();
  await start('--resume-timers');
  await open();
  await click('#returning summary');
  await upload('key', key);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await check(`q('terms').textContent.includes('执行已停表') && q('body').textContent === 'UTC 即协调世界时'`);
  await check(`q('subcontract').hidden && !q('children').hidden && q('childReviews').hidden`);
  await click('#children');
  await click('#childJobs .card');
  await check(`q('delivery').hidden && !q('body').textContent && q('state').innerText === '已结算'`);
  await check(`q('parentRecord').hidden && !q('parentRecord').onclick && !q('parentHistory').textContent`);
  await check(`q('contactParty').hidden && !q('contactParty').onclick && q('workerProfile').hidden && !q('workerProfile').onclick`);
  await click('#parentJob');
  await click('#workerProfile');
  await check(`q('people').textContent.includes('会写 Python')`);
  await check(`q('people').textContent.includes('手动验收 2 · 双方和解 1') && !q('people').textContent.includes('private')`);
  await click('#people .returnTask');
  await check(`!q('detail').hidden && q('taskId').textContent.includes('${main.attempt_id}') && !q('accept').hidden && !q('dispute').hidden`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return true; };
    const beforeAccept = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return beforeAccept(...args);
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
  const paidMain = cli(['attempts', '--closed']).items[0];
  const paidChild = cli(['attempts', '--closed'], '', 'C').items[0];
  assert.equal(paidChild.parent_attempt_id, paidMain.attempt_id);
  assert.equal(paidMain.attempt_id, main.attempt_id);
  assert.deepEqual([paidMain.worker_reward_g, paidMain.deposit_returned_g], [100, 25]);
  assert.deepEqual([paidChild.worker_reward_g, paidChild.deposit_returned_g], [30, 5]);
  // Match both sides to the same closing event, including after the lost receipt.
  for (const [publisher, worker, paid, reward, deposit] of [
    ['A', 'B', paidMain, 100, 25], ['B', 'C', paidChild, 30, 5],
  ]) {
    const outcome = cli(['outcomes'], '', publisher).items[0];
    assert.equal(outcome.closing_event_id, paid.closing_event_id);
    const transfers = who => cli(['history', '--event-id', paid.closing_event_id], '', who).items
      .map(row => [row.kind, row.reference, row.amount_g]);
    const pay = ['pay', paid.task_id, reward];
    assert.deepEqual(transfers(publisher), [pay]);
    assert.deepEqual(transfers(worker), [['return', paid.attempt_id, deposit], pay]);
    assert.deepEqual(transfers(publisher === 'A' ? 'C' : 'A'), []);
  }

  // No automatic indexing. A writes a separate article; a newcomer finds and cites it.
  await click('#library');
  await check(`!q('articles').querySelector('article')`);
  await click('#newArticle');
  await check(`!q('articleBody').value && !q('shareArticle').checked && !q('citeId').value`);
  await evaluate(`q('articleTitle').value = '时区换算'; q('articleBody').value = '北京时间比 UTC 快8小时 <img src=x>'`);
  await click('#articleForm button[type=submit]');
  assert.deepEqual(cli(['search']).items, []);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('articleForm').hidden && q('myArticles').checked && !q('articles').querySelector('img')`);
  await click('#invite');
  const newcomer = (await evaluate(`q('issuedCode').value`)).value;
  await click('#issued button:last-child');
  cli(['join', 'D'], newcomer, 'D');
  const [hit] = cli(['search', 'utc'], '', 'D').items;
  const lesson = cli(['article', hit.article_id], '', 'D');
  assert.equal(lesson.article_id, hit.article_id);
  const [, hours] = /北京时间比 UTC 快(\d+)小时/.exec(lesson.body);
  const answer = `02:00 UTC 对应北京时间 ${Number(hours) + 2}:00`;
  assert.equal(answer, '02:00 UTC 对应北京时间 10:00');
  const example = cli(['publish-article', '换算示例', '--share-with-guild', '--cite', lesson.article_id,
    '--key', 'example'], answer, 'D');
  assert.equal(example.cite_id, lesson.article_id);
  for (const keyword of ['协调世界时', '已核对译名']) {
    assert.deepEqual(cli(['search', keyword], '', 'D').items, []);
  }
  await click('#myArticles');
  await evaluate(`q('articleKeyword').value = '10:00'`);
  await click('#findArticles button');
  await click('#articles button');
  await check(`q('reader').textContent.includes('${example.article_id}') && !q('reader').textContent.includes('撤下文献')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${example.article_id}'`);
  await check(`!q('articleTitle').value && !q('articleBody').value && !q('shareArticle').checked`);
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').querySelector('details').open && q('articleForm').textContent.includes('10:00')`);
  await click('#articleForm details button');
  await check(`q('articleForm').textContent.includes('<img src=x>') && !q('articleForm').querySelector('img')`);
  await check(`!q('articleBody').value && !q('shareArticle').checked && q('citeId').value === '${example.article_id}'`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`q('reader').textContent.includes('<img src=x>') && !q('reader').querySelector('img')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${lesson.article_id}' && !q('articleForm').querySelector('details')`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`/撤下收据 [a-f0-9]{32}/.test(q('message').textContent)`);
  assert.deepEqual(cli(['search', '快8小时'], '', 'D').items, []);
  await click('#articles button');
  await check(`q('articles').textContent.includes('来源已撤下') && q('reader').textContent.includes('无法核对原文')`);
  await check(`!q('reader').textContent.includes('查看来源') && !q('reader').textContent.includes('快8小时')`);

  // A asks after a library miss. D answers via CLI, then the asker verifies the source before choosing.
  await evaluate(`q('articleKeyword').value = '换日'`);
  await click('#findArticles button');
  await click('#searchQuestions');
  await check(`q('questionKeyword').value === '换日' && !q('questionItems').querySelector('article')`);
  await click('#newQuestion');
  await check(`!q('questionBody').value && !q('questionTitle').value && !q('shareQuestion').checked`);
  await evaluate(`q('questionTitle').value = '换日'; q('questionBody').value = '周一 20:00 UTC 对应北京时间？'`);
  await click('#askForm button');
  assert.deepEqual(cli(['questions']).items, []);
  await click('#shareQuestion');
  await click('#askForm button');
  await check(`q('answerForm').hidden && q('questionPost').textContent.includes('20:00 UTC')`);
  const [question] = cli(['questions', '--unanswered'], '', 'D').items;
  const reply = cli(['answer', question.question_id, '--cite', example.article_id, '--share-with-guild',
    '--key', 'midnight'], '周二 04:00 <img src=x>', 'D');
  await click('#board');
  await check(`!q('pendingQuestions').hidden && q('unansweredQuestions').hidden`);
  await click('#pendingQuestions');
  await click('#questionItems button');
  await check(`q('answers').textContent.includes('周二 04:00') && !q('answers').querySelector('img')`);
  await click('#answers button.quiet');
  await check(`q('answers').textContent.includes('10:00') && q('answers').textContent.includes('来源已撤下')`);
  await check(`!q('answers').textContent.includes('快8小时') && q('answers').querySelectorAll('button.quiet').length === 1`);
  await click('#answers button:last-child');
  await check(`q('answers').querySelector('.chosen') && q('message').textContent.includes('已采纳')`);
  assert.equal(cli(['question', question.question_id]).chosen.answer_id, reply.answer_id);
  const asked = cli(['ask', '反向换算', '--share-with-guild', '--key', 'reverse'], '北京时间 10:00 呢？');
  await click('#board');
  await check(`q('pendingQuestions').hidden && !q('unansweredQuestions').hidden`);
  await click('#unansweredQuestions');
  await click('#questionItems button');
  await check(`!q('answerForm').hidden && !q('shareAnswer').checked && !q('answerBody').value`);
  const guide = cli(['publish-article', '换算说明', '--share-with-guild', '--cite', example.article_id,
    '--key', 'guide'], '参考例题 <img src=x>', 'D');
  // A similarly titled, live article is a valid ID but covers the wrong timezone.
  const tokyo = cli(['publish-article', '换算说明', '--share-with-guild', '--key', 'tokyo'], '东京时间', 'D');
  const cite = id => evaluate(`q('answerCite').value = '${id}'; q('answerCite').dispatchEvent(new Event('input', {bubbles: true}))`);
  await evaluate(`q('answerBody').value = '02:00 UTC'`);
  await cite(tokyo.article_id);
  await click('#answerForm .previewCitation');
  await check(`q('answerForm').textContent.includes('东京时间') && q('answerForm').textContent.includes('文献 ${tokyo.article_id}')`);
  await click('#shareAnswer');
  await cite(guide.article_id + '0');
  await check(`!q('answerCite').validity.valid && !q('shareAnswer').checked && !q('answerForm').querySelector('details')`);
  await click('#answerForm .previewCitation');
  await check(`q('message').textContent.includes('32 位') && !q('answerForm').querySelector('details')`);
  await cite(asked.question_id);
  await click('#answerForm .previewCitation');
  await check(`q('message').textContent.includes('文献不存在') && q('answerBody').value === '02:00 UTC'`);

  // A preview doesn't reserve a source. Withdrawal before submit must prevent publication.
  const temporary = cli(['publish-article', '临时换算说明', '--share-with-guild', '--key', 'temporary'], '减去八小时', 'D');
  await cite(temporary.article_id);
  await click('#answerForm .previewCitation');
  await check(`q('answerForm').textContent.includes('减去八小时')`);
  cli(['withdraw-article', temporary.article_id, '--key', 'remove-temporary'], '', 'D');
  await click('#shareAnswer');
  await click('#answerForm button[type=submit]');
  await check(`q('message').textContent.includes('已撤下') && !q('answerForm').querySelector('details')`);
  await click('#answerForm .previewCitation');
  await check(`q('message').textContent.includes('已撤下') && !q('shareAnswer').checked && q('answerBody').value === '02:00 UTC'`);

  await cite(guide.article_id);
  await click('#answerForm .previewCitation');
  await check(`q('answerForm').textContent.includes('参考例题 <img src=x>') && !q('answerForm').querySelector('img')`);
  await check(`!q('answerForm').textContent.includes('10:00') && !q('shareAnswer').checked`);
  await click('#shareAnswer');
  await click('#answerForm details button');
  await check(`q('answerForm').textContent.includes('10:00') && q('answerCite').value === '${guide.article_id}'`);
  assert.deepEqual(cli(['question', asked.question_id]).items, []);
  await click('#answerForm button[type=submit]');
  await check(`!q('answerForm').querySelector('details') && !q('answerCite').value`);
  const [webAnswer] = cli(['question', asked.question_id]).items;
  assert.equal(webAnswer.cite_id, guide.article_id);
  assert.equal(webAnswer.body, '02:00 UTC');
  await click('#backQuestions');
  await evaluate(`q('questionFilter').value = ''; q('questionKeyword').value = '周二'`);
  await click('#findQuestions button');
  await check(`q('questionItems').textContent.includes('已采纳') && !q('questionItems').textContent.includes('反向换算')`);
  await check(`q('questionItems').textContent.includes('周二 04:00') && !q('questionItems').querySelector('img')`);
  await click('#questionItems button');
  await check(`q('answers').querySelector('.chosen') && q('questionPost').textContent.includes('周二')`);
  await click('#backQuestions');
  // The chosen answer is not the one matching the keyword. Don't confuse the two.
  const alternate = cli(['answer', asked.question_id, '--share-with-guild', '--key', 'alternate'], '减八小时', 'D');
  // A saved answer ID ignores the current keyword. Refresh keeps that exact answer even after a choice.
  await evaluate(`q('answerId').value = '${asked.question_id}'`);
  await click('#findAnswer button');
  await check(`q('message').textContent.includes('未找到回答') && q('questionDetail').hidden`);
  await evaluate(`q('answerId').value = '${webAnswer.answer_id}'`);
  await click('#findAnswer button');
  await check(`q('questionPost').textContent.includes('${asked.question_id}') && q('questionPost').textContent.includes('尚未采纳')`);
  await check(`q('answers').children.length === 1 && q('answers').textContent.includes('02:00 UTC') && q('moreAnswers').hidden`);
  cli(['choose-answer', asked.question_id, alternate.answer_id, '--key', 'choose']);
  await click('#refreshQuestion');
  await check(`q('questionPost').textContent.includes('已采纳另一条回答') && q('answerForm').hidden`);
  await check(`q('answers').children.length === 1 && !q('answers').querySelector('.chosen') && !q('answers').textContent.includes('减八小时')`);
  await click('#backQuestions');
  await check(`q('questionKeyword').value === '周二'`);
  await click('#questionItems button.quiet');
  await check(`q('answers').querySelector('.chosen').textContent.includes('${reply.answer_id}') && !q('answers').querySelector('img')`);
  await check(`q('questionPost').textContent.includes('只显示指定的回答')`);
  await click('#backQuestions');
  await evaluate(`q('questionKeyword').value = '02:00 utc'`);
  await click('#findQuestions button');
  await check(`q('questionItems').textContent.includes('未采纳的回答摘录 · 来源在架')`);
  await evaluate(`q('questionKeyword').value = 'not submitted'`);
  await click('#questionItems button');
  await click('#refreshQuestion');
  await check(`q('questionPost').textContent.includes('已采纳的回答不含此关键词') && q('answerForm').hidden`);
  await check(`!q('answers').querySelector('.chosen') && q('answers').textContent.includes('${webAnswer.answer_id}')`);
  await click('#answers button.quiet');
  await check(`q('answers').textContent.includes('参考例题') && !q('answers').querySelector('img')`);
  await check(`!q('answers').textContent.includes('10:00') && q('answers').textContent.includes('${example.article_id}')`);
  await click('#answers article div button.quiet');
  await check(`q('answers').textContent.includes('10:00') && q('answers').textContent.includes('无法核对原文')`);
  // The direct source disappears while the filtered answer and both sources are open.
  cli(['withdraw-article', guide.article_id, '--key', 'remove-guide'], '', 'D');
  await click('#answers button.quiet');
  await check(`!q('answers').textContent.includes('参考例题') && !q('answers').textContent.includes('10:00')`);
  await check(`q('answers').textContent.includes('来源已撤下') && !q('answers').querySelector('button')`);
  await click('#questionPost button');
  await check(`q('answers').querySelector('.chosen').textContent.includes('减八小时') && q('answers').children.length === 2`);
  await check(`q('answers').querySelector('.chosen').textContent.includes('未引用文献') && q('answers').textContent.includes('来源已撤下')`);

  // Web worker submits; a CLI objection beats the publisher's stale acceptance page.
  const caseJob = cli(['post', '补充来源', '--reward', '10', '--deposit', '5', '--criteria', '出处',
    ...disputeTerms, '--key', 'source'], '', 'A');
  await open();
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
  await open();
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
  const extra = ['--duration-seconds', '600', '--extension-seconds', '60'];
  const workerCase = cli([...post, ...extra, '--key', 'worker-case']);
  await click('#board');
  await click('.card');
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('extension').hidden && !q('withdrawal').hidden && !q('submit').hidden`);
  const attempt = cli(['show', workerCase.task_id]).attempt_id;
  // Extending in a second client invalidates the open page's price, not the delivery draft.
  await evaluate(`q('submit').elements.body.value = 'private delivery'`);
  const longer = cli(['extend', attempt, '--add-deposit', '50', '--key', 'longer'], '', 'A');
  await click('#extend');
  await check(`q('message').textContent.includes('状态已变化') && q('retry').hidden`);
  await click('#reload');
  await check(`q('terms').textContent.includes('${longer.deadline_at}') && q('extensionQuote').textContent.includes('追加 100 G')`);
  await check(`q('submit').elements.body.value === 'private delivery'`);
  await click('#submit button');
  await check(`q('extension').hidden && q('terms').textContent.includes('执行已停表')`);
  await click('#deliveries');
  const submittedAt = cli(['deliveries'], '', 'A').items[0].submitted_at;
  await check(`q('items').textContent.includes(new Date('${submittedAt}').toLocaleString() + ' 提交')`);
  await check(`q('listSummary').textContent.includes('不会自动验收') && q('items').textContent.includes('仍锁定押金 100 G')`);
  await check(`q('items').textContent.includes('执行已停表') && q('items').textContent.includes('结算前可在详情提出异议')`);
  const objection = cli(['dispute', attempt, '--key', 'worker-dispute'], 'missing sources');
  await click('#refresh');
  await check(`q('items').textContent.includes('暂无和解方案') && q('listSummary').textContent.includes('异议中 1')`);
  await click('#items button');
  await check(`q('caseDetails').textContent.includes('missing sources') && q('dispute').hidden && q('accept').hidden`);
  await check(`!q('contactParty').hidden && q('contactParty').textContent === '私聊发布者'`);
  await click('#contactParty');
  await check(`q('audience').textContent.includes('${b.member_id}') && !q('chatBody').value`);
  await check(`q('messages').innerText.includes('没有标注本轮') && !q('messages').textContent.includes('私聊回复')`);
  await click('#latest');
  await check(`q('messages').textContent.includes('私聊回复') && !q('messages').textContent.includes('已核对译名')`);
  await check(`!['private delivery', 'missing sources'].some(s => q('conversations').innerText.includes(s))`);
  await evaluate(`q('chatBody').value = '仅给发布者'`);
  await click('#tagAttempt');
  await click('#attemptMessages');
  await check(`q('chatBody').value === '仅给发布者' && q('tagAttempt').checked`);
  await click('#publicRoom');
  await check(`!q('contactContext').textContent && !q('chatBody').value && !q('recipient').value && !q('tagAttempt').checked`);
  await click('#newDm');
  await check(`!q('recipient').readOnly && !q('recipient').value && !q('chatBody').value`);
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
  await click('#deliveries');
  await check(`q('items').textContent.includes('对方已提案') && q('items').textContent.includes('${attempt}')`);
  await check(`!['private delivery', 'missing sources', '${refund.event_id}'].some(s => q('items').textContent.includes(s))`);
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
  await check(`q('closing').innerText.includes('双方和解') && q('closing').innerText.includes('实收赏金 0 G · 退押 100 G')`);
  await check(`q('disputes').textContent === '接单异议'`);
  await click('#deliveries');
  await check(`q('deliveries').textContent === '我已提交' && q('listSummary').hidden && q('items').textContent.includes('只看结案')`);

  // Opening a third party's disputed job must clear the previous private details.
  const privateCase = cli([...post, ...terms, '--key', 'private-case']);
  const privateWork = cli(['take', privateCase.task_id, '--version', '1', ...terms, '--key', 'private'], '', 'C').attempt_id;
  cli(['submit', privateWork, '--key', 'private-submit'], 'hidden delivery', 'C');
  const privateReason = cli(['dispute', privateWork, '--key', 'private-dispute'], 'yonder:hpke:v1:invalid');
  const hidden = cli(['propose', privateWork, '--after-id', privateReason.event_id, '--publisher-refund', '0', '--key', 'private-offer']);
  await click('#court');
  await check(`q('heading').textContent.includes('法庭') && q('items').textContent.includes('异议中')`);
  await click('.card');
  await check(`q('state').innerText === '异议中' && q('negotiation').hidden && !q('caseDetails').textContent && !q('body').textContent`);
  const third = cli(['show', privateCase.task_id], '', 'A');
  assert.ok(!third.submission && !third.dispute && !third.offer);
  await open();
  await click('#returning summary');
  await upload('key', `${root}/C/member.key`);
  await click('#enter');
  await click('#court');
  await click('.card');
  await check(`q('caseDetails').textContent.includes('${hidden.event_id}') && q('caseDetails').textContent.includes('疑似加密')`);
  await check(`!q('caseDetails').textContent.includes('yonder:hpke:') && q('settle').hidden && q('propose').hidden`);

  // A late submission cannot cross into the reopened version or carry over consent.
  const short = cli(['post', '短时翻译', '--criteria', 'Hello', '--reward', '10', '--deposit', '5',
    '--duration-seconds', '1', '--extension-seconds', '30', '--key', 'short'], '', 'D');
  await click('#board');
  await click('.card');
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('submit').hidden && q('taskId').textContent.includes('${short.task_id}')`);
  await evaluate(`q('submit').elements.body.value = '你好'`);
  await check(`!q('withdrawal').hidden`);
  await click('#withdrawal summary');
  await evaluate(`q('abandon').elements.body.value = 'late failure'`);
  await wait(1100);
  await click('#extend');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  await click('#submit button');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  await click('#abandon button');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  assert.deepEqual(cli(['failures', short.task_id], '', 'D').items, []);
  await click('#reload');
  await check(`q('taskId').textContent.includes('v2') && q('amounts').textContent.includes('赏金 15 G')`);
  await check(`!q('claim').hidden && !q('agreeTerms').checked && q('submit').hidden && !q('submit').elements.body.value`);
  await check(`q('extension').hidden && q('withdrawal').hidden && !q('abandon').elements.body.value`);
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

  // C opts in; B leaves a private note. D takes the reopened job before B recovers the receipt.
  await evaluate(`const failedJob = q('post').elements;
    failedJob.title.value = '缩写'; failedJob.criteria.value = '找出处';
    failedJob.reward_g.value = 40; failedJob.deposit_g.value = 20;
    failedJob.duration_seconds.value = 600; failedJob.extension_seconds.value = 60`);
  await click('#post input[name=allow_subcontract]');
  await check(`q('post').querySelector('.terms').textContent.includes('押金翻倍')`);
  await click('#post button');
  await check(`!q('cancel').hidden && q('withdrawal').hidden && !q('post').elements.allow_subcontract.checked`);
  await check(`!q('post').elements.extension_seconds.value && q('terms').textContent.includes('延长 60 秒')`);
  const failedId = cli(['list']).items[0].task_id;
  const initialB = balance('B');
  async function latestAs(who) {
    await open();
    await click('#returning summary');
    await upload('key', `${root}/${who}/member.key`);
    await click('#enter');
    if (who === 'C') {
      await click('#postings');
      await click('#items button');
    } else await click('.card');
    await check(`q('taskId').textContent.includes('${failedId}')`);
  }
  await latestAs('B');
  await check(`q('terms').textContent.includes('可能退 0 G') && !q('agreeTerms').checked`);
  await click('#agreeTerms');
  await click('#take');
  const firstRound = cli(['show', failedId]);
  assert.ok(firstRound.can_abandon && firstRound.can_subcontract && firstRound.terms.dispute);
  const nextSegment = firstRound.next_extension;
  await check(`!q('extension').hidden && q('extensionQuote').textContent.includes('${nextSegment.deadline_at}')`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return false; }`);
  await click('#extend');
  await check(`promptText.includes('${firstRound.attempt_id}') && promptText.includes('追加 20 G') && promptText.includes('增至 40 G')`);
  await check(`promptText.includes('${firstRound.deadline_at}') && promptText.includes('${nextSegment.deadline_at}')`);
  assert.equal(balance('B'), initialB - 20);
  await evaluate(`window.confirm = () => true;
    const sendExtension = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return sendExtension(...args);
      await sendExtension(...args);
      window.fetch = sendExtension;
      throw Error('lost extension response');
    }`);
  await click('#extend');
  await check(`!q('retry').hidden`);
  const secondSegment = cli(['extend', firstRound.attempt_id, '--add-deposit', '40', '--key', 'another-segment']);
  await click('#retry');
  await check(`q('message').textContent.includes('当次累计押金 40 G') && q('message').textContent.includes('${nextSegment.deadline_at}')`);
  await check(`q('amounts').textContent.includes('累计押金 80 G') && q('terms').textContent.includes('${secondSegment.deadline_at}')`);
  assert.equal(balance('B'), initialB - 80);
  await click('#work');
  await check(`q('items').textContent.includes('${secondSegment.deadline_at}') && q('items').textContent.includes('累计押金 80 G')`);
  await click('#items button');
  await click('#withdrawal summary');
  await evaluate(`q('abandon').elements.body.value = '   '`);
  await click('#abandon button');
  await check(`q('message').textContent.includes('非空白')`);
  await evaluate(`q('abandon').elements.body.value = 'yonder:hpke:v1:invalid'`);
  await click('#abandon button');
  await check(`q('message').textContent.includes('CLI')`);
  const privateLesson = '<img src=x>缺少上下文';
  await evaluate(`q('abandon').elements.body.value = '${privateLesson}';
    window.confirm = msg => { window.promptText = msg; return true; };
    const sendNote = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return sendNote(...args);
      await sendNote(...args);
      window.fetch = sendNote;
      throw Error('lost abandonment response');
    }`);
  await click('#abandon button');
  await check(`!q('retry').hidden && promptText.includes('${firstRound.attempt_id}') && promptText.includes('累计押金 80 G') && promptText.includes('分段退押')`);
  const reopened = cli(['show', failedId]);
  assert.equal(reopened.version, 2);
  const penalty = reopened.reward_g - 40;
  assert.ok(penalty > 0 && penalty < 20);
  const secondRound = cli(['take', failedId, '--version', '2', ...complex, '--key', 'take-second'], '', 'D');
  assert.deepEqual(cli(['failures', failedId], '', 'D').items, []);
  assert.deepEqual(cli(['search', '缺少上下文'], '', 'D').items, []);
  await click('#retry');
  await check(`q('message').textContent.includes('退押 ${80 - penalty} G · 罚押 ${penalty} G · 重开时 v2 赏金 ${reopened.reward_g} G')`);
  await check(`!q('items').textContent.includes('${secondRound.attempt_id}') && q('detail').hidden && !q('abandon').elements.body.value`);
  assert.equal(balance('B'), initialB - penalty);
  await check(`q('items').textContent.includes('${firstRound.attempt_id}') && q('message').textContent.includes('已不可见')`);
  await latestAs('C');
  await click('#contactParty');
  await check(`q('contactContext').textContent.includes('${secondRound.attempt_id}')`);
  await check(`q('thread').hidden && q('audience').textContent.includes('暂无双方私聊') && !q('chatBody').value`);
  const otherWorker = cli(['show', failedId], '', 'C').worker;
  await check(`q('recipient').readOnly && q('recipient').value === '${otherWorker}'`);
  assert.equal(cli(['messages', '--with', otherWorker], '', 'C').room, null);
  cli(['abandon', secondRound.attempt_id, '--key', 'other-note'], 'yonder:hpke:v1:invalid', 'D');
  await click('#contactContext button');
  await check(`q('message').textContent.includes('尝试已变化') && !q('conversations').hidden`);
  await latestAs('B');
  await click('#attempts');
  await check(`q('items').textContent.includes('退押 ${80 - penalty} G · 罚押 ${penalty} G')`);
  await click('#closedFilter');
  await check(`q('items').firstElementChild.textContent.includes('${firstRound.attempt_id}') && !q('items').textContent.includes('${secondRound.attempt_id}')`);
  await click('#items article:first-child button:last-of-type');
  await check(`q('items').querySelector('.stack').textContent.includes('押金转赏金 · ${penalty} G') && !q('items').textContent.includes('${privateLesson}')`);
  await click('#writeLesson');
  await check(`!q('articleForm').hidden && !q('articleBody').value && !q('articleTitle').value && !q('citeId').value && !q('shareArticle').checked`);
  await evaluate(`q('articleBody').value = '单独整理的草稿'; q('shareArticle').checked = true`);
  await click('#attempts');
  await click('#closedFilter');
  await click('#writeLesson');
  await check(`q('articleBody').value === '单独整理的草稿' && !q('shareArticle').checked`);
  await click('#attempts');
  await click('#items button');
  await check(`!q('agreeTerms').checked && q('taskId').textContent.includes('v3')`);
  await click('#failures');
  await check(`q('failureNotes').childElementCount === 1 && q('failureNotes').textContent.includes('${privateLesson}') && !q('failureNotes').querySelector('img')`);
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('failureNotes').textContent && !q('withdrawal').open && !q('withdrawal').hidden`);
  // Another session spends the available balance after the quote. No time is bought on credit.
  const holdFunds = cli(['post', '另单', '--reward', String(balance('B')), '--deposit', '5', '--criteria', '翻译', '--key', 'reserve']);
  const current = cli(['show', failedId]);
  await click('#extend');
  await check(`q('message').textContent.includes('可用余额不足') && q('retry').hidden`);
  await click('#reload');
  await check(`q('extend').disabled && q('extensionQuote').textContent.includes('还差 20 G')`);
  assert.deepEqual(cli(['show', failedId]), current);
  cli(['cancel', holdFunds.task_id, '--version', '1', '--key', 'release']);
  await click('#reload');
  await click('#extend');
  await check(`q('message').textContent.includes('追加 20 G') && q('amounts').textContent.includes('累计押金 40 G')`);
  await evaluate(`q('submit').elements.body.value = '找到出处'`);
  await click('#submit button');
  await check(`q('withdrawal').hidden && q('terms').textContent.includes('执行已停表')`);
  await open();
  await click('#returning summary');
  await upload('key', `${root}/C/member.key`);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await check(`q('extension').hidden && q('amounts').textContent.includes('累计押金 40 G')`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return true; }`);
  await click('#failures');
  await check(`q('failureNotes').childElementCount === 2 && q('failureNotes').textContent.includes('${privateLesson}')`);
  await check(`q('failureNotes').textContent.includes('疑似加密') && !q('failureNotes').textContent.includes('yonder:hpke:')`);
  await click('#accept');
  await check(`promptText.includes('退还押金 40 G')`);
  await check(`q('state').innerText === '已结算' && !q('failureNotes').textContent`);
  assert.equal(balance('B'), initialB - penalty + cli(['show', failedId]).reward_g);

  // A stale work list must not drop the same member into a new attempt.
  const retryable = ['--duration-seconds', '600'];
  const jobToRetake = cli(['post', '换轮', '--criteria', '检查', '--reward', '10', '--deposit', '5', ...retryable, '--key', 'retake']);
  const original = cli(['take', jobToRetake.task_id, '--version', '1', ...retryable, '--key', 'old'], '', 'C');
  await click('#work');
  cli(['abandon', original.attempt_id, '--key', 'stop-old'], '退出', 'C');
  const replacement = cli(['take', jobToRetake.task_id, '--version', '2', ...retryable, '--key', 'new'], '', 'C');
  await click(`[data-work="${jobToRetake.task_id}"] button`);
  await check(`q('message').textContent.includes('尝试已变化') && q('detail').hidden`);
  await click('#refresh');
  await click(`[data-work="${jobToRetake.task_id}"] button`);
  await check(`q('taskId').textContent.includes('${replacement.attempt_id}') && !q('submit').hidden`);
});

test('Blue clock: two newcomers exchange article and answer IDs and recheck a withdrawn source', {timeout: 30000}, async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  function join(who) {
    const invite = `${root}/${who}.invite`;
    cli(['invite', invite], '', 'A');
    cli(['join', who, invite], '', who);
  }
  join('B');
  const share = ['--share-with-guild', '--key'];
  const rule = '每天 03:30 UTC 换班，此前归前一天，从换班起归当天。';
  const source = cli(['publish-article', '蓝钟分班', ...share, 'rule'], '仅用于合成练习。'.repeat(20) + rule);
  const guide = cli(['publish-article', '交班手册', '--cite', source.article_id, ...share, 'guide'], '按 UTC 记时。');
  const question = cli(['ask', '归档', ...share, 'ask'], '周一凌晨怎么归档？', 'A');
  cli(['answer', question.question_id, '--cite', guide.article_id, ...share, 'answer'], '参照蓝钟手册。');
  join('C');
  join('D');

  // C starts with the library. Only the full article contains the boundary.
  const [hit] = cli(['search', '蓝钟'], '', 'C').items;
  assert.ok(!hit.excerpt.includes('换班'));
  const article = cli(['article', hit.article_id], '', 'C');
  assert.ok(article.body.endsWith(rule));

  // D starts with Q&A, without C's ID or the publication receipts.
  await open();
  await click('#returning summary');
  await upload('key', `${root}/D/member.key`);
  await click('#enter');
  await click('#questions');
  await evaluate(`q('questionKeyword').value = '蓝钟'`);
  await click('#findQuestions button');
  await click('#questionItems button.quiet');
  const answerId = (await evaluate(`q('answers').textContent.match(/回答 ([a-f0-9]{32})/)[1]`)).value;
  await click('#answers button.quiet');
  await check(`q('answers').textContent.includes('按 UTC 记时') && !q('answers').textContent.includes('换班')`);
  await click('#answers article div button.quiet');
  await check(`q('answers').querySelectorAll('pre').length === 3 && q('answers').textContent.includes('${rule}')`);

  // Compare the IDs from the two reads, then exchange them across clients.
  await check(`q('answers').textContent.includes('文献 ${article.article_id}')`);
  const answer = cli(['read-answer', answerId], '', 'C').answer;
  const manual = cli(['article', answer.cite_id], '', 'C');
  assert.equal(manual.cite_id, article.article_id);
  await click('#library');
  await evaluate(`q('articleKeyword').value = '手册'; q('myArticles').checked = true`);
  await click('#findArticles button');
  await check(`!q('articles').querySelector('article')`);
  await evaluate(`q('articleId').value = '${article.article_id}'`);
  await click('#findArticle button');
  await check(`!q('reader').hidden && q('reader').querySelector('pre').textContent.endsWith('${rule}')`);
  await check(`q('articleKeyword').value === '手册' && q('myArticles').checked && !q('articles').querySelector('article')`);
  await evaluate(`q('articleId').value = '${article.article_id}0'; q('articleId').dispatchEvent(new Event('input'))`);
  await check(`!q('articleId').validity.valid && q('reader').hidden`);
  await evaluate(`q('articleId').value = '${answerId}'`);
  await click('#findArticle button');
  await check(`q('reader').hidden && !q('reader').textContent && q('message').textContent.includes('文献不存在')`);

  // The same lookup must not serve the old body. Only the second citation broke.
  await evaluate(`q('articleId').value = '${article.article_id}'`);
  await click('#findArticle button');
  await check(`q('reader').textContent.includes('${rule}')`);
  cli(['withdraw-article', source.article_id, '--key', 'remove']);
  await click('#findArticle button');
  await check(`q('reader').hidden && !q('reader').textContent && q('message').textContent.includes('已撤下')`);
  await evaluate(`q('articleId').value = '${manual.article_id}'`);
  await click('#findArticle button');
  await check(`q('reader').textContent.includes('来源已撤下') && q('reader').textContent.includes('${article.article_id}')`);
  assert.equal(cli(['read-answer', answerId], '', 'C').answer.cite_status, 'published');
  assert.equal(cli(['article', manual.article_id], '', 'C').cite_status, 'withdrawn');
});

test('Answer draft: search and read without publishing, handle withdrawal and concurrent choice', {timeout: 30000}, async t => {
  const {open, upload, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const ask = key => cli(['ask', key, ...share, key], '周二凌晨怎么归档？', 'A').question_id;
  const other = ask('other');
  const question = ask('current');
  const rule = cli(['publish-article', '归档规则', ...share, 'rule'], '换班之前归前一天。', 'A');
  const guide = cli(['publish-article', '蓝钟手册', '--cite', rule.article_id, ...share, 'guide'],
    '练习说明。'.repeat(30) + '03:30 UTC 换班。', 'A');
  for (let i = 0; i < 20; i++) {
    cli(['publish-article', '蓝钟手册', ...share, `copy-${i}`], `待核对 <img src=x> ${i}`, 'A');
  }
  const temp = cli(['publish-article', '临时说明', ...share, 'temp'], '修订中。', 'A');
  await open();
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#questions');
  await click('#questionItems button');
  const draft = '周二 03:29 归周一。';
  await evaluate(`q('answerBody').value = '${draft}'; q('answerCite').value = '${rule.article_id}';
    window.lookups = []; window.originalFetch = window.fetch;
    window.fetch = (url, init) => { if (url !== '/v1/challenge') lookups.push([url, JSON.parse(init.body)]); return originalFetch(url, init); }`);
  const search = async keyword => {
    await evaluate(`q('citationKeyword').value = '${keyword}'`);
    await click('#findCitations button');
  };
  await click('#shareAnswer');
  await click('#pickCitation');
  await check(`!q('citationKeyword').value && !q('shareAnswer').checked && !q('citationPicker').hidden`);
  await search('无此文献');
  await check(`q('citationHits').textContent.includes('没有符合')`);
  await search('临时');
  await click('#citationHits button');
  await check(`q('citationReader').textContent.includes('修订中')`);
  cli(['withdraw-article', temp.article_id, '--key', 'withdraw'], '', 'A');
  await click('#citationReader button');
  await check(`q('message').textContent.includes('已撤下') && q('citationReader').hidden && !q('citationReader').textContent`);
  await click('#cancelCitation');
  await check(`!q('answerForm').hidden && q('answerBody').value === '${draft}' && q('answerCite').value === '${rule.article_id}'`);
  await click('#pickCitation');
  await check(`!q('citationKeyword').value && !q('citationHits').textContent`);
  await search('蓝钟');
  await check(`q('citationHits').children.length === 20 && !q('citationHits').querySelector('img') && !q('moreCitations').hidden`);
  await evaluate(`q('citationKeyword').value = '别的词'`);
  await click('#moreCitations');
  await check(`q('citationHits').children.length === 21 && q('moreCitations').hidden && !q('citationHits').textContent.includes('03:30')`);
  await click('#citationHits article:last-child button');
  await check(`q('citationReader').textContent.includes('03:30 UTC')`);
  await click('#citationReader button.quiet');
  await check(`q('citationReader').textContent.includes('归前一天')`);
  await evaluate(`window.confirm = () => false`);
  await click('#citationReader button');
  await check(`!q('citationPicker').hidden && q('answerCite').value === '${rule.article_id}'`);
  await evaluate(`window.confirm = () => true`);
  await click('#citationReader button');
  await check(`q('citationPicker').hidden && !q('answerForm').hidden && !q('shareAnswer').checked`);
  await check(`q('answerBody').value === '${draft}' && q('answerCite').value === '${guide.article_id}' && q('answerForm').textContent.includes('03:30 UTC')`);
  await check(`lookups.every(([url, data]) => url === '/v1/search' ? Object.keys(data).sort().join() === 'before,keyword' :
    url === '/v1/article' && Object.keys(data).join() === 'article_id') && !JSON.stringify(lookups).includes('${draft}')`);
  await evaluate(`window.fetch = originalFetch`);
  await click('#shareAnswer');
  await click('#answerForm button[type=submit]');
  const [reply] = cli(['question', question]).items;
  assert.equal(reply.body, draft);
  assert.equal(reply.cite_id, guide.article_id);

  // Another client chooses an answer while the writer is still comparing sources.
  await evaluate(`q('answerBody').value = '未发布 <img src=x>'`);
  await click('#pickCitation');
  await search('归档规则');
  await click('#citationHits button');
  cli(['choose-answer', question, reply.answer_id, '--key', 'choose'], '', 'A');
  await click('#citationReader button');
  await click('#shareAnswer');
  await click('#answerForm button[type=submit]');
  await check(`q('message').textContent.includes('已采纳') && q('answerForm').hidden && !q('closedDraft').hidden`);
  await click('#refreshQuestion');
  await check(`q('answers').querySelector('.chosen') && q('closedBody').textContent === '未发布 <img src=x>' && !q('closedDraft').querySelector('img')`);
  await check(`q('closedCite').textContent.includes('${rule.article_id}') && !q('closedDraft').hidden`);
  assert.equal(cli(['question', question]).items.length, 0);
  await click('#backQuestions');
  await click('#questionItems article:last-child button');
  await check(`q('answerForm').dataset.question === '${other}' && !q('answerBody').value && !q('answerCite').value`);
  await check(`q('closedDraft').hidden && !q('closedBody').textContent && q('citationPicker').hidden && !q('citationHits').textContent`);
});
