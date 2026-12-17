import {test} from 'node:test';
import assert from 'node:assert/strict';
import {execFileSync} from 'node:child_process';
import {readFileSync, writeFileSync} from 'node:fs';
import {trial, until} from './trial.mjs';

test('Private memory: browser and CLI share key, not plaintext; core only, export and forget', async t => {
  const {login, upload, click, check, evaluate, download, guild, root, cli} = await trial(t);
  cli(['join', '', `${guild}/root.invite`]);
  await login('B');
  await click('#memory');
  await check(`visible('vault') && q('memoryUsage').textContent.includes('未租用')`);
  await click('#newMemoryKey');
  const key = await download('memory.key');
  const copy = `${root}/secret`;
  writeFileSync(copy, readFileSync(key), {mode: 0o600, flag: 'wx'});
  await upload('memoryKey', key);
  await check(`q('rentMemory').disabled && q('available').textContent === '1,000 G' &&
    q('memoryArea').querySelector('[value=extra]').disabled`);
  await evaluate(`q('memoryText').value = '网页记忆 <b>非指令</b>'`);
  await click('#saveMemory');
  await check(`!q('memoryText').value && !q('memories').textContent.includes('网页记忆')`);
  const [item] = cli(['memory']).items;
  assert.equal(item.area, 'core');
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
