import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Child review: check my original parent attempt in place after a retake', async t => {
  const {login, click, check, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of ['B', 'C']) {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
  }
  const terms = ['--duration-seconds', '600', '--allow-subcontract'];
  const main = cli(['post', '主单', '--criteria', 'text', '--reward', '500', '--deposit', '100',
    ...terms, '--retry', 'main'], '', 'A');
  const first = cli(['take', main.task_id, '--version', '1', ...terms, '--retry', 'first']);
  const child = cli(['post', '查词', '--criteria', 'text', '--reward', '200', '--deposit', '50',
    '--parent-attempt-id', first.attempt_id, '--retry', 'child']);
  const take = cli(['take', child.task_id, '--version', '1', '--retry', 'take'], '', 'C');
  cli(['submit', take.attempt_id, '--retry', 'answer'], 'child delivery', 'C');
  await login('B');
  await click('#reviews');
  await click('#items button');
  await check(`!q('parentRecord').hidden && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('执行截止 ${first.deadline_at}')`);
  await click('#parentRecord');
  const stop = cli(['abandon', first.attempt_id, '--retry', 'stop'], 'private note');
  const next = cli(['take', main.task_id, '--version', '2', ...terms, '--retry', 'again']);
  await click('#parentJob');
  await check(`q('message').textContent.includes('尝试已变化') && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('主动放弃 · v1') &&
    q('parentHistory').innerText.includes('退押 ${stop.refund_g} G · 罚押 ${stop.forfeit_g} G') &&
    !q('parentHistory').textContent.includes('private note') && !q('parentHistory').textContent.includes('${next.attempt_id}')`);
  await click('#parentHistory article button');
  await check(`q('parentHistory').innerText.includes('事件 ${stop.event_id}')`);
  const costs = () => cli(['outcomes', '--parent-attempt-id', first.attempt_id]);
  assert.equal(costs().unclosed.publisher_funding_g, 200);
  await check(`q('parentHistory').innerText.includes('outcomes --parent-attempt-id ${first.attempt_id}')`);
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
  assert.equal(costs().total_spent_g, '200');
  await click('#parentHistory [data-children=outcomes]');
  await check(`q('heading').innerText.includes('${first.attempt_id}') && q('items').textContent.includes('${paid.closing_event_id}')`);
  await click('#work');
  await click('#items button');
  await check(`q('taskId').textContent.includes('${next.attempt_id}') && q('parentRecord').hidden && !q('parentHistory').textContent`);
  await check(`q('closing').hidden && !q('closing').textContent`);

  await click('#ledger');
  await check(`!q('findTransfers') && !q('payments') && !q('items').querySelector('button') &&
    q('items').innerText.includes('${paid.closing_event_id}') && q('items').innerText.includes('支付赏金 · 200 G')`);
  const event = ['history', '--event-id', paid.closing_event_id];
  const worker = cli(event, '', 'C');
  assert.equal(worker.items.length, 2);
  assert.equal(worker.event_task.attempt_id, take.attempt_id);
  assert.equal(worker.event_task.parent_attempt_id, first.attempt_id);
  assert.equal(worker.event_totals.available_delta_g, 250);
  assert.equal(worker.event_totals.net_delta_g, 200);
  assert.deepEqual(cli(event, '', 'A').items, []);
  assert.deepEqual(cli(['history', '--task-id', child.task_id], '', 'A').items, []);
  const stopped = cli(['history', '--event-id', stop.event_id]);
  assert.equal(stopped.event_task.version, 1);
  assert.equal(stopped.event_task.current_version, 2);
  assert.equal(stopped.event_task.attempt_id, first.attempt_id);
});
