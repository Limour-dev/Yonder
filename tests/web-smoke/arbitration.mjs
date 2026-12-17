import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial, until} from './trial.mjs';

test('Arbitration: Web consent, scoped evidence, independent Web and CLI votes and award', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const ids = ['B', 'C', 'D', 'E'].map(who => {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    return cli(['join', who, `${root}/${who}.invite`], '', who).member_id;
  });
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验出处'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.juror_ids.value = '${ids.slice(1).join(' ')}'`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('两票退款同额')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('${ids[3]}')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '待核验的交付'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '发布者失联'`);
  await click('#dispute button');
  await check(`visible('arbitrate')`);
  await click('#arbitrate');
  await check(`!visible('arbitrate') && q('caseDetails').textContent.includes('等待裁决')`);
  await login('C');
  await check(`q('quickLinks').textContent.includes('待我仲裁（1）')`);
  await click('#jury');
  await click('#items button');
  await check(`visible('vote') && !visible('propose') && q('body').textContent === '待核验的交付' &&
    q('caseDetails').textContent.includes('发布者失联')`);
  await evaluate(`q('vote').elements.body.value = '<b>已完成</b>'; q('vote').elements.refund.value = 0`);
  await click('#vote button');
  await check(`q('message').textContent.includes('已投票') && !q('body').textContent && !visible('vote')`);
  const [job] = cli(['jury'], '', 'D').items;
  const receipt = cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '0', '--key', 'v'], '核对无误', 'D');
  assert.equal(receipt.state, 'completed');
  assert.equal(cli(['jury'], '', 'E').items.length, 0);
  await login('A');
  await click('#archive');
  await click('.card');
  await check(`q('closing').textContent.includes('仲裁结案') && q('caseDetails').textContent.includes('<b>已完成</b>') &&
    !q('caseDetails').querySelector('b') && !visible('settle')`);
});

test('Dispute fallback: personal funding returns to the publisher without a vote', async t => {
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
  await check(`q('terms').textContent.includes('异议受理后 2 秒')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '交付'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '发布者失联'`);
  await click('#dispute button');
  await check(`q('caseDetails').textContent.includes('当前自动结算时间') && !visible('arbitrate')`);
  await until(() => cli(['outcomes'], '', 'A').counts.fallback === 1);
  await login('A');
  await click('#archive');
  await click('.card');
  await check(`q('closing').textContent.includes('到期兜底') && !visible('propose')`);
  await check(`q('closing').textContent.includes('退款 500 G')`);
  assert.equal(cli(['wallet'], '', 'A').available_g, 1000);
  assert.equal(cli(['wallet'], '', 'B').available_g, 1000);
  assert.equal(cli(['fund'], '', 'A').available_g, 0);
});

test('Arbitration: pre-agreed reserve, recusal and appeal to an independent Web panel', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const ids = {};
  for (const who of 'BCDEFGHI') {
    cli(['invite', `${root}/${who}.invite`], '', 'A');
    ids[who] = cli(['join', who, `${root}/${who}.invite`], '', who).member_id;
  }
  await login('A');
  await click('#create');
  await click('#timing summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '核验初裁'; f.criteria.value = '附出处'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.juror_ids.value = '${ids.C} ${ids.D} ${ids.E}';
    f.reserve_ids.value = '${ids.F}'; f.replacement_seconds.value = 120;
    f.fallback_seconds.value = 300;
    f.appeal_juror_ids.value = '${ids.G} ${ids.H} ${ids.I}'; f.appeal_seconds.value = 120`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('申诉一次')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('${ids.F}') && q('terms').textContent.includes('${ids.I}') && q('terms').textContent.includes('初赏退回发布者')`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '附录中列出来源'`);
  await click('#submit button');
  await evaluate(`q('dispute').elements.body.value = '未确认出处'`);
  await click('#dispute button');
  await click('#arbitrate');
  await check(`q('caseDetails').textContent.includes('下一候补')`);
  await login('C');
  await click('#jury');
  await click('#items button');
  await click('#caseDetails button');
  await check(`!visible('vote') && !q('body').textContent`);
  const [job] = cli(['jury'], '', 'F').items;
  for (const who of ['F', 'D']) {
    cli(['vote', job.attempt_id, '--case-id', job.case_id, '--publisher-refund', '500', '--key', 'v'], '初审意见', who);
  }
  await login('B');
  await click('#court');
  await click('.card');
  await check(`visible('appeal') && q('caseDetails').textContent.includes('申诉期内')`);
  await evaluate(`q('appeal').elements.body.value = '<b>请复核附录</b>'`);
  await click('#appeal button');
  await check(`!visible('appeal') && q('caseDetails').textContent.includes('申诉复审')`);
  await login('G');
  await click('#jury');
  await click('#items button');
  await check(`visible('vote') && !visible('appeal') && q('caseDetails').textContent.includes('<b>请复核附录</b>') &&
    !q('caseDetails').querySelector('b') && !q('caseDetails').textContent.includes('初审意见')`);
  await evaluate(`q('vote').elements.body.value = '出处齐全'; q('vote').elements.refund.value = 0`);
  await click('#vote button');
  await check(`!visible('vote')`);
  const [review] = cli(['jury'], '', 'H').items;
  assert.notEqual(review.case_id, job.case_id);
  cli(['vote', job.attempt_id, '--case-id', review.case_id, '--publisher-refund', '0', '--key', 'v'], '符合条件', 'H');
  await login('A');
  await click('#archive');
  await click('.card');
  await check(`q('closing').textContent.includes('仲裁结案') && q('caseDetails').textContent.includes('初审意见') &&
    q('caseDetails').textContent.includes('出处齐全') && !visible('appeal')`);
});
