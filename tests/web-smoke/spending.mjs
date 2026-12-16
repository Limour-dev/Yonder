import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Task ledger: keep the first read totals across pages until refresh', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const terms = ['--duration-seconds', '600'];
  const task = cli(['post', '主单', '--criteria', 'text', '--reward', '500', '--deposit', '1',
    ...terms, '--key', 'post'], '', 'A');
  const take = v => cli(['take', task.task_id, '--version', String(v), ...terms, '--key', `take-${v}`]);
  for (let v = 1; v <= 10; v++) {
    const result = cli(['abandon', take(v).attempt_id, '--key', `stop-${v}`], 'private note');
    assert.equal(result.forfeit_g, 1);
  }
  const last = take(11);
  await login('B');
  await click('#ledger');
  await evaluate(`q('historyScope').value = 'task_id'; q('transferId').value = '${task.task_id}'`);
  await click('#findTransfers button');
  const initial = `q('listSummary').innerText.includes('各版共 21 笔') &&
    q('listSummary').innerText.includes('可用 -11 G · 托管 +1 G · 合计 -10 G')`;
  await check(`${initial} && q('items').childElementCount === 20 && !q('more').hidden`);
  cli(['submit', last.attempt_id, '--key', 'submit'], 'private delivery');
  cli(['accept', last.attempt_id, '--key', 'accept'], '', 'A');
  await click('#more');
  await check(`${initial} && q('items').childElementCount === 21 && q('more').hidden`);
  await click('#refresh');
  await check(`q('listSummary').innerText.includes('各版共 23 笔') &&
    q('listSummary').innerText.includes('可用 +500 G · 托管 0 G · 合计 +500 G') &&
    q('items').innerText.includes('收到赏金 · 510 G') && !q('items').textContent.includes('private')`);
});

