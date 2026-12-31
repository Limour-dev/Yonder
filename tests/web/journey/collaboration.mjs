import assert from 'node:assert/strict';

export async function collaborate({click, check, evaluate, cli, login, guild}) {
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await click('#myJobs');
  await click('#promises');
  await click('#items > button');
  await evaluate(`document.querySelector('dialog[open] textarea').value = 'Compare three indexes'`);
  await click('dialog[open] textarea + button');
  await check(`document.querySelector('dialog[open]:last-child .manuscript').textContent === 'Compare three indexes'`);
  await click('dialog[open]:last-child > button:last-child');
  await check(`q('items').textContent.includes('Compare three indexes')`);
  const [signature] = cli(['promises', '--personal', 'issued'], '', 'A').items;
  assert.equal(signature.statement, 'Compare three indexes');
  assert.equal(signature.guarantee, undefined);
}
