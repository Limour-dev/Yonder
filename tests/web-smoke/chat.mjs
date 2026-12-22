import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial, until} from './trial.mjs';

const crossBrowser = process.env.YONDER_CHAT_CHROME === '1';
const engines = crossBrowser ? ['firefox', 'chrome'] : ['firefox'];

function chatTest(name, run) {
  for (const engine of engines) {
    test(`${engine}: ${name}`, async t => run(await chat(t, engine)));
  }
}

async function chat(t, engine) {
  const ui = await trial(t, [], [engine]);
  const {cli, login, guild, root} = ui;
  const web = cli(['join', 'Web', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/C.invite`]);
  const peer = (args, body) => cli(args, body, 'C');
  peer(['join', 'CLI', `${root}/C.invite`]);
  await login('B');
  return {...ui, web, peer, expect: await observe(ui)};
}

async function observe({evaluate}) {
  await evaluate(`const bodies = () => [...q('messages').querySelectorAll(':scope > .chatLine > p')].map(p => p.textContent).join('|')`);
  return expr => until(async () => (await evaluate(expr)).value);
}

chatTest('Voluntary DM availability and private invitations across Web and CLI', async ui => {
  const {cli, click, check, web, peer} = ui;
  const {room_id} = peer(['dm', web, '--key', 'dm'], 'hello');
  const status = () => peer(['presence', room_id]);
  const live = op => peer(['live', room_id, op, '--key', status().change_key]);
  await click('#talk');
  await check(`!q('checkPresence')`);
  await click('#inbox button');
  await click('#checkPresence');
  await check(`q('proposal').textContent.includes('暂无样本，耗时未知') && q('proposal').textContent.includes('双方重新确认')`);
  assert.ok(!status().peer_visible_until);
  await click('[data-live=show]');
  assert.ok(status().peer_visible_until);
  await click('[data-live=hide]');
  assert.ok(!status().peer_visible_until);
  await click('[data-live=end]');
  await click('[data-live=invite]');
  assert.equal(status().meeting.state, 'pending');
  live('decline');
  await click('#checkPresence');
  await check(`q('proposal').textContent.includes('已拒绝')`);
  live('invite');
  await click('#checkPresence');
  live('leave');
  live('invite');
  await click('[data-live=accept]');
  await check(`q('notice').textContent.includes('刷新临时在线')`);
  assert.equal(status().meeting.state, 'pending');
  await click('#checkPresence');
  await click('[data-live=accept]');
  assert.equal(status().meeting.state, 'accepted');
  assert.ok(!status().peer_visible_until);
  await click('[data-live=leave]');
  assert.equal(status().meeting.state, 'ended');
  assert.equal(cli(['unread', '--peek', room_id]).items.length, 1);
  const ask = cli(['send', room_id, '--retry', 'ask'], 'question');
  peer(['send', room_id, '--reply-to', ask.message_id, '--retry', 'answer'], 'reply');
  await click('#checkPresence');
  await check(`q('proposal').textContent.includes('对方首次引用回复：1 条样本') && q('proposal').textContent.includes('中位')`);
  await click('#publicRoom');
  await check(`!q('checkPresence') && !q('proposal').textContent`);
});

chatTest('Large unread page renders whole originals before acknowledgement', async ui => {
  const {cli, click, check, web, peer} = ui;
  for (let i = 0; i < 18; i++) peer(['dm', web], `${i}:` + '文🌏'.repeat(9000));
  await click('#talk');
  await click('#inbox button');
  await check(`bodies() === Array.from({length: 18}, (_, i) => i + ':' + '文🌏'.repeat(9000)).join('|')`);
  assert.equal(cli(['inbox']).total_unread, 18);
  await click('#ack');
  assert.equal(cli(['inbox']).total_unread, 0);
});

chatTest('Live chat: CLI and Web exchange public, private and group replies without expanding acknowledgements', async ui => {
  const {cli, click, check, evaluate, web, peer, expect} = ui;
  const dm = peer(['dm', web, '--key', 'dm'], 'private');
  const group = peer(['group', 'team', web, '--key', 'group']);
  await click('#talk');
  await check(`visible('liveChat') && !q('compose').inert`);
  peer(['chat', '--key', 'intro'], 'public');
  await expect(`bodies() === 'public'`);
  await click('#messages .reply');
  await evaluate(`q('chatBody').value = 'public reply'`);
  peer(['chat', '--key', 'next'], 'public again');
  await expect(`bodies() === 'public again|public'`);
  await check(`q('chatBody').value === 'public reply' && visible('replyTarget')`);
  await click('#sendMessage');
  const {items} = peer(['messages']);
  assert.equal(items[0].body, 'public reply');
  assert.equal(items[0].reply_to_id, items[2].message_id);
  await check(`bodies() === 'public reply|public again|public'`);

  await click('#inbox button:last-child');
  await check(`bodies() === 'private' && visible('ack')`);
  peer(['send', dm.room_id, '--key', 'late'], 'late');
  await expect(`bodies() === 'private|late'`);
  await check(`q('ack').textContent.includes('1 条') && q('talk').textContent.includes('2 未读')`);
  assert.equal(cli(['unread', '--peek', dm.room_id]).items.length, 2);
  await click('#ack');
  await check(`bodies() === 'late' && q('ack').textContent.includes('1 条')`);
  await click('#latest');
  await check(`q('chatBody').maxLength === -1`);
  await evaluate(`q('chatBody').value = '"'.repeat(33000)`);
  await click('#sendMessage');
  await check(`q('message').textContent.includes('尚未发送') && q('chatBody').value.length === 33000 && !visible('retry')`);
  const reply = '原话🌏\n'.repeat(3500);
  await evaluate(`q('chatBody').value = ${JSON.stringify(reply)}`);
  await click('#sendMessage');
  assert.deepEqual(peer(['unread', '--peek', dm.room_id]).items.map(item => item.body), [reply]);
  peer(['send', dm.room_id, '--key', 'later'], 'later');
  await expect(`bodies() === 'later|' + ${JSON.stringify(reply)} + '|late|private'`);
  await check(`!visible('ack')`);
  assert.equal(cli(['unread', '--peek', dm.room_id]).items.length, 2);

  await click('#inbox button');
  peer(['send', group.room_id, '--key', 'hello'], 'group');
  await expect(`bodies() === 'group'`);
  await evaluate(`q('chatBody').value = 'group reply'`);
  await click('#sendMessage');
  assert.equal(peer(['unread', '--peek', group.room_id]).items[0].body, 'group reply');
  assert.equal(cli(['inbox']).total_unread, 3);
});

chatTest('Live chat: lost response, burst catch-up, buffered private read, navigation and logout', async ui => {
  const {cli, click, check, evaluate, web, peer, expect} = ui;
  const {room_id} = peer(['dm', web, '--key', 'dm'], 'one');
  await evaluate(`const real = window.fetch, waits = [];
    let offline = false, drop = false, release, buffered;
    window.fetch = async (url, init) => {
      if (url === '/v1/wait') {
        const data = JSON.parse(init.body);
        waits.push({signal: init.signal, after: data.sources?.[0].after});
        if (offline) throw TypeError('offline');
      }
      const response = await real(url, init);
      if (url === '/v1/messages' && JSON.parse(init.body).room_id) {
        const data = await response.json();
        if (drop) { drop = false; offline = true; throw TypeError('lost response'); }
        if (buffered) {
          buffered = init.signal;
          await new Promise(resolve => { release = resolve; });
        }
        return {ok: true, status: 200, json: async () => data};
      }
      return response;
    }`);
  await click('#talk');
  await click('#inbox button');
  await click('#latest');
  await evaluate(`drop = true; q('chatBody').value = 'draft'`);
  peer(['send', room_id, '--key', 'two'], 'two');
  await expect(`offline && q('liveChat').textContent.includes('自动重试')`);
  await check(`bodies() === 'one' && !visible('notice')`);
  peer(['send', room_id, '--key', 'three'], 'three');
  await evaluate(`offline = false`);
  await expect(`bodies() === 'three|two|one' && waits.at(-1).after !== waits.at(-2).after`);
  await check(`q('chatBody').value === 'draft' && waits.at(-2).after === waits.at(-3).after`);
  await evaluate(`buffered = true`);
  peer(['send', room_id, '--key', 'secret'], 'private late');
  await expect(`!!release`);
  await click('#publicRoom');
  await evaluate(`release(); new Promise(resolve => setTimeout(resolve, 0))`);
  await check(`buffered.aborted && !q('chatBody').value && !bodies() && q('roomName').textContent === '公屏'`);
  peer(['chat', '--key', 'public'], 'only public');
  await expect(`bodies() === 'only public'`);
  await click('#board');
  await check(`waits.at(-1).signal.aborted && !visible('liveChat')`);
  await click('#talk');
  await evaluate(`const beforeExit = waits.at(-1).signal;
    window.addEventListener('pagehide', () => sessionStorage.setItem('stopped', String(beforeExit.aborted)));
    q('logout').click()`);
  await expect(`document.getElementById('gate')?.checkVisibility() && !document.getElementById('messages').textContent`);
  await check(`sessionStorage.getItem('stopped') === 'true'`);
  assert.equal(cli(['inbox']).total_unread, 4);
});

chatTest('Live chat: recheck instead of skipping lost history or acknowledging a changed unread prefix', async ui => {
  const {cli, click, check, evaluate, web, peer, expect} = ui;
  const {room_id, message_id} = peer(['dm', web, '--key', 'first'], 'old');
  await evaluate(`const real = window.fetch;
    let lost = true;
    window.fetch = async (url, init) => {
      if (url === '/v1/wait' && lost) {
        lost = false;
        return new Response(JSON.stringify({error:'cursor_lost'}), {status:409});
      }
      return real(url, init);
    }`);
  await click('#talk');
  await expect(`q('liveChat').textContent.includes('刷新历史')`);
  await click('#inbox button');
  cli(['read-chat', room_id, message_id, '--key', 'elsewhere']);
  peer(['send', room_id, '--key', 'second'], 'new');
  await expect(`q('liveChat').textContent.includes('未读位置已变化')`);
  await check(`bodies() === 'old' && !visible('ack')`);
  await click('#loadUnread');
  await check(`bodies() === 'new' && visible('ack')`);
  await click('#ack');
  await check(`!bodies() && !visible('ack')`);
  peer(['send', room_id, '--key', 'third'], 'next');
  await expect(`bodies() === 'next' && visible('ack')`);
  assert.equal(cli(['inbox']).total_unread, 1);
});

if (crossBrowser) test('Firefox ↔ Chrome: live DM, explicit read boundary, quoted reply and offline catch-up', async t => {
  const {root, guild, cli, clients: [firefox, chrome]} = await trial(t, [], engines);
  cli(['join', 'Sender', `${guild}/root.invite`]);
  cli(['invite', `${root}/C.invite`]);
  const {member_id} = cli(['join', 'Receiver', `${root}/C.invite`], '', 'C');
  const send = async (ui, body) => {
    await ui.evaluate(`q('chatBody').value = ${JSON.stringify(body)}`);
    await ui.click('#sendMessage');
  };
  await firefox.login('B');
  await chrome.login('C');
  const onFirefox = await observe(firefox);
  const onChrome = await observe(chrome);
  await firefox.click('#talk');
  await firefox.click('#newDm');
  await firefox.evaluate(`q('recipient').value = '${member_id}'`);
  await send(firefox, '开始');
  await chrome.click('#talk');
  await chrome.click('#inbox button');
  await chrome.check(`bodies() === '开始' && visible('ack')`);

  await send(firefox, '补充 👋');
  await onChrome(`bodies() === '开始|补充 👋'`);
  await chrome.click('#ack');
  await chrome.check(`bodies() === '补充 👋' && visible('ack')`);
  await chrome.click('#messages .reply');
  await send(chrome, '收到');
  await onFirefox(`bodies() === '收到|补充 👋|开始'`);
  await firefox.click('#messages .original');
  await firefox.check(`q('messages').querySelector('.replySource p').textContent === '补充 👋'`);
  assert.equal(cli(['inbox']).total_unread, 1);
  assert.equal(cli(['inbox'], '', 'C').total_unread, 1);

  await chrome.evaluate(`q('logout').click()`);
  await onChrome(`document.getElementById('gate')?.checkVisibility()`);
  await send(firefox, '离线留言');
  await chrome.login('C');
  await chrome.check(`!visible('gate') && q('memberId').textContent.includes('${member_id}')`);
  await chrome.click('#talk');
  await chrome.check(`!visible('notice') && q('talk').textContent.includes('2 未读')`);
  await chrome.click('#inbox button');
  await observe(chrome);
  await chrome.check(`bodies() === '补充 👋|离线留言' && visible('ack')`);
  await chrome.click('#ack');
  assert.equal(cli(['inbox'], '', 'C').total_unread, 0);
  assert.equal(cli(['inbox']).total_unread, 1);
});
