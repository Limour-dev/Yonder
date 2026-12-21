import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Open bounty, delegation and private moderation on Web and CLI', async t => {
  const {login, click, check, evaluate, guild, root, cli} = await trial(t);
  const founder = cli(['join', '', `${guild}/root.invite`]).member_id;
  for (const who of ['C', 'D']) {
    cli(['invite', `${root}/${who}.invite`]);
    cli(['join', '', `${root}/${who}.invite`], '', who);
  }
  await login('B');
  await click('#personal');
  await click('#bounties');
  await evaluate(`const bountyForm = q('newBounty').elements; bountyForm.title.value='悬赏'; bountyForm.criteria.value='标准'; bountyForm.reward_g.value=50`);
  await click('#newBounty button');
  await check(`q('marketTitle').textContent === '悬赏详情'`);
  await check(`q('marketRules').textContent.includes('14 天') && q('marketRows').textContent.includes('评审截止')`);
  const {bounty_id} = cli(['bounties']).items[0];
  cli(['enter-bounty', bounty_id, '--key', 'first'], '<b>first</b>', 'C');
  cli(['enter-bounty', bounty_id, '--key', 'second'], 'second', 'D');
  await click('#marketRefresh');
  await check(`q('marketRows').textContent.includes('<b>first</b>') && !q('marketRows').textContent.includes('second')`);
  await evaluate(`q('marketRows').querySelector('textarea').value='不符合'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('second')`);
  await click('#marketRows article > button');
  await check(`q('marketRows').textContent.includes('已发奖')`);
  await check(`q('marketRows').textContent.includes('非独占使用权') && !q('marketRows').textContent.includes('<b>first</b>')`);
  assert.equal(cli(['bounty', bounty_id], '', 'C').my_entry.rejection_reason, '不符合');

  const task = cli(['post', 'job', '--criteria', 'text', '--reward', '30', '--deposit', '10', '--key', 'p'], '', 'D');
  const {attempt_id} = cli(['take', task.task_id, '--version', '1', '--key', 't'], '', 'C');
  cli(['delegate', attempt_id, founder, 'submit', '--duration-seconds', '300', '--key', 'g'], '', 'C');
  await click('#delegations');
  await evaluate(`q('marketRows').querySelector('textarea').value='signed delivery'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('已使用')`);
  assert.equal(cli(['show', task.task_id], '', 'D').submission.body, 'signed delivery');

  const target = cli(['me'], '', 'D').member_id;
  cli(['invite', `${root}/E.invite`]);
  const appeals = cli(['join', '', `${root}/E.invite`], '', 'E').member_id;
  cli(['set-duty', 'appeals', appeals, '--key', 'appoint']);
  cli(['report', target, '--key', 'r'], '证据', 'C');
  await click('#reports');
  await check(`q('marketRows').textContent.includes('证据')`);
  await evaluate(`const f = q('marketRows').querySelector('form'); const s = f.querySelector('select');
    s.value='social'; s.onchange(); f.querySelector('input').value=600; f.querySelector('textarea').value='理由'`);
  await click('#marketRows form button');
  await check(`q('marketRows').textContent.includes('生效中')`);
  const restriction = cli(['restrictions'], '', 'D').items[0];
  cli(['appeal-restriction', restriction.ruling_id, '--key', 'a'], '异议', 'D');
  await click('#marketRefresh');
  await check(`q('marketRows').textContent.includes('申诉：异议')`);
  await check(`!q('marketRows').querySelector('textarea')`);
  cli(['lift-restriction', restriction.ruling_id, '--key', 'lift'], '解除理由', 'E');
  await click('#marketRefresh');
  await check(`q('marketRows').textContent.includes('已解除')`);
});

function volunteers(cli, root) {
  for (const name of ['J1', 'J2', 'J3']) {
    cli(['invite', `${root}/${name}.invite`]);
    cli(['join', name, `${root}/${name}.invite`], '', name);
    cli(['volunteer-jury', '--key', 'yes'], '', name);
  }
}

