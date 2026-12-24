import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Child review: check my original parent attempt in place after a retake', async t => {
  const {login, evaluate, click, check, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of ['B', 'C']) {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
  }
  const terms = ['--duration-seconds', '600'];
  const main = cli(['post', '主单', '--criteria', 'text', '--reward', '500', '--deposit', '100',
    ...terms, '--retry', 'main'], '', 'A');
  const first = cli(['take', main.task_id, '--version', '1', '--retry', 'first']);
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
  const next = cli(['take', main.task_id, '--version', '2', '--retry', 'again']);
  await click('#parentJob');
  await check(`q('message').textContent.includes('尝试已变化') && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('主动放弃 · v1') &&
    q('parentHistory').innerText.includes('退押 ${stop.refund_g} G') &&
    !q('parentHistory').textContent.includes('private note') && !q('parentHistory').textContent.includes('${next.attempt_id}')`);
  await click('#parentHistory article button');
  await check(`q('parentHistory').innerText.includes('事件 ${stop.event_id}')`);
  const costs = () => cli(['outcomes', '--parent-attempt-id', first.attempt_id]);
  assert.equal(costs().unclosed.publisher_funding_g, 200);
  await check(`q('parentHistory').innerText.includes('分包总支出 · 父尝试 ${first.attempt_id}')`);
  await check(`q('parentHistory').innerText.includes('本轮结算单') && q('parentHistory').innerText.includes('未结算的直接子单')`);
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
  await check(`q('parentHistory').innerText.includes('已结算净收益') && q('parentHistory').innerText.includes('-200 G')`);
  await check(`q('statement').innerText.includes('委托人') && q('statement').innerText.includes('本人赏金出资')`);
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

  // No public profile or previously opened thread. Start from a signatory.
  const alice = cli(['me'], '', 'A').member_id;
  cli(['dm', alice, '--attempt-id', first.attempt_id, '--retry', 'old'], 'marked first');
  await click('#directory');
  await evaluate(`q('partnerId').value = '${alice}'`);
  await click('#findCooperation button');
  await check(`q('people').innerText.includes('未发布公开档案') && q('people').innerText.includes('打开已有私信')`);
  await click('#people article article:last-of-type button');
  await check(`q('people').innerText.includes('private note') && q('people').innerText.includes('主动放弃')`);
  await evaluate(`window.findRelated = label => [...q('people').querySelectorAll('button')].find(b => b.textContent === label).id = 'related'`);
  for (const [label, expected] of [['本轮标注的私信', 'marked first'], ['本轮本人流水', stop.event_id], ['可见直接子单', '查词']]) {
    await evaluate(`q('related')?.removeAttribute('id'); findRelated('${label}')`);
    await click('#related');
    await check(`q('related').parentNode.innerText.includes('${expected}')`);
  }

  const bob = cli(['me']).member_id;
  const space = cli(['create-space', 'Source'], '', 'A').space_id;
  const draft = cli(['write-draft', space], 'original manuscript', 'A').draft_id;
  cli(['draft-access', draft, '--continue', bob], '', 'A');
  cli(['publish-article', 'Afterword', '--from-draft', draft], 'publication');
  await evaluate(`q('related').removeAttribute('id'); findRelated('作品间的直接出处')`);
  await click('#related');
  await check(`q('related').parentNode.innerText.includes('Afterword')`);
  await click('#related + div .stack button');
  await check(`q('people').innerText.includes('original manuscript')`);
  cli(['draft-access', draft, '--revoke', bob], '', 'A');
  await click('#related');
  await click('#related');
  await check(`!q('people').textContent.includes('${draft}') && !q('people').textContent.includes('Afterword')`);
});
