import assert from 'node:assert/strict';

export async function collaborate({click, check, evaluate, cli, login, guild}) {
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const form = cli(['create-clause', 'Research', 'Compare {count} indexes'], '', 'A');
  await login('A');
  await click('#myJobs');
  await click('#clauses');
  await check(`q('items').textContent.includes('Research')`);
  await click('#items article button');
  await check(`q('detail').textContent.includes('count')`);
  await evaluate(`q('detail').querySelector('textarea').value = 'three'`);
  await click('#detail label + button');
  await check(`q('detail').textContent.includes('Compare three indexes')`);
  await click('#detail div.stack button:last-child');
  await check(`q('items').textContent.includes('Compare three indexes')`);
  cli(['delete-clause', form.clause_id, form.event_id], '', 'A');
  await click('#refresh');
  await check(`q('items').textContent.includes('Compare three indexes')`);
  const [signature] = cli(['promises', '--personal', 'issued'], '', 'A').items;
  assert.equal(signature.clause_revision_id, form.event_id);
  assert.equal(signature.statement, 'Compare three indexes');
  assert.equal(signature.guarantee, undefined);
}
