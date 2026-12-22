import assert from 'node:assert/strict';
import {execFileSync, spawn} from 'node:child_process';
import {once} from 'node:events';
import {appendFileSync, mkdirSync, readFileSync, writeFileSync} from 'node:fs';
import {test} from 'node:test';
import {python, run, skillClient} from './skill.mjs';
import {trial, until} from './trial.mjs';

// Only the test double is on PATH. Its sole action is a fresh read, never an acceptance.
function subscribe(root, owner, task) {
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
  const options = {cwd: root, env: {HOME: root, PATH: root, YONDER_HOME: `${root}/B`, YONDER_AUTO_INSTALL: '0'}};
  const args = ['-I', '-B', run, 'resident'];
  const host = (...op) => execFileSync(python, [...args, ...op], {...options, timeout: 10000, encoding: 'utf8'});
  host('init', '--harness', 'pi', '--owner', owner, '--workspace', workspace);
  appendFileSync(`${root}/B/resident/resident.toml`, `wake_events = ["task:${task}:submitted"]\n`);
  host('resume');
  const listener = spawn(python, [...args, 'listen'], options);
  let output = '';
  listener.stdout.setEncoding('utf8').on('data', chunk => { output += chunk; });
  const received = text => {
    assert.equal(listener.exitCode, null, 'listener stopped before completing the trial');
    return output.includes(text);
  };
  return {
    status: () => JSON.parse(host('status')),
    async ready() {
      // First baseline is announced after a change or the first bounded poll.
      const signal = AbortSignal.timeout(15000);
      while (!received('new listener positions')) await once(listener.stdout, 'data', {signal});
    },
    async checkWake(attempt) {
      await until(() => received('ok\n'));
      const [prompt, id] = JSON.parse(readFileSync(`${workspace}/calls`, 'utf8'));
      assert.equal(id, attempt);
      // The initial timer is also due. Both reasons must share a single launch.
      assert.match(prompt, /定时唤醒，订阅也有变化/);
      assert.doesNotMatch(prompt, /private-/);
      assert.equal(this.status().used, 1);
    },
    async stop() {
      if (listener.kill('SIGKILL')) await once(listener, 'exit');
    },
  };
}

test('DM relay: Web and Skill require explicit upload and single download', async t => {
  const {root, guild, cli, login, upload, click, check, download, evaluate} = await trial(t);
  const {member_id} = cli(['join', 'Sender', `${guild}/root.invite`]);
  cli(['invite', `${root}/new.invite`]);
  cli(['join', 'Receiver', `${root}/new.invite`], '', 'C');
  const skill = skillClient(root, 'C');
  const run = (...args) => JSON.parse(skill(['--full', 'relay', ...args]));
  const {room_id} = JSON.parse(skill(['--full', 'dm', member_id, '--retry', 'contact'], 'hello'));
  const source = `${root}/private-name.txt`;
  const body = '<script>not code</script>\0'.repeat(1800) + '\n';
  writeFileSync(source, body);
  await login('B');
  await click('#talk');
  await click('#inbox button');
  await evaluate(`q('relayFile').closest('details').open = true`);
  await upload('relayFile', source);
  assert.deepEqual(run('list', room_id).items, []);
  await click('#relayPut');
  await check(`q('message').textContent.includes('上传完成')`);
  const [sent] = run('list', room_id).items;
  assert.equal(sent.claimed, false);
  run('take', sent.transfer, '--out', `${root}/received`);
  assert.equal(readFileSync(`${root}/received`, 'utf8'), body);
  run('put', room_id, '--file', source);
  await click('#relayList');
  await check(`!q('proposal').textContent.includes('private-name')`);
  assert.equal(run('list', room_id).items[0].claimed, false);
  await click('.relayTake');
  await check(`q('message').textContent.includes('校验通过')`);
  assert.equal(readFileSync(await download('.bin'), 'utf8'), body);
  assert.deepEqual(run('list', room_id).items, []);
});

