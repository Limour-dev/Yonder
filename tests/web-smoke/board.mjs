import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Board: search live contracts, page through ties and clear filters', async t => {
  const {login, click, check, evaluate, guild, root, cli} = await trial(t);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/C.invite`]);
  cli(['join', '', `${root}/C.invite`], '', 'C');
  for (let i = 0; i < 22; i++) {
    cli(['post', `稿件 ${i}`, '--criteria', i === 21 ? '其他' : '校对地名 <b>港口</b>', '--reward', i ? '5' : '9',
      ...(i ? [] : ['--tag', '绘图', '--tag', 'GIS', '--language', 'zh-Hans']),
      '--deposit', '3', '--key', String(i)], '', 'C');
  }
  await login('B');
  const first = `q('items').querySelector('strong').textContent`;
  await check(`${first} === '稿件 21'`);
  await click('#boardOptions summary');
  await evaluate(`const f = q('findTasks').elements;
    f.keyword.value = '地名'; f.sort.value = 'reward'; f.min_reward_g.value = 5; f.max_deposit_g.value = 3`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 20 && !q('more').hidden`);
  await click('#more');
  await check(`q('items').childElementCount === 21 && q('more').hidden && !q('items').textContent.includes('稿件 21')`);
  await click('#refresh');
  await check(`${first} === '稿件 0' && f.keyword.value === '地名' && !q('more').hidden`);
  await evaluate(`f.min_reward_g.value = 6`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 1 && q('items').textContent.includes('GIS')`);
  await evaluate(`f.max_deposit_g.value = 2`);
  await click('#findTasks button');
  await check(`q('items').textContent.includes('清空筛选') && q('more').hidden`);
  await click('#clearBoard');
  await check(`${first} === '稿件 21' && !f.keyword.value && !f.sort.value && !f.sample && !f.tags`);
  await click('#myJobs');
  await click('#postings');
  await check(`!visible('boardOptions')`);
});

test('Narrow lobby: directed reminders keep CLI preferences separate and lead to the earliest work', async t => {
  const {login, click, check, viewport, guild, root, cli} = await trial(t);
  cli(['join', '发单者', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', '接单者', `${root}/B.invite`]);
  const member = cli(['me']).member_id;
  const target = ['--target-member-id', member];
  let sequence = 0;
  function post(title, ...extra) {
    return cli(['post', title, '--criteria', '核对', '--reward', '5', '--deposit', '1', ...extra, '--key', `post-${++sequence}`], '', 'A');
  }
  post('指定', ...target);
  post('先到', ...target, '--priority-seconds', '600');
  post('后到', ...target, '--priority-seconds', '900');
  post('翻译', '--tag', '翻译');
  post('绘图');
  cli(['set-preferences', '--tag', '翻译', '--ack-storage', '--key', 'prefs']);
  cli(['subscribe', '绘图', '--key', 'watch']);
  const alerts = cli(['opportunities']);
  assert.equal(alerts.new_total, 5);
  await viewport(360);
  await login('B');
  const fits = `document.documentElement.scrollWidth <= innerWidth && innerWidth === 360`;
  await check(`${fits} && visible('chatter') && !q('switchMode') && !q('subscriptions') && !q('situation')`);
  await check(`Array.from(document.querySelectorAll('nav > button'), b => b.id).join() === 'board,talk,library,myJobs,create'`);
  await check(`visible('library') && q('target').textContent.includes('1 条新提醒') && q('priority').textContent.includes('2 条新提醒') &&
    q('priorityDeadline').textContent.includes('${alerts.earliest_priority_until}')`);
  await click('#personal');
  await check(`${fits} && visible('logout') && !visible('invite') && visible('editBio') && visible('ledger')`);
  await click('#myJobs');
  await check(`${fits} && visible('reviews') && visible('work') && visible('attempts') && !visible('ledger')`);
  await click('#priority');
  await check(`${fits} && q('items').childElementCount === 2 && q('items').textContent.includes('你优先至 ${alerts.earliest_priority_until}')`);
  await click('#refresh');
  await check(`q('items').childElementCount === 2 && !q('items').textContent.includes('翻译')`);
  await click('#board');
  await click('#target');
  await check(`q('items').childElementCount === 1 && q('items').querySelectorAll('button').length === 1`);
  await click('#items button');
  await check(`visible('take') && q('terms').textContent.includes('仅指定成员')`);
  assert.deepEqual(cli(['opportunities']), alerts);
  for (const duration of ['600', '900']) {
    const terms = ['--duration-seconds', duration];
    const job = post(`工期${duration}`, ...terms);
    cli(['take', job.task_id, '--version', '1', ...terms, '--key', duration]);
  }
  const first = cli(['work']).items[0];
  await click('#board');
  await check(`${fits} && q('workReminder').textContent.includes('最近截止 ${first.deadline_at}')`);
  await click('#workReminder button');
  await check(`visible('submit') && q('taskId').textContent.includes('${first.attempt_id}')`);
  await click('#library');
  await check(`${fits} && visible('books')`);
});
