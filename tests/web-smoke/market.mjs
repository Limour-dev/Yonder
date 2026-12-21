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
  const {bounty_id} = cli(['post-bounty', '悬赏', '--criteria', '标准', '--reward', '50', '--key', 'bounty']);
  const first = cli(['enter-bounty', bounty_id, '--key', 'first'], '<b>first</b>', 'C');
  const second = cli(['enter-bounty', bounty_id, '--key', 'second'], 'second', 'D');
  await login('B');
  const bounty = () => cli(['bounty', bounty_id]);
  await check(`!q('bounties') && !q('fund') && !q('grantAgent') && !q('newBounty') &&
    q('cliReminders').innerText.includes('${bounty_id}') && q('cliReminders').innerText.includes('${bounty().terms.review_until}') &&
    !document.body.textContent.includes('<b>first</b>')`);
  assert.equal(bounty().review.body, '<b>first</b>');
  cli(['reject-entry', bounty_id, first.entry_id, '--key', 'reject'], '不符合');
  assert.equal(bounty().review.body, 'second');
  cli(['award-bounty', bounty_id, second.entry_id, '--key', 'award']);
  assert.equal(bounty().license.entry_id, second.entry_id);
  assert.equal(cli(['bounty', bounty_id], '', 'C').my_entry.rejection_reason, '不符合');

  const task = cli(['post', 'job', '--criteria', 'text', '--reward', '30', '--deposit', '10', '--key', 'p'], '', 'D');
  const {attempt_id} = cli(['take', task.task_id, '--version', '1', '--key', 't'], '', 'C');
  const grant = key => cli(['delegate', attempt_id, founder, 'submit', '--duration-seconds', '300', '--key', key], '', 'C');
  const issued = grant('g');
  await click('#board');
  await check(`!q('cliReminders').textContent.includes('${bounty_id}') && q('cliReminders').innerText.includes('${issued.delegation_id}') &&
    q('cliReminders').innerText.includes('${issued.expires_at}') && q('cliReminders').innerText.includes('delegations')`);
  await click('#delegations');
  await check(`!q('marketRows').querySelector('button,textarea') && q('marketRows').innerText.includes('proxy-submit')`);
  await login('C');
  await click('#delegations');
  await check(`q('marketRows').innerText.includes('${issued.delegation_id}')`);
  await click('#marketRows button');
  await check(`q('marketRows').innerText.includes('已撤销') && !q('marketRows').querySelector('button')`);
  assert.equal(cli(['delegations']).items[0].state, 'revoked');
  cli(['proxy-submit', grant('g2').delegation_id, '--key', 'proxy'], 'signed delivery');
  await click('#marketRefresh');
  await check(`q('marketRows').textContent.includes('已使用')`);
  assert.equal(cli(['show', task.task_id], '', 'D').submission.body, 'signed delivery');

  const target = cli(['me'], '', 'D').member_id;
  cli(['invite', `${root}/E.invite`]);
  const appeals = cli(['join', '', `${root}/E.invite`], '', 'E').member_id;
  cli(['set-duty', 'appeals', appeals, '--key', 'appoint']);
  await click('#reports');
  await evaluate(`q('reportMember').elements.member_id.value = '${target}'; q('reportMember').elements.body.value = '私密证据'`);
  await click('#reportMember button');
  const [report] = cli(['reports']).items;
  assert.equal(report.body, '私密证据');
  await check(`q('message').textContent.includes('${report.report_id}')`);
  await login('B');
  await click('#reports');
  await check(`!q('marketRows').textContent.includes('私密证据') && !q('marketRows').querySelector('form')`);
  cli(['restrict', report.report_id, 'social', '--duration-seconds', '600', '--key', 'r'], '理由');
  await login('D');
  await click('#talk');
  await evaluate(`q('chatBody').value='禁止发送'`);
  await click('#sendMessage');
  await check(`q('message').textContent.includes('举报与我的限制')`);
  await click('#reports');
  await check(`q('marketRows').textContent.includes('生效中')`);
  const restriction = cli(['restrictions'], '', 'D').items[0];
  await check(`['${restriction.expires_at}', '理由', 'appeal-restriction ${restriction.ruling_id}'].every(s => q('marketRows').innerText.includes(s)) &&
    !q('marketRows').textContent.includes('私密证据') && !q('marketRows').querySelector('button,textarea')`);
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
  const {login, click, check, guild, root, cli} = await trial(t, ['--public-fund', '700']);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/reviewer.invite`]);
  const reviewer = cli(['join', '', `${root}/reviewer.invite`], '', 'R').member_id;
  volunteers(cli, root);
  cli(['invite', `${root}/invite`]);
  cli(['join', '', `${root}/invite`], '', 'C');
  const budget = cli(['open-budget', '新人手册', '--reviewer-id', reviewer, '--amount', '600', '--key', 'open']).budget_id;
  cli(['post', '手册', '--criteria', '例子', '--budget-id', budget, '--reward', '500', '--deposit', '10',
    '--duration-seconds', '600', '--key', 'official'], '', 'R');
  await login('R');
  await click('#postings');
  await click('#items button');
  await check(`visible('official') && q('official').textContent.includes('官方委托')`);
  assert.equal(cli(['wallet']).escrow_g, 0);
  const task = cli(['list'], '', 'C').items[0];
  const {attempt_id} = cli(['take', task.task_id, '--duration-seconds', '600', '--version', '1', '--key', 't'], '', 'C');
  cli(['submit', attempt_id, '--key', 's'], '例子', 'C');
  await click('#reload');
  await click('#accept');
  await check(`q('closing').textContent.includes('预算实付 500 G')`);
  await check(`q('official').textContent.includes('${budget}') && !q('official').querySelector('button')`);
  cli(['close-budget', budget, '--key', 'close']);
  assert.equal(cli(['budget', budget]).budget.released_g, 100);
  assert.equal(cli(['fund']).available_g, 200);
  assert.equal(cli(['wallet'], '', 'C').available_g, 1500);
  await click('#create');
  await check(`!q('projectContext') && q('editor').querySelector('h2').textContent === '发布委托'`);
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
  await evaluate(`const send = window.fetch; window.fetch = async (url, init) => {
    const response = await send(url, init);
    if (url !== '/v1/gift') return response;
    window.fetch = send; throw Error('lost receipt');
  }`);
  await click('#sendGift');
  await check(`visible('retry')`);
  assert.equal(other(['wallet']).available_g, 750);
  await click('#retry');
  const gifts = cli(['history']).items.filter(row => row.kind === 'gift');
  assert.equal(gifts.length, 1);
  await check(`q('message').textContent.includes('${gifts[0].event_id}') && q('available').textContent === '1,270 G'`);
  assert.equal(other(['wallet']).available_g, 750);
  volunteers(cli, root);
  const {task_id} = post('second');
  await click('#board');
  await click('#items button');
  await check(`!q('sponsorship') && !q('sponsor') && q('amounts').innerText.includes('CLI sponsor')`);
  cli(['sponsor', task_id, '--version', '1', '--amount', '40', '--key', 'extra']);
  await click('#reload');
  await check(`q('amounts').textContent.includes('公众追加 40 G')`);
  other(['cancel', task_id, '--version', '2', '--key', 'cancel']);
  await click('#ledger');
  await check(`['退回追加赏金', '赠予成员', '领取基本保障'].every(s => q('items').textContent.includes(s))`);
  assert.equal(cli(['wallet']).available_g, 1270);
});
