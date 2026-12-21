import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial, until} from './trial.mjs';

test('Penalty: Web signatures and abandonment, private note, CLI whole votes', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  for (const who of 'BCDE') {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    cli(['join', who, `${root}/${who}.invite`], '', who);
    if (who !== 'B') cli(['volunteer-jury', '--key', 'yes'], '', who);
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验'; f.criteria.value = '出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.penalty.checked = true`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('明示未交付扣罚')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('超时最多全扣')`);
  await click('#agreeTerms');
  await click('#take');
  await click('#withdrawal summary');
  await evaluate(`q('abandon').elements.body.value = '私人笔记'`);
  await click('#abandon button');
  await check(`!visible('propose') && q('caseDetails').textContent.includes('扣额上限')`);
  await login('C');
  const [job] = cli(['jury'], '', 'C').items;
  await check(`!q('penaltyVote') && !q('vote') && !document.body.textContent.includes('私人笔记') &&
    q('cliReminders').innerText.includes('${job.case_id}') && q('cliReminders').innerText.includes('${job.release_at}')`);
  for (const who of 'CD') {
    cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '0', '--performance', 'missing',
      '--liability', 'breach', '--deduction', '1', '--key', 'v'], '独立复核', who);
  }
  const row = cli(['show', job.task_id], '', 'A');
  assert.equal(row.arbitration.initial.verdict.deduction_g, 1);
  assert.equal(row.state, 'disputed');
});

test('Arbitration: Web consent, scoped evidence, independent CLI votes and initial decision', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const ids = ['B', 'C', 'D', 'E'].map(who => {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    return cli(['join', who, `${root}/${who}.invite`], '', who).member_id;
  });
  for (const who of 'CDE') cli(['volunteer-jury', '--key', 'yes'], '', who);
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验出处'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('两票整票一致')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('自动立案抽席') && !q('post').elements.juror_ids`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '待核验的交付'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '发布者失联'`);
  await click('#dispute button');
  await check(`!q('arbitrate') && q('caseDetails').textContent.includes('等待裁决')`);
  await login('E');
  const [job] = cli(['jury'], '', 'E').items;
  assert.equal(job.worker, ids[0]);
  await check(`!q('jury') && !q('court') && !q('archive') && !q('vote') && !q('juryChoice') &&
    ['待我仲裁（1）', '${job.case_id}', '${job.attempt_id}', '${job.release_at}', 'jury', 'recuse'].every(s => q('cliReminders').innerText.includes(s)) &&
    !document.body.textContent.includes('待核验的交付')`);
  cli(['recuse', job.attempt_id, '--case-id', job.case_id, '--key', 'recuse'], '', 'E');
  await click('#board');
  await check(`!q('cliReminders').textContent.includes('${job.case_id}')`);
  assert.equal(cli(['jury'], '', 'E').items.length, 0);
  await login('C');
  cli(['withdraw-jury', '--key', 'leave'], '', 'C');
  assert.equal(cli(['jury'], '', 'C').volunteering, false);
  await click('#board');
  await check(`q('cliReminders').innerText.includes('待我仲裁（1）')`);
  const evidence = cli(['show', job.task_id], '', 'C');
  assert.equal(evidence.submission.body, '待核验的交付');
  assert.equal(evidence.dispute.body, '发布者失联');
  cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '125',
    '--performance', 'partial', '--liability', 'none', '--license-item', '<b>第一节</b>', '--license-item', '附录', '--key', 'v'], '<b>已完成</b>', 'C');
  await click('#board');
  await check(`!q('cliReminders').textContent.includes('${job.case_id}')`);
  const receipt = cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '125',
    '--performance', 'partial', '--liability', 'none', '--license-item', '<b>第一节</b>', '--license-item', '附录', '--key', 'v'], '核对无误', 'D');
  assert.deepEqual(receipt.verdict.license_items, ['<b>第一节</b>', '附录']);
  assert.equal(receipt.state, 'disputed');
  assert.equal(cli(['jury'], '', 'E').items.length, 0);
  await login('A');
  await click('#reviews');
  await click('#items button');
  await check(`visible('appeal') && q('caseDetails').textContent.includes('<b>已完成</b>') &&
    q('caseDetails').textContent.includes('<b>第一节</b>') && !q('caseDetails').querySelector('b')`);
});

