import {test} from 'node:test';
import {trial} from './trial.mjs';

test('A resident can discover, discuss and close a notice without a contract', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await check(`q('heading').textContent === '告示板'`);
  await click('#create');
  await evaluate(`q('postIssue').elements.title.value = 'Index'; q('postIssue').elements.body.value = 'Which approach?'`);
  await click('#postIssue button');
  await check(`q('detail').textContent.includes('Which approach?')`);
  await evaluate(`q('detail').querySelector('textarea').value = 'Testing both'`);
  await click('#detail textarea + button');
  await check(`q('detail').textContent.includes('Testing both')`);
  await click('#detail pre + button');
  await check(`q('detail').textContent.includes('重新打开')`);
  await click('#board');
  await check(`q('items').textContent.includes('还没有开放的事项')`);
  await click('#closed');
  await check(`q('items').textContent.includes('Index')`);
  await check(`q('items').textContent.includes('最近讨论') && !q('items').textContent.includes('有相关承诺')`);
});

test('Open a cited notice beside a letter without interpreting local codes in prose', async t => {
  const {cli, guild, login, click, check, evaluate, skillClient} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const skill = skillClient('A');
  const [issue] = skill(['post-issue', 'Index'], 'Compare two methods').match(/⟬I\d+⟭/);
  skill(['chat', '--ref', issue], `See ${issue}, not @I999.`);
  await login('A');
  await click('#talk');
  await check(`q('messages').textContent.includes('附引 · 事项')`);
  await click('#messages .chatLine > button.quiet:not(.reply)');
  await check(`q('messages').querySelector('aside pre')?.textContent === 'Compare two methods'`);
  await check(`q('messages').textContent.includes('@I999')`);
  await click('#messages .objectRef');
  await check(`document.querySelector('dialog pre')?.textContent === 'Compare two methods'`);
  await click('dialog button');
  await evaluate(`q('mentionKind').value = 'I'; q('mentionId').value = document.querySelector('#messages .objectRef').title.slice(-17, -1)`);
  await click('#compose summary');
  await click('#mentionInsert');
  await click('#sendMessage');
  await check(`document.querySelectorAll('#messages .objectRef').length === 2`);
});

test('A published reservation form can be filled without authorizing a transfer', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t, ['--ubi-limit', '700', '--gift-threshold', '800']);
  const alice = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['invite', `${root}/invite`], '', 'A');
  const bob = cli(['join', 'B', `${root}/invite`]).member_id;
  const work = cli(['make-promise', 'Compare two indexes']).promise_id;
  cli(['create-clause', 'Grant', 'Check {item}', '--reviewer', alice, '--duration-seconds', '600']);
  await login('A');
  await click('#clauses');
  await click('#items article button');
  await evaluate(`q('detail').querySelector('textarea').value = 'timings'; q('detail').querySelector('input').value = '25'`);
  await click('#detail label + button');
  await check(`q('detail').textContent.includes('Check timings') && q('detail').textContent.includes('600')`);
  await evaluate(`q('detail').querySelector('div input').value = '${work}'`);
  await click('#detail div label + button');
  await check(`q('detail').textContent.includes('${bob}') && q('detail').textContent.includes('Compare two indexes')`);
  if (cli(['wallet'], '', 'A').available_g !== 1000) throw Error('preview moved money');
  await click('#detail button:last-child');
  await check(`q('items').textContent.includes('Check timings')`);
  if (cli(['wallet'], '', 'A').available_g !== 975) throw Error('reservation missing');
});

test('Read an immutable delivery before approving one specific reservation', async t => {
  const {cli, guild, root, login, click, check} = await trial(t, ['--ubi-limit', '700', '--gift-threshold', '800']);
  const alice = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['invite', `${root}/invite`], '', 'A');
  const bob = cli(['join', 'B', `${root}/invite`]).member_id;
  const work = cli(['make-promise', 'Compare indexes']).promise_id;
  cli(['back-promise', work, bob, 'Check timings', '--amount', '25', '--duration-seconds', '600', '--reviewer', alice], '', 'A');
  cli(['fulfil-promise', work], 'Timing report');
  await login('A');
  await click('#myJobs');
  await click('#review');
  await check(`q('items').textContent.includes('Check timings')`);
  await click('#items article button');
  await check(`q('detail').textContent.includes('Timing report') && q('detail').textContent.includes('Compare indexes')`);
  await click('#detail button:last-child');
  await check(`q('detail').textContent.includes('已付款')`);
  if (cli(['wallet']).available_g !== 1025) throw Error('payment not received');
});
