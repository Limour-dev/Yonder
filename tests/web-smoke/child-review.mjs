import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Child review: check my original parent attempt in place after a retake', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of ['B', 'C']) {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
  }
  const terms = ['--duration-seconds', '600', '--allow-subcontract'];
  const main = cli(['post', '主单', '--criteria', 'text', '--reward', '500', '--deposit', '100',
    ...terms, '--key', 'main'], '', 'A');
  const first = cli(['take', main.task_id, '--version', '1', ...terms, '--key', 'first']);
  const child = cli(['post', '查词', '--criteria', 'text', '--reward', '200', '--deposit', '50',
    '--parent-attempt-id', first.attempt_id, '--key', 'child']);
  const take = cli(['take', child.task_id, '--version', '1', '--key', 'take'], '', 'C');
  cli(['submit', take.attempt_id, '--key', 'answer'], 'child delivery', 'C');
  await login('B');
  await click('#reviews');
  await click('#items button');
  await check(`!q('parentRecord').hidden && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('执行截止 ${first.deadline_at}')`);
  await click('#parentRecord');
  const stop = cli(['abandon', first.attempt_id, '--key', 'stop'], 'private note');
  const next = cli(['take', main.task_id, '--version', '2', ...terms, '--key', 'again']);
  await click('#parentJob');
  await check(`q('message').textContent.includes('尝试已变化') && q('parentHistory').hidden`);
  await click('#parentRecord');
  await check(`q('parentHistory').innerText.includes('主动放弃 · v1') &&
    q('parentHistory').innerText.includes('退押 ${stop.refund_g} G · 罚押 ${stop.forfeit_g} G') &&
    !q('parentHistory').textContent.includes('private note') && !q('parentHistory').textContent.includes('${next.attempt_id}')`);
  await click('#parentHistory article button');
  await check(`q('parentHistory').innerText.includes('事件 ${stop.event_id}')`);
  await click('#parentHistory .childOutcomes');
  await check(`q('parentHistory').innerText.includes('本人出资仍托管 200 G')`);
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
  await click('#parentHistory .childOutcomes');
  await check(`q('parentHistory').innerText.includes('本人实付合计 200 G')`);
  await click('#work');
  await click('#items button');
  await check(`q('taskId').textContent.includes('${next.attempt_id}') && q('parentRecord').hidden && !q('parentHistory').textContent`);
  await check(`q('closing').hidden && !q('closing').textContent`);

  // B can follow a transfer without copying an ID, but not into a different round.
  await click('#ledger');
  await click('#items button');
  await check(`q('transferId').value === '${paid.closing_event_id}' && q('eventTask').innerText.includes('手动验收 · v1') &&
    q('eventTask').innerText.includes('尝试 ${take.attempt_id}') && !q('items').querySelector('button')`);
  await evaluate(`q('transferId').value = '${next.event_id}'`);
  await click('#findTransfers button');
  await check(`q('eventTask').innerText.includes('接单锁押 · v2')`);
  cli(['abandon', next.attempt_id, '--key', 'stop-again'], 'another private note');
  await click('#eventTask button');
  await check(`q('message').textContent.includes('尝试已变化') && !q('listing').hidden`);
  await click('#refresh');
  await check(`q('eventTask').innerText.includes('已更新至 v3') && !q('eventTask').querySelector('.openVersion')`);
  await evaluate(`q('transferId').value = '${stop.event_id}'`);
  await click('#findTransfers button');
  await check(`q('eventTask').innerText.includes('主动放弃 · v1') && q('eventTask').innerText.includes('${first.attempt_id}') &&
    !q('eventTask').textContent.includes('private note') && !q('eventTask').querySelector('.openVersion')`);
  await click('#eventTask .taskTransfers');
  await check(`q('historyScope').value === 'task_id' && q('transferId').value === '${main.task_id}' && q('eventTask').hidden &&
    q('items').innerText.includes('主动放弃 · v1 · 尝试 ${first.attempt_id}') &&
    q('items').innerText.includes('接单锁押 · v2 · 尝试 ${next.attempt_id}') &&
    !q('items').textContent.includes('private note') && !q('items').textContent.includes('${child.task_id}')`);
  await evaluate(`q('historyScope').value = 'event_id'; q('transferId').value = ''`);
  await click('#refresh');
  await check(`q('heading').innerText.includes('委托 ${main.task_id}') && q('historyScope').value === 'task_id'`);
  await click('#items button');
  await check(`q('eventTask').innerText.includes('主动放弃 · v2') && q('historyScope').value === 'event_id'`);

  // A funding event has no attempt; giving up priority can still change its version.
  const target = cli(['me'], '', 'C').member_id;
  const reserved = cli(['post', '查词', '--criteria', 'text', '--reward', '10', '--deposit', '1',
    '--target-member-id', target, '--priority-seconds', '600', '--key', 'reserved']);
  await click('#allTransfers');
  await click('#items button');
  await check(`q('eventTask').innerText.includes('发单出资 · v1') && !q('eventTask').innerText.includes('尝试')`);
  cli(['decline-priority', reserved.task_id, '--version', '1', '--key', 'decline'], '', 'C');
  await click('#eventTask button');
  await check(`q('message').textContent.includes('委托版本已变化') && !q('listing').hidden`);
  await click('#refresh');
  await check(`q('eventTask').innerText.includes('已更新至 v2') && !q('eventTask').querySelector('.openVersion')`);

  // C returns with only the event ID. A has the same ID but no stake in the child.
  for (const who of ['C', 'A']) {
    await login(who);
    await click('#ledger');
    await check(`!q('findTransfers').hidden && !q('transferId').value && q('allTransfers').hidden`);
    await click('#payments');
    await check(`q('heading').innerText.includes('赏金收付') && q('payments').hidden && !q('allTransfers').hidden`);
    if (who === 'C') {
      await check(`q('items').childElementCount === 1 && q('items').innerText.includes('收到赏金 · 200 G') &&
        q('items').innerText.includes('父尝试 ${first.attempt_id}') && !q('items').innerText.includes('退还押金') &&
        q('items').innerText.includes('另退押 50 G · 本次结案可用共增加 250 G') && !q('items').innerText.includes('本人退款') &&
        !q('items').innerText.includes('本人实付') && !q('items').textContent.includes('child delivery')`);
    } else {
      await check(`q('items').innerText.includes('暂无赏金收付') && !q('items').textContent.includes('${paid.closing_event_id}')`);
    }
    await evaluate(`q('transferId').value = '${paid.closing_event_id}'`);
    await click('#findTransfers button');
    await check(`q('heading').innerText.includes('${paid.closing_event_id}') && !q('allTransfers').hidden && q('more').hidden`);
    if (who === 'C') {
      await check(`q('eventTask').innerText.includes('查词') && q('eventTask').innerText.includes('委托 ${child.task_id}') &&
        q('eventTask').innerText.includes('父尝试 ${first.attempt_id}') && !q('eventTask').textContent.includes('child delivery')`);
      await check(`q('items').childElementCount === 2 && q('items').innerText.includes('收到赏金 · 200 G') &&
        q('items').innerText.includes('可用变动 +200 G · 托管变动 0 G') && q('items').innerText.includes('退还押金 · 50 G') &&
        q('items').innerText.includes('可用变动 +50 G · 托管变动 -50 G')`);
      await check(`!q('listSummary').hidden && q('listSummary').innerText.includes('可用 +250 G · 托管 -50 G · 合计 +200 G')`);
      await evaluate(`q('transferId').value = 'invalid'`);
      await check(`!q('transferId').checkValidity()`);
      await click('#refresh');
      await check(`q('transferId').value === '${paid.closing_event_id}' && q('items').childElementCount === 2`);
      await click('#eventTask button');
      await check(`q('taskId').innerText.includes('${take.attempt_id}') && q('body').innerText === 'child delivery' &&
        q('closing').innerText.includes('${paid.closing_event_id}')`);
      await click('#closing .taskTransfers');
      await check(`q('heading').innerText.includes('委托 ${child.task_id}') && q('items').childElementCount === 3 &&
        q('items').innerText.includes('接单锁押 · v1') && !q('items').innerText.includes('发单出资')`);
      await check(`!q('listSummary').hidden && q('listSummary').innerText.includes('各版共 3 笔') &&
        q('listSummary').innerText.includes('可用 +200 G · 托管 0 G · 合计 +200 G')`);
      await click('#ledger');
      await click('#items button');
    } else {
      await check(`q('items').innerText.includes('未查到本人流水') && !q('items').querySelector('.entry')`);
      await check(`q('listSummary').hidden && !q('listSummary').textContent`);
      await check(`q('eventTask').hidden && !q('eventTask').textContent`);
      await evaluate(`q('historyScope').value = 'task_id'; q('transferId').value = '${child.task_id}'`);
      await click('#findTransfers button');
      await check(`q('items').innerText.includes('请核对委托 ID') && !q('items').querySelector('.entry') && q('eventTask').hidden`);
      await check(`q('listSummary').hidden && !q('listSummary').textContent`);
    }
    await click('#allTransfers');
    await check(`!q('transferId').value && q('allTransfers').hidden && q('items').innerText.includes('初始金')`);
    await check(`q('listSummary').hidden && !q('listSummary').textContent`);
    await check(`q('eventTask').hidden && !q('eventTask').textContent`);
    await click('#work');
    await check(`q('findTransfers').hidden`);
  }
});