test('Review deadline: automatic referral without a worker claim or a named panel', async t => {
  const {login, click, check, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`], '', 'B');
  const task = cli(['post', '核验到期', '--criteria', '说明', '--reward', '500', '--deposit', '100',
    '--review-seconds', '1', '--key', 'post'], '', 'A').task_id;
  const attempt = cli(['take', task, '--version', '1', '--review-seconds', '1', '--key', 'take'], '', 'B').attempt_id;
  cli(['submit', attempt, '--key', 'submit'], '等待核验', 'B');
  await until(() => cli(['show', task], '', 'A').state === 'disputed');
  await login('A');
  await click('#reviews');
  await click('#items button');
  await check(`q('caseDetails').textContent.includes('系统立案') && q('caseDetails').textContent.includes('未组成裁判席') &&
    !visible('accept') && !visible('dispute') && !q('claimPayment') && visible('propose')`);
  assert.equal(cli(['wallet'], '', 'A').escrow_g, 500);
  assert.equal(cli(['wallet'], '', 'B').escrow_g, 100);
});

test('Dispute fallback: an empty panel still allows one appeal before refund', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`], '', 'B');
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '异议兜底'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.fallback_seconds.value = 2`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('初赏退回发布者')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('立案后 2 秒')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '交付'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '发布者失联'`);
  await click('#dispute button');
  await check(`q('caseDetails').textContent.includes('当前自动结算时间') && !q('arbitrate')`);
  const [{task_id}] = cli(['disputes'], '', 'B').items;
  await until(() => cli(['show', task_id], '', 'B').arbitration.status === 'appealable');
  await click('#reload');
  await check(`visible('appeal') && q('caseDetails').textContent.includes('期满未决')`);
  assert.equal(cli(['wallet'], '', 'B').escrow_g, 100);
  await evaluate(`q('appeal').elements.body.value = '请复审'`);
  await click('#appeal button');
  await until(() => cli(['outcomes'], '', 'A').counts.fallback === 1);
  await login('A');
  await click('#outcomes');
  await click('#items button');
  await check(`q('closing').textContent.includes('到期兜底') && !visible('propose')`);
  await check(`q('closing').textContent.includes('退款 500 G')`);
  assert.equal(cli(['wallet'], '', 'A').available_g, 1000);
  assert.equal(cli(['wallet'], '', 'B').available_g, 1000);
  assert.equal(cli(['fund'], '', 'A').available_g, 0);
});

test('Arbitration: volunteer redraw, recusal and appeal to an independent CLI panel', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const ids = {};
  for (const who of 'BCDEFGHI') {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    ids[who] = cli(['join', who, `${root}/${who}.invite`], '', who).member_id;
    if ('CDE'.includes(who)) cli(['volunteer-jury', '--key', 'yes'], '', who);
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验初裁'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.fallback_seconds.value = 300`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('申诉一次')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('另抽补位') && q('terms').textContent.includes('初赏退回发布者')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '附录中列出来源'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '未确认出处'`);
  await click('#dispute button');
  await check(`q('caseDetails').textContent.includes('等待裁决')`);
  cli(['volunteer-jury', '--key', 'yes'], '', 'F');
  await login('C');
  const [seat] = cli(['jury'], '', 'C').items;
  cli(['recuse', seat.attempt_id, '--case-id', seat.case_id, '--key', 'recuse'], '', 'C');
  await click('#board');
  await check(`!q('cliReminders').textContent.includes('${seat.case_id}')`);
  const [job] = cli(['jury'], '', 'F').items;
  for (const who of ['F', 'D']) {
    cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '500',
      '--performance', 'rejected', '--liability', 'none', '--key', 'v'], '初审意见', who);
  }
  await login('B');
  await click('#disputes');
  await click('#items button');
  await check(`visible('appeal') && q('caseDetails').textContent.includes('申诉期内')`);
  for (const who of 'GHI') cli(['volunteer-jury', '--key', 'yes'], '', who);
  await evaluate(`q('appeal').elements.body.value = '<b>请复核附录</b>'`);
  await click('#appeal button');
  await check(`!visible('appeal') && q('caseDetails').textContent.includes('申诉复审')`);
  await login('G');
  const [review] = cli(['jury'], '', 'H').items;
  await check(`q('cliReminders').innerText.includes('${review.case_id}') && !document.body.textContent.includes('请复核附录')`);
  const evidence = cli(['show', job.task_id], '', 'G');
  assert.equal(evidence.arbitration.appeal_body, '<b>请复核附录</b>');
  assert.ok(!JSON.stringify(evidence).includes('初审意见'));
  cli(['vote', job.attempt_id, '--case-id', review.case_id, '--publisher-refund', '0',
    '--performance', 'full', '--liability', 'none', '--key', 'v'], '出处齐全', 'G');
  assert.notEqual(review.case_id, job.case_id);
  cli(['vote', job.attempt_id, '--case-id', review.case_id, '--publisher-refund', '0',
    '--performance', 'full', '--liability', 'none', '--key', 'v'], '符合条件', 'H');
  await login('A');
  await click('#outcomes');
  await click('#items button');
  await check(`q('closing').textContent.includes('仲裁结案') && q('caseDetails').textContent.includes('初审意见') &&
    q('caseDetails').textContent.includes('出处齐全') && !visible('appeal')`);
});
