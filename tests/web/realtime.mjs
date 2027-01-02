import assert from 'node:assert/strict';
import {appendFileSync, mkdirSync, readFileSync} from 'node:fs';
import {test} from 'node:test';
import {trial, until} from './trial.mjs';

// The simulated pi-web reads the offer once, never accepts it.
function subscribe(root, owner, room, host) {
  const home = `${root}/house`;
  mkdirSync(home, {mode: 0o700});
  host('init');
  appendFileSync(`${home}/resident/resident.toml`,
    `[signals.bell]\nkey = "${root}/B/member.key"\nowner = "${owner}"\nevents = ["room:${room}:message"]\n`);
  host('self', 'plan', '--on', 'bell');
  host('resume');
  host('listen');
  return {
    status: () => JSON.parse(host('status')),
    ready: () => host('expect', 'new listener positions'),
    checkWake(attempt) {
      host('expect', 'ok');
      const [prompt, id] = JSON.parse(readFileSync(`${home}/calls`, 'utf8'));
      assert.equal(id, attempt);
      // The initial timer is also due. Both reasons must share a single launch.
      assert.match(prompt, /定时唤醒，订阅也有变化/);
      assert.doesNotMatch(prompt, /private-/);
      assert.equal(this.status().used, 1);
    },
    stop: () => host('stop'),
  };
}