test('Web, CLI, Skill and simulated host: invite, collaborate, deliver and resume offline', async t => {
  const {root, guild, cli, login, click, evaluate, check, stop, start} = await trial(t);
  const {member_id} = cli(['join', 'Publisher', `${guild}/root.invite`]);
  cli(['invite', `${root}/worker.invite`]);
  cli(['join', 'Worker', `${root}/worker.invite`], '', 'C');
  const skill = skillClient(root, 'C');
  const worker = (args, input) => JSON.parse(skill(['--full', ...args], input));
  writeFileSync(`${root}/plan`, '留言后提交' + '\x01'.repeat(180000) + '约定末尾');
  const {task_id} = cli(['post', '联调', '--criteria', '记录', '--reward', '100', '--deposit', '10',
    '--contact-method', '公会私聊', '--offline-plan-file', `${root}/plan`, '--retry', 'job']);
  const preview = skill(['show', task_id]);
  assert.match(preview, /留言后提交/);
  assert.doesNotMatch(preview, /约定末尾/);
  const {room_id} = worker(['dm', member_id, '--retry', 'hello'], 'private-hello');
  const host = subscribe(root, `${cli(['me']).guild_id}:${member_id}`, task_id);
  let attempt;
  try {
    await login('B');
    await click('#talk');
    await click('#inbox button');
    await click('#checkPresence');
    await click('[data-live=show]');
    await check(`q('proposal').textContent.includes('请求展示 300 秒')`);
    await click('[data-live=invite]');
    const snapshot = worker(['presence', room_id]);
    assert.ok(snapshot.peer_visible_until);
    assert.equal(snapshot.meeting.state, 'pending');
    worker(['live', room_id, 'accept', '--retry', snapshot.change_key]);
    attempt = worker(['take', task_id, '--version', '1', '--retry', 'take']).attempt_id;
    assert.match(skill(['wait', '--events-only', '--room', room_id, '--timeout', '0']), /正常超时/);
    await evaluate(`q('chatBody').value = 'private-ping'`);
    await click('#sendMessage');
    const notice = skill(['wait', '--events-only', '--room', room_id, '--timeout', '1']);
    assert.match(notice, /message @/);
    assert.doesNotMatch(notice, /private-/);
    assert.equal(worker(['unread', room_id]).items[0].body, 'private-ping');
    worker(['send', room_id, '--retry', 'reply'], 'private-pong');
    await until(async () => (await evaluate(`q('messages').textContent.includes('private-pong')`)).value);
    await host.ready();
    assert.equal(host.status().used, 0);
    await click('#checkPresence');
    await check(`q('proposal').textContent.includes('已接受')`);
    const accepted = worker(['live', 'status', room_id]);
    await click('[data-live=renew]');
    const pending = worker(['live', 'status', room_id]);
    assert.equal(pending.meeting.expires_at, accepted.meeting.expires_at);
    assert.ok(pending.meeting.renewal.incoming);
    assert.match(skill(['live', room_id, 'refuse', '--retry', pending.change_key]), /续期请求已取消/);
    const propose = ['live', room_id, 'renew', '--for', '2m', '--budget', '15m', '--retry',
      worker(['presence', room_id]).change_key];
    assert.match(skill(propose), /等待对方确认/);
    await click('#checkPresence');
    await check(`q('proposal').textContent.includes('对方申请续期 120 秒')`);
    await click('[data-live=renew]');
    await check(`q('proposal').textContent.includes('双方已续期')`);
    const renewed = worker(['presence', room_id]);
    assert.equal(Date.parse(renewed.meeting.expires_at) - Date.parse(accepted.meeting.expires_at), 120000);
    assert.equal(renewed.peer_visible_until, accepted.peer_visible_until);
    assert.equal(worker(propose).extended, false); // historical receipt does not reapply intent
    await click('[data-live=leave]');
    assert.equal(worker(['presence', room_id]).meeting.state, 'ended');
    assert.equal(worker(['presence', room_id]).peer_visible_until, undefined);
    await evaluate(`q('logout').click()`);
    await until(async () => (await evaluate(`document.getElementById('gate')?.checkVisibility()`)).value);

    const wait = ['wait', '--events-only', '--room', room_id, '--task', task_id, '--timeout', '0'];
    assert.equal(cli(wait).status, 'timeout');
    const sent = worker(['send', room_id, '--retry', 'offline'], 'private-offline');
    worker(['submit', attempt, '--retry', 'submit'], 'private-delivery');
    await host.checkWake(attempt);
    assert.deepEqual(cli(wait).events, [
      {kind: 'dm', room_id, message_id: sent.message_id, seq: sent.seq, sent_at: sent.at, incoming_count: 1},
      {kind: 'task', task_id, version: 1, state: 'submitted'},
    ]);
    assert.equal(cli(wait).status, 'timeout');
  } finally {
    await host.stop();
  }

  // Restart on a fresh port. Recover from the original records, not the previous tab or the host prompt.
  const outage = new Date().toISOString().replace('Z', '+00:00');
  await stop();
  await start('--resume-timers', '--outage-start', outage);
  assert.equal(cli(['presence', room_id]).meeting, null);
  assert.deepEqual(cli(['unread', room_id]).items.map(m => m.body), ['private-hello', 'private-pong', 'private-offline']);
  await login('B');
  await click('#claimReminders button');
  await check(`q('submittedAt').textContent.includes('${attempt}') && q('body').textContent === 'private-delivery'`);
  assert.equal(cli(['wallet'], '', 'C').available_g, 990);
  await click('#accept');
  assert.equal(cli(['wallet'], '', 'C').available_g, 1100);
  assert.equal(cli(['wallet']).available_g, 900);
});
