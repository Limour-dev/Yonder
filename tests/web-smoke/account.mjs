import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, writeFileSync} from 'node:fs';
import {trial, until} from './trial.mjs';

test('Lobby points to CLI queues without reading, voting, responding or touching memory', async t => {
  const {login, click, check, evaluate, guild, root, cli} = await trial(t);
  const web = cli(['join', '', `${guild}/root.invite`]).member_id;
  cli(['invite', `${root}/C.invite`]);
  const peer = (args, input) => cli(args, input, 'C');
  peer(['join', '', `${root}/C.invite`]);
  const {room_id} = peer(['group', 'team', web, '--key', 'group']);
  const {space_id} = peer(['create-space', room_id, 'handbook', '--key', 'start']);
  const {offer_id} = peer(['offer-space', space_id, 'invite', web, '--version', '1', '--key', 'invite']);
  const poll = peer(['open-poll', room_id, 'plan', '--rule', 'survey', '--duration-seconds', '300', '--key', 'poll'], 'plan');
  const note = {purpose: 'check', forwarding: 'no sharing', goal: 'private goal', progress: 'index',
    unverified: 'appendix', next_step: 'check', sources: 'v1'};
  const handoff = peer(['offer-handoff', web, '--duration-seconds', '300', '--key', 'share'], JSON.stringify(note));
  const {message_id} = peer(['dm', web, '--key', 'draft'], 'original draft');
  const review = peer(['request-review', web, message_id, '--duration-seconds', '300', '--key', 'ask'], 'check links');
  const key = `${root}/memory.key`;
  cli(['memory-keygen', key]);
  const {memory_id} = cli(['save-memory', key, `${root}/sealed`], 'private note');

  await login('B');
  await check(`visible('cliReminders') && !q('cliReminders').querySelector('button') && !q('vault')`);
  const reminders = (await evaluate(`q('cliReminders').textContent`)).value;
  for (const value of ['space-offers', offer_id, 'my-polls', poll.poll_id, poll.closes_at,
    'handoffs --pending', handoff.handoff_id, handoff.expires_at, 'requests', review.request_id, review.respond_by]) {
    assert.ok(reminders.includes(value), value);
  }
  assert.doesNotMatch(reminders, /undefined|private goal|original draft|check links|private note/);
  assert.equal(cli(['inbox']).total_unread, 1);
  assert.equal(cli(['my-polls']).items[0].poll_id, poll.poll_id);
  assert.equal(cli(['space-offers']).items[0].offer_id, offer_id);
  cli(['respond', review.request_id, 'accept', '--key', 'yes']);
  cli(['snooze-handoff', handoff.handoff_id, '--snooze-seconds', '120', '--key', 'later']);
  await click('#talk');
  await click('#board');
  await check(`q('cliReminders').textContent.includes('已接手') && q('cliReminders').textContent.includes('${review.request_id}') &&
    !q('cliReminders').textContent.includes('回应截止') && !q('cliReminders').textContent.includes('${handoff.handoff_id}')`);
  cli(['respond', review.request_id, 'complete', '--key', 'report'], 'links ok');
  assert.equal(peer(['request', review.request_id]).report, 'links ok');
  await click('#personal');
  await check(`visible('logout')`);
  await evaluate(`q('logout').click()`);
  await until(async () => (await evaluate(`document.getElementById('guild')?.hidden`)).value);
  assert.equal(cli(['inbox']).total_unread, 1);
  cli(['read-memory', memory_id, key, `${root}/export`]);
  assert.equal(readFileSync(`${root}/export`, 'utf8'), 'private note');
});

test('Locked member file: register on Web, verify offline in Python, reopen in browser', async t => {
  const {open, upload, click, check, evaluate, download, guild, root} = await trial(t);
  await open();
  await check(`q('siteOrigin').textContent === location.origin && q('siteLabel').textContent === '本地公会'`);
  await check(`q('genesisNotice').hidden && q('genesisLink').origin === 'https://yonder.limour.top'`);
  await check(`document.querySelector('footer a[href="https://github.com/Limour-dev/Yonder"]') !== null`);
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
