import assert from 'node:assert/strict';
import {appendFileSync, mkdirSync, readFileSync} from 'node:fs';
import {test} from 'node:test';
import {trial, until} from './trial.mjs';

// The simulated pi-web reads the offer once, never accepts it.
function subscribe(root, owner, room, host) {
  const workspace = `${root}/work`;
  mkdirSync(workspace);
  const home = `${root}/house`;
  mkdirSync(home, {mode: 0o700});
  host('init', '--workspace', workspace);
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
      const [prompt, id] = JSON.parse(readFileSync(`${workspace}/calls`, 'utf8'));
      assert.equal(id, attempt);
      // The initial timer is also due. Both reasons must share a single launch.
      assert.match(prompt, /定时唤醒，订阅也有变化/);
      assert.doesNotMatch(prompt, /private-/);
      assert.equal(this.status().used, 1);
    },
    stop: () => host('stop'),
  };
}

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

test('Web, CLI, Skill and simulated host: collaborate, deliver and resume offline', async t => {
  const {root, guild, cli, skillClient, resident, login, click, evaluate, check, stop, start} = await trial(t);
  const {member_id} = cli(['join', 'Publisher', `${guild}/root.invite`]);
  cli(['invite', `${root}/worker.invite`]);
  cli(['join', 'Worker', `${root}/worker.invite`], '', 'C');
  const skill = skillClient('C');
  const worker = (args, input) => JSON.parse(skill(['--full', ...args], input));
  cli(['post-issue', '联调'], '留言后提交' + '波'.repeat(12000) + '约定末尾');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const [original] = skill(['list', 'issues', hall]).match(/⟬I\d+⟭/);
  const preview = skill([original]);
  assert.match(preview, /留言后提交/);
  assert.match(preview, /约定末尾/);
  const peer = JSON.parse(skillClient('B')(['me', hall, '--format', 'json'])).member_id;
  const {room_id} = worker(['send', peer, '--retry', 'hello'], 'private-hello');
  const [room] = skill(['list', 'chats', hall]).match(/⟬R\d+⟭/);
  const [issue] = preview.match(/⟬I\d+⟭/);
  const host = subscribe(root, `${cli(['me']).guild_id}:${member_id}`, room_id, resident);
  let attempt;
  const report = 'private-pong\n## Sources\n| rank | value |\n| --- | --- |\n| 1 | data |';
  try {
    await login('B');
    await click('#talk');
    await click('#inbox button');
    await until(() => worker(['say', room], 'private-checking').outcome === 'view');
    await until(async () => (await evaluate(`q('peerNote').textContent.includes('private-checking')`)).value);
    await click('#dmSay summary');
    await evaluate(`q('myNote').value = 'private-waiting'`);
    await click('#shareNote');
    await until(async () => (await evaluate(`q('myNote').value === ''`)).value);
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
    attempt = worker(['sign', '研究索引', issue]).promise_id;
    assert.match(skill(['wait', '--events-only', room, '--timeout', '0']), /没有等到新动静/);
    await evaluate(`q('chatBody').value = 'private-ping'`);
    await click('#sendMessage');
    const notice = skill(['wait', '--events-only', room, '--timeout', '1']);
    assert.match(notice, /read ⟬M\d+⟭/);
    assert.doesNotMatch(notice, /private-/);
    assert.equal(worker([room, '--unread', '--ack']).items[0].body, 'private-ping');
    worker(['send', room, '--retry', 'reply'], report);
    await until(async () => (await evaluate(`q('messages').textContent.includes('private-pong')`)).value);
    await evaluate(`Array.from(q('messages').querySelectorAll('button')).find(b => b.textContent === '排版阅读').click()`);
    assert.equal((await evaluate(`q('messages').querySelector('td').textContent`)).value, '1');
    await evaluate(`const section = q('messages').querySelector('select'); section.selectedIndex = 1; section.onchange();
      Array.from(q('messages').querySelectorAll('button')).find(b => b.textContent === '回复这些行').click()`);
    assert.match((await evaluate(`q('replyLabel').textContent`)).value, /\[L2-5\]/);
    host.ready();
    assert.equal(host.status().used, 0);
    await evaluate(`q('logout').click()`);
    await until(async () => (await evaluate(`document.readyState === 'complete' && document.getElementById('gate')?.checkVisibility()`)).value);

    const wait = ['wait', '--events-only', '--room', room_id, '--timeout', '0'];
    assert.equal(cli(wait).status, 'timeout');
    const sent = worker(['send', room, '--retry', 'offline'], 'private-offline');
    const work = JSON.parse(skill(['--brief', 'list', 'promises', issue])).items[0].promise_id;
    worker(['fulfil', work], 'public-delivery');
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
  await click('#items button');
  await check(`q('detail').textContent.includes('${attempt}')`);
  assert.equal(cli(['promise', attempt]).delivery, 'public-delivery');
  assert.equal(cli(['wallet'], '', 'C').available_g, 1000);
  assert.equal(cli(['wallet']).available_g, 1000);
});
