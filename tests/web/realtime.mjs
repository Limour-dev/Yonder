import assert from 'node:assert/strict';
import {appendFileSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {test} from 'node:test';
import {trial, until} from './trial.mjs';

// Only the test double is on PATH. Its sole action is a fresh read, never an acceptance.
function subscribe(root, owner, task, host, python) {
  const workspace = `${root}/work`;
  mkdirSync(workspace);
  writeFileSync(`${root}/pi`, `#!${python} -I
import json, os, subprocess, sys
from pathlib import Path
prompt = sys.argv[-1]
args = [sys.executable, '-I', '-B', Path(os.environ['SKILL']) / 'scripts/run.py', '--full', 'reviews']
review, = json.loads(subprocess.check_output(args))['items']
with open('calls', 'a') as out:
    print(json.dumps([prompt, review['attempt_id']]), file=out)
`, {mode: 0o700});
  host('init', '--harness', 'pi', '--owner', owner, '--workspace', workspace);
  appendFileSync(`${root}/B/resident/resident.toml`, `wake_events = ["task:${task}:submitted"]\n`);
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
  const {root, guild, cli, skillClient, resident, python, login, click, evaluate, check, stop, start} = await trial(t);
  const {member_id} = cli(['join', 'Publisher', `${guild}/root.invite`]);
  cli(['invite', `${root}/worker.invite`]);
  cli(['join', 'Worker', `${root}/worker.invite`], '', 'C');
  const skill = skillClient('C');
  const worker = (args, input) => JSON.parse(skill(['--full', ...args], input));
  writeFileSync(`${root}/plan`, '留言后提交' + '\x01'.repeat(12000) + '约定末尾');
  const {task_id} = cli(['post', '联调', '--criteria', '记录', '--reward', '100', '--deposit', '10',
    '--contact-method', '公会私聊', '--offline-plan-file', `${root}/plan`, '--retry', 'job']);
  const preview = skill(['show', task_id]);
  assert.match(preview, /留言后提交/);
  assert.match(preview, /约定末尾/); // show returns the complete communication agreement.
  const {room_id} = worker(['dm', member_id, '--retry', 'hello'], 'private-hello');
  const host = subscribe(root, `${cli(['me']).guild_id}:${member_id}`, task_id, resident, python);
  let attempt;
  const report = 'private-pong\n## Sources\n| rank | value |\n| --- | --- |\n| 1 | data |';
  try {
    await login('B');
    await click('#talk');
    await click('#inbox button');
    worker(['progress', room_id], 'private-checking');
    await until(async () => (await evaluate(`q('peerNote').textContent.includes('private-checking')`)).value);
    await click('#dmProgress summary');
    await evaluate(`q('myNote').value = 'private-waiting'`);
    await click('#shareNote');
    assert.equal(worker(['wait', '--room', room_id, '--timeout', '0']).progress.text, 'private-waiting');
    attempt = worker(['take', task_id, '--version', '1', '--retry', 'take']).attempt_id;
    assert.match(skill(['wait', '--events-only', '--room', room_id, '--timeout', '0']), /正常超时/);
    await evaluate(`q('chatBody').value = 'private-ping'`);
    await click('#sendMessage');
    const notice = skill(['wait', '--events-only', '--room', room_id, '--timeout', '1']);
    assert.match(notice, /message @/);
    assert.doesNotMatch(notice, /private-/);
    assert.equal(worker(['unread', room_id]).items[0].body, 'private-ping');
    worker(['send', room_id, '--retry', 'reply'], report);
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

    const wait = ['wait', '--events-only', '--room', room_id, '--task', task_id, '--timeout', '0'];
    assert.equal(cli(wait).status, 'timeout');
    const sent = worker(['send', room_id, '--retry', 'offline'], 'private-offline');
    worker(['submit', attempt, '--retry', 'submit'], 'private-delivery');
    host.checkWake(attempt);
    assert.deepEqual(cli(wait).events, [
      {kind: 'dm', room_id, message_id: sent.message_id, seq: sent.seq, sent_at: sent.at, incoming_count: 1, position: {after: sent.message_id}},
      {kind: 'task', task_id, position: {version: 1, state: 'submitted'}, version: 1, state: 'submitted'},
    ]);
    assert.equal(cli(wait).status, 'timeout');
  } finally {
    host.stop();
  }

  // Restart at the API address bound to the credential. Recover from the original records.
  const outage = new Date().toISOString().replace('Z', '+00:00');
  await stop();
  await start('--resume-timers', '--outage-start', outage);
  assert.deepEqual(cli(['unread', room_id]).items.map(m => m.body), ['private-hello', report, 'private-offline']);
  await login('B');
  await click('#claimReminders button');
  await check(`q('submittedAt').textContent.includes('${attempt}') && q('body').textContent === 'private-delivery'`);
  assert.equal(cli(['wallet'], '', 'C').available_g, 990);
  await click('#accept');
  assert.equal(cli(['wallet'], '', 'C').available_g, 1100);
  assert.equal(cli(['wallet']).available_g, 900);
});