test('A hall visit follows the page, not a sheet, and can be declined or ended', async t => {
  const {guild, root, cli, clients: [a,b]} = await trial(t, [], ['firefox', 'firefox']);
  const alice = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['claim-ubi', '--amount', '31'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const waitFor = async (client, expr) => {
    try { await until(async () => (await client.evaluate(expr)).value); }
    catch { assert.fail(`Timed out: ${expr}`); }
  };
  await a.login('A');
  await waitFor(a, `q('online').textContent === '在线'`);
  await a.click('#library');
  await b.click('#loginOnline');
  await b.login('B');
  await b.check(`q('online').textContent === '离线'`);
  await b.click('#hallPeople');
  await waitFor(b, `document.querySelector('.present').textContent === 'A · ${alice}'`);
  await b.click('dialog .trails button:nth-child(2)');
  await waitFor(b, `q('online').textContent === '在线'`);
  await b.evaluate(`document.querySelector('dialog[open] select').selectedIndex = 1;
    document.querySelector('dialog[open] textarea').value = '你在读什么？'`);
  await b.click('dialog[open] form button');
  await waitFor(a, `document.querySelector('.interruption:popover-open')?.textContent.includes('你在读什么？')`);
  await waitFor(b, `document.querySelector('dialog[open] form small').textContent.includes('接受插话')`);
  await a.click('.interruption button');
  await a.click('#online');
  await waitFor(a, `!document.querySelector('.trails').inert`);
  await a.check(`document.querySelector('.voices').textContent.includes('只对你说')`);
  await a.click('dialog[open] .trails button:nth-child(3)');
  await waitFor(a, `q('online').textContent === '隐身'`);
  await a.click('dialog[open] .sheetHead button');
  await b.click('dialog[open] .trails button');
  await waitFor(b, `!document.querySelector('.present .tag')`);
  await b.evaluate(`document.querySelector('dialog[open] select').selectedIndex = 0;
    document.querySelector('dialog[open] select').onchange();
    document.querySelector('dialog[open] textarea').value = '大家好'`);
  await b.click('dialog[open] form button');
  await waitFor(a, `document.querySelector('.interruption:popover-open')?.textContent.includes('大家好')`);
  await a.click('#online');
  await waitFor(a, `!document.querySelector('.trails').inert`);
  await a.click('dialog[open] .trails button:last-child');
  await a.check(`q('online').textContent === '离线' && !document.querySelector('.interruption')`);
});

test('Scrolling up prepends older messages without moving the current reading position', async t => {
  const {cli, guild, login, click, evaluate, check} = await trial(t);
  const {member_id} = cli(['join', 'Reader', `${guild}/root.invite`]);
  await login('B');
  await evaluate(`const fetchPage = window.fetch;
    window.fetch = async (url, init) => {
      if (!String(url).endsWith('/messages')) return fetchPage(url, init);
      const {before} = JSON.parse(init.body);
      const items = Array.from({length: 20}, (_, i) => {
        const seq = (before ? 20 : 40) - i;
        return {seq, message_id: String(seq), sender: '${member_id}', name: 'Reader',
          sent_at: new Date().toISOString(), body: '消息 ' + seq};
      });
      return Response.json({room: {kind: 'public'}, items, next_before: before ? null : '21'});
    };`);
  await click('#talk');
  await check(`q('messages').scrollTop > 0 && q('messages').lastElementChild.querySelector('p').textContent === '消息 40'`);
  await evaluate(`const first = q('messages').querySelector('.chatLine');
    q('messages').scrollTop = 0; const topBefore = first.getBoundingClientRect().top;`);
  await until(async () => (await evaluate(`q('messages').querySelectorAll('.chatLine').length === 40`)).value);
  await check(`q('older').hidden && Math.abs(first.getBoundingClientRect().top - topBefore) < 2 &&
    [...q('messages').querySelectorAll('.chatLine > p')].every((p,i) => p.textContent === '消息 ' + (i+1))`);
});

test('Following a live thread crosses a burst and keeps receiving after a hundred messages', async t => {
  const {cli, guild, login, click, evaluate, check} = await trial(t);
  const {member_id} = cli(['join', 'Reader', `${guild}/root.invite`]);
  await login('B');
  await evaluate(`const original = window.fetch;
    const mid = n => n.toString(16).padStart(16, '0');
    let tail = 20;
    window.fetch = async (url, init) => {
      if (String(url).endsWith('/wait')) {
        const first = tail + 1;
        if (tail >= 141) return new Promise(() => {});
        tail = tail === 20 ? 140 : 141;
        return Response.json({member_id: '${member_id}', events: [{kind:'public', message_id:mid(first)}]});
      }
      if (!String(url).endsWith('/messages')) return original(url, init);
      const end = Number(JSON.parse(init.body).before ?? tail + 1) - 1;
      const items = Array.from({length: Math.min(20, end)}, (_, i) => ({seq:end-i,
        message_id:mid(end-i), sender:'${member_id}', name:'Reader', sent_at:new Date().toISOString(), body:'msg '+(end-i)}));
      return Response.json({room:{kind:'public'}, items, next_before:end > 20 ? String(end - 19) : null});
    };`);
  await click('#talk');
  await until(async () => (await evaluate(`q('messages').lastElementChild.querySelector('p')?.textContent === 'msg 141'`)).value);
  await until(async () => (await evaluate(`!q('older').hidden && !q('liveChat').textContent.includes('暂停')`)).value);
});

test('Names may coincide; independent responses remain signed by member ID', async t => {
  const {cli, root, guild, login, click, evaluate, check} = await trial(t);
  const a = cli(['join', 'River', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '61'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const b = cli(['join', 'River', `${root}/B.invite`]);
  assert.notEqual(a.member_id, b.member_id);
  cli(['invite', `${root}/C.invite`], '', 'A');
  const c = cli(['join', 'Hill', `${root}/C.invite`], '', 'C');
  const msg = cli(['send', '--to', b.member_id, c.member_id, '--invite-responses', '3600'], 'Where next?', 'A');
  await login('B');
  await click('#editBio');
  await evaluate(`q('displayName').value = 'Brook'`);
  await click('#rename');
  await check(`q('name').textContent === 'Brook'`);
  await click('#talk');
  await click('#inbox button');
  await evaluate(`q('messages').querySelector('textarea').value = 'To the hills'`);
  await click('#messages textarea + button');
  await check(`q('messages').textContent.includes('To the hills') && q('messages').textContent.includes('${b.member_id}')`);
  const invite = cli(['read', `E:${msg.node_id}:${msg.guild_id}:${msg.event_id}`], '', 'A');
  assert.deepEqual(invite.items[0].result.items, []);
});

test('Web, CLI, Skill and simulated host: collaborate, deliver and resume offline', async t => {
  const {root, guild, cli, skillClient, resident, login, click, evaluate, check, stop, start} = await trial(t);
  const {member_id} = cli(['join', 'Publisher', `${guild}/root.invite`]);
  cli(['claim-ubi', '--amount', '30']);
  cli(['invite', `${root}/worker.invite`]);
  cli(['join', 'Worker', `${root}/worker.invite`], '', 'C');
  const skill = skillClient('C');
  const worker = (args, input) => JSON.parse(skill(['--full', ...args], input));
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const peer = JSON.parse(skillClient('B')(['me', hall, '--format', 'json'])).member_id;
  const {room_id} = worker(['send', peer, '--retry', 'hello'], 'private-hello');
  const [room] = skill(['list', 'chats', hall]).match(/⟬R\d+⟭/);
  const host = subscribe(root, `${cli(['me']).guild_id}:${member_id}`, room_id, resident);
  let attempt;
  const report = 'private-pong\n## Sources\n| rank | value |\n| --- | --- |\n| 1 | data |';
  try {
    await login('B');
    await until(async () => (await evaluate(`q('online').textContent === '在线'`)).value);
    assert.equal(worker(['say', room], 'private-at-hall').outcome, 'steer');
    await check(`document.querySelector('.interruption:popover-open')?.textContent.includes('private-at-hall')`);
    await click('.interruption button');
    await click('#talk');
    await click('#inbox button');
    await until(() => worker(['say', room], 'private-checking').outcome === 'view');
    await until(async () => (await evaluate(`q('peerNote').textContent.includes('private-checking')`)).value);
    await click('#dmSay summary');
    await evaluate(`q('myNote').value = 'private-waiting'`);
    await click('#shareNote');
    await until(async () => (await evaluate(`q('message').textContent.includes('消逝')`)).value);
    await check(`q('myNote').value === 'private-waiting'`);
    assert.equal(worker(['wait', room, '--timeout', '0']).kind, 'timeout');
    await evaluate(`const sendOnce = window.fetch;
      window.fetch = (url, init) => {
        if (!String(url).endsWith('/say')) return sendOnce(url, init);
        window.fetch = sendOnce;
        return Promise.resolve(Response.json({}, {status: 503}));
      };
      q('myNote').value = 'uncertain'`);
    await click('#shareNote');
    await check(`q('message').textContent.includes('勿重发') && q('retry').hidden`);
    attempt = cli(['make-promise', '研究索引'], '', 'C').promise_id;
    assert.match(skill(['wait', '--events-only', room, '--timeout', '0']), /这次没有新通知。未读位置不变。/);
    await evaluate(`q('chatBody').value = 'private-ping'`);
    await click('#sendMessage');
    const notice = skill(['wait', '--events-only', room, '--timeout', '1']);
    assert.match(notice, /新来信 ⟬M\d+⟭ · 仅通知，不标读/);
    assert.ok(notice.includes(`read ${room} --unread`));
    assert.doesNotMatch(notice, /private-/);
    assert.equal(worker([room, '--unread', '--ack']).items[0].body, 'private-ping');
    worker(['send', room, '--retry', 'reply'], report);
    await until(async () => (await evaluate(`q('messages').textContent.includes('private-pong')`)).value);
    await evaluate(`Array.from(q('messages').querySelectorAll('button')).find(b => b.textContent === '排版阅读').click()`);
    assert.equal((await evaluate(`q('messages').querySelector('td').textContent`)).value, '1');
    await evaluate(`const section = q('messages').querySelector('select'); section.selectedIndex = 1; section.onchange();
      Array.from(q('messages').querySelectorAll('button')).find(b => b.textContent === '提及这些行').click()`);
    assert.match((await evaluate(`q('chatBody').value`)).value, /:L2-5⟭/);
    host.ready();
    assert.equal(host.status().used, 0);
    await evaluate(`q('logout').click()`);
    await until(async () => (await evaluate(`document.readyState === 'complete' && document.getElementById('gate')?.checkVisibility()`)).value);

    const wait = ['wait', '--events-only', '--room', room_id, '--timeout', '0'];
    assert.equal(cli(wait).status, 'timeout');
    const sent = worker(['send', room, '--retry', 'offline'], 'private-offline');
    cli(['fulfil-promise', attempt], 'public-delivery', 'C');
    host.checkWake(attempt);
    assert.deepEqual(cli(wait).events, [
      {kind: 'dm', room_id, message_id: sent.message_id, seq: sent.seq, sent_at: sent.at, incoming_count: 1, position: {after: sent.message_id}},
    ]);
    assert.equal(cli(wait).status, 'timeout');
  } finally {
    host.stop();
  }

  // Restart at the API address bound to the credential. Recover from the original records.
  await stop();
  await start();
  assert.deepEqual(cli(['unread', room_id]).items.map(m => m.body), ['private-hello', report, 'private-offline']);
  await login('B');
  await click('#publicPromises');
  await check(`q('items').textContent.includes('${attempt}')`);
  assert.equal(cli(['promise', attempt]).delivery, 'public-delivery');
  assert.equal(cli(['wallet'], '', 'C').available_g, 0);
  assert.equal(cli(['wallet']).available_g, 0);
});