test('Child reviews and spending: find an older submission, then reconcile across pages', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of ['B', 'C']) {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
  }
  const price = ['--criteria', 'text', '--reward', '5', '--deposit', '1'];
  const options = ['--duration-seconds', '600', '--allow-subcontract'];
  const main = cli(['post', '主单', ...price, ...options, '--key', 'main'], '', 'A');
  const parent = cli(['take', main.task_id, '--version', '1', ...options, '--key', 'main']);
  const link = ['--parent-attempt-id', parent.attempt_id];
  const post = key => cli(['post', '查词', ...price, ...link, '--key', key]);
  const child = post('first');
  const take = cli(['take', child.task_id, '--version', '1', '--key', 'take'], '', 'C');
  cli(['submit', take.attempt_id, '--key', 'answer'], 'private delivery', 'C');
  const siblings = Array.from({length: 20}, (_, i) => post(`open-${i}`));
  assert.ok(cli(['list', ...link]).items.every(row => row.state === 'open'));
  await login('B');
  await check(`q('workReminder').textContent.includes('本轮锁押 1 G') && q('workReminder').textContent.includes('查询时还剩')`);
  await check(`q('workReminder').textContent.includes('查看子单 · 待验收与异议 1')`);
  await click('#workReminder button:nth-of-type(2)');
  await check(`q('taskId').textContent.includes('${parent.attempt_id}') && q('childJobs').textContent.includes('${take.attempt_id}')`);
  await check(`!q('childJobs').textContent.includes('private delivery')`);
  await click('#situation');
  await check(`q('listSummary').textContent.includes('可交付 1') && q('items').firstChild.textContent.includes('${parent.attempt_id}') &&
    q('items').lastChild.textContent.includes('${take.attempt_id}') && !q('items').textContent.includes('private delivery') && q('more').hidden`);
  await click('#work');
  await check(`q('items').textContent.includes('待验收与异议 1')`);
  await click('#items button:last-child');
  await check(`q('childJobs').textContent.includes('${take.attempt_id}') && q('moreChildren').hidden`);
  await check(`!q('childJobs').textContent.includes('private delivery') && !q('submit').hidden`);
  await click('#children');
  await check(`q('childJobs').childElementCount === 20 && !q('moreChildren').hidden`);
  await click('#moreChildren');
  await check(`q('childJobs').childElementCount === 21 && q('moreChildren').hidden`);
  await click('#childReviews');
  await check(`q('childHeading').textContent.includes('待验收与异议 1') && q('childJobs').childElementCount === 1`);
  await click('#attempts');
  await click('#items .childOutcomes');
  await check(`q('items').innerText.includes('未结案 21 单 · 本人出资仍托管 105 G') && q('items').innerText.includes('本人实付合计 0 G')`);
  await click('#items .childReviews');
  await check(`q('heading').textContent.includes('${parent.attempt_id}') && q('items').textContent.includes('${take.attempt_id}')`);
  await check(`!q('items').textContent.includes('private delivery')`);
  cli(['accept', take.attempt_id, '--key', 'pay']);
  await click('#refresh');
  await check(`q('heading').textContent.includes('${parent.attempt_id}') && q('items').textContent.includes('暂无')`);
  await click('#work');
  await click('#items button');
  await click('#childReviews');
  await check(`q('childJobs').textContent.includes('暂无') && !q('childJobs').querySelector('button')`);
  assert.equal(cli(['work']).items[0].child_reviews, 0);
  await click('#situation');
  await check(`q('items').textContent.includes('待验收与异议 0') && !q('items').textContent.includes('${take.attempt_id}')`);
  await click('#board');
  await check(`!q('workReminder').textContent.includes('查看子单')`);

  // A separate refund with the same title must not appear under this attempt.
  const other = cli(['post', '查词', ...price, '--key', 'other']);
  const late = post('late');
  cli(['submit', parent.attempt_id, '--key', 'main'], 'main delivery');
  cli(['accept', parent.attempt_id, '--key', 'main'], '', 'A');
  await click('#situation');
  await check(`q('items').textContent.includes('没有仍可交付') && !q('items').textContent.includes('${parent.attempt_id}')`);
  await click('#attempts');
  await click('#closedFilter');
  await click('#items .childOutcomes');
  await check(`q('items').textContent.includes('子单已结案 1 单 · 本人实付合计 5 G')`);
  await check(`q('items').innerText.includes('未结案 21 单 · 本人出资仍托管 105 G') && q('items').querySelector('.childReviews').hidden`);
  await click('#items .childPostings');
  await check(`q('heading').textContent.includes('${parent.attempt_id}') && q('listSummary').textContent.includes('未交付 21 单')`);
  await click('#more');
  await check(`q('items').childElementCount === 21 && q('items').textContent.includes('${siblings[0].task_id}') && !q('items').textContent.includes('${other.task_id}')`);
  await click('#refresh');
  await check(`q('items').childElementCount === 20 && !q('items').textContent.includes('${other.task_id}')`);
  await click('#postings');
  await check(`!q('heading').textContent.includes('${parent.attempt_id}') && q('items').textContent.includes('${other.task_id}')`);
  cli(['cancel', other.task_id, '--version', '1', '--key', 'other']);
  await click('#attempts');
  await click('#closedFilter');
  await click('#items .childOutcomes');
  await check(`q('items').textContent.includes('${take.attempt_id}') && !q('items').textContent.includes('${other.task_id}')`);
  await check(`!q('items').textContent.includes('private delivery') && q('items').textContent.includes('实收赏金 5 G · 退押 1 G')`);
  await click('#items article article button:last-of-type');
  await check(`q('items').textContent.includes('reward:${child.task_id}')`);
  await click('#items .childOutcomes');
  await check(`!q('items').innerText.includes('${take.attempt_id}')`);
  for (const sibling of siblings) cli(['cancel', sibling.task_id, '--version', '1', '--key', sibling.task_id]);
  await click('#items .childOutcomes');
  await check(`q('items').textContent.includes('子单已结案 21 单 · 本人实付合计 5 G') && !q('items').textContent.includes('${take.attempt_id}')`);
  cli(['cancel', late.task_id, '--version', '1', '--key', 'late']);
  await click('#items .moreOutcomes');
  await check(`q('message').textContent.includes('子单有新结案') && q('items').textContent.includes('${late.task_id}')`);
  await check(`q('items').innerText.includes('未结案 0 单 · 本人出资仍托管 0 G') && q('items').querySelector('.childPostings').hidden`);
  await click('#items .moreOutcomes');
  await check(`q('items').querySelectorAll('article article').length === 22 && q('items').querySelector('.moreOutcomes').hidden`);
  await check(`q('items').textContent.includes('${take.attempt_id}') && !q('items').textContent.includes('${other.task_id}')`);

  // With no IDs, B can find both sides even after a page of unrelated refunds.
  await click('#ledger');
  await check(`!q('items').textContent.includes('${take.attempt_id}')`);
  await click('#payments');
  await click('#refresh');
  await check(`q('heading').innerText.includes('赏金收付') && q('items').childElementCount === 2 && q('more').hidden`);
  await check(`q('items').firstElementChild.innerText.includes('收到赏金 · 5 G') &&
    q('items').firstElementChild.innerText.includes('委托 ${main.task_id}') &&
    q('items').lastElementChild.innerText.includes('支付赏金 · 5 G') &&
    q('items').lastElementChild.innerText.includes('本人实付 5 G · 历史罚押 0 G') &&
    q('items').lastElementChild.innerText.includes('查词') && q('items').lastElementChild.innerText.includes('父尝试 ${parent.attempt_id}') &&
    !q('items').textContent.includes('${other.task_id}')`);
  await click('#items > :last-child button');
  await check(`q('eventTask').innerText.includes('尝试 ${take.attempt_id}') && !q('payments').hidden`);

  // An unread DM identifies the child worker, not the publisher of B's equally priced main task.
  const a = cli(['me'], '', 'A').member_id;
  const b = cli(['me']).member_id;
  const c = cli(['me'], '', 'C').member_id;
  cli(['dm', b, '--key', 'follow-up'], 'private follow-up', 'C');
  await click('#talk');
  await check(`!q('proposal').querySelector('.peerPayments')`);
  await click('#inbox button');
  await click('#proposal .peerPayments');
  await check(`q('heading').innerText.includes('与成员 ${c} 的赏金收付') && q('historyScope').value === 'counterparty_id' &&
    q('transferId').value === '${c}' && q('items').childElementCount === 1 && q('items').innerText.includes('接单者 ${c}') &&
    q('items').innerText.includes('本人实付 5 G') && q('items').innerText.includes('${child.task_id}') &&
    q('items').innerText.includes('本人退款 0 G') && !q('items').innerText.includes('另退押') &&
    !q('items').textContent.includes('private follow-up') && q('talk').textContent.includes('1 未读')`);
  await evaluate(`q('transferId').value = '${a}'`);
  await click('#refresh');
  await check(`q('transferId').value === '${c}' && q('items').childElementCount === 1`);
  await evaluate(`q('transferId').value = '${a}'`);
  await click('#findTransfers button');
  await check(`q('items').childElementCount === 1 && q('items').innerText.includes('发布者 ${a}') &&
    q('items').innerText.includes('另退押 1 G · 本次结案可用共增加 6 G') && !q('items').innerText.includes('本人退款') &&
    q('items').innerText.includes('收到赏金 · 5 G') && q('items').innerText.includes('${main.task_id}')`);
  await evaluate(`q('transferId').value = '${b}'`);
  await click('#findTransfers button');
  await check(`q('items').innerText.includes('未查到双方赏金收付') && !q('items').querySelector('.entry')`);
  await click('#payments');
  await check(`!q('transferId').value && q('items').childElementCount === 2 && q('historyScope').value === 'event_id'`);
  assert.equal(cli(['inbox']).total_unread, 1);
});