test('Public budget, official commission and closure across Web and CLI', async t => {
  const {login, click, check, evaluate, guild, root, cli} = await trial(t, ['--public-fund', '700']);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/reviewer.invite`]);
  const reviewer = cli(['join', '', `${root}/reviewer.invite`], '', 'R').member_id;
  volunteers(cli, root);
  cli(['invite', `${root}/invite`]);
  cli(['join', '', `${root}/invite`], '', 'C');
  await login('B');
  await click('#personal');
  await click('#fund');
  await check(`visible('allocate') && q('fundTotals').textContent.includes('可分配 700 G')`);
  await evaluate(`q('project').value = '新人手册'; q('reviewer').value = '${reviewer}'; q('allocation').value = '600'`);
  await click('#allocate button');
  await check(`q('fundTotals').textContent.includes('拨款 600 G')`);
  const budget = cli(['fund']).items[0].budget_id;
  await login('R');
  await click('#personal');
  await click('#fund');
  await click('#fundRows button');
  await check(`q('fundTitle').textContent.includes('新人手册')`);
  await click('#budgetActions button:nth-child(2)');
  await check(`visible('projectContext') && q('timing').open`);
  await evaluate(`Object.entries({title:'手册',criteria:'例子',reward_g:500,deposit_g:10,duration_seconds:600})
    .forEach(([k,v]) => q('post').elements[k].value = v)`);
  await click('#post button');
  await check(`visible('official') && q('official').textContent.includes('官方委托')`);
  assert.equal(cli(['wallet']).escrow_g, 0);
  const task = cli(['list'], '', 'C').items[0];
  const {attempt_id} = cli(['take', task.task_id, '--duration-seconds', '600', '--version', '1', '--key', 't'], '', 'C');
  cli(['submit', attempt_id, '--key', 's'], '例子', 'C');
  await click('#reload');
  await click('#accept');
  await check(`q('closing').textContent.includes('预算实付 500 G')`);
  await click('#official button');
  await check(`q('fundRows').textContent.includes('已结算')`);
  cli(['close-budget', budget, '--key', 'close']);
  await click('#refreshFund');
  await check(`q('fundTotals').textContent.includes('已归还基金 100 G')`);
  assert.equal(cli(['fund']).available_g, 200);
  assert.equal(cli(['wallet'], '', 'C').available_g, 1500);
  await click('#create');
  await check(`!visible('projectContext') && q('editorTitle').textContent === '发布委托'`);
});

test('Basic income, a gift and a sponsored public reward across Web and CLI', async t => {
  const {login, click, check, evaluate, guild, root, cli} = await trial(t,
    ['--ubi-daily', '86400000', '--ubi-cap', '20', '--ubi-limit', '1050', '--gift-threshold', '1100']);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/invite`]);
  const other = args => cli(args, '', 'C');
  const peer = other(['join', '', `${root}/invite`]).member_id;
  await login('B');
  await click('#income');
  await check(`visible('benefits') && q('incomeAmount').value === '20' && q('sendGift').disabled`);
  await click('#collect');
  assert.equal(cli(['wallet']).available_g, 1020);
  const post = key => other(['post', key, '--criteria', 'text', '--reward', '300', '--deposit', '10', '--key', key]);
  const {attempt_id} = cli(['take', post('first').task_id, '--version', '1', '--key', 'take']);
  cli(['submit', attempt_id, '--key', 'submit'], 'done');
  other(['accept', attempt_id, '--key', 'accept']);
  await click('#refreshIncome');
  await check(`q('incomeStatus').textContent.includes('已达停发线') && !q('sendGift').disabled`);
  await evaluate(`q('giftMember').value = '${peer}'; q('giftAmount').value = '50'`);
  await click('#sendGift');
  assert.equal(other(['wallet']).available_g, 750);
  volunteers(cli, root);
  const {task_id} = post('second');
  await click('#board');
  await click('#items button');
  await click('#sponsorship summary');
  await evaluate(`q('sponsorAmount').value = '40'`);
  await click('#sponsor button');
  await check(`q('amounts').textContent.includes('公众追加 40 G')`);
  other(['cancel', task_id, '--version', '2', '--key', 'cancel']);
  await click('#ledger');
  await check(`['退回追加赏金', '赠予成员', '领取基本保障'].every(s => q('items').textContent.includes(s))`);
  assert.equal(cli(['wallet']).available_g, 1270);
});
