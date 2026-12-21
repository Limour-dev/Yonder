import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Web: agree to automatic referral, check the review window and retry a lost payment receipt', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  await login('A');
  await click('#create');
  await click('#timing summary');
  await check(`q('timing').open`);
  await click('#communicationOptions summary');
  await evaluate(`const f = q('post').elements;
    f.title.value = '校对'; f.criteria.value = '简短文本'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.contact_method.value = '公会私聊'; f.collaboration_window.value = '12:00 UTC';
    f.expected_duration.value = '约五分钟'; f.response_expectation.value = '尽快';
    f.offline_plan.value = '<b>改为留言</b>';
    f.duration_seconds.value = 600; f.review_seconds.value = 300`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('提交后 300 秒内')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('沉默不付款') && !q('agreeTerms').checked`);
  await check(`visible('communication') && !q('communicationNotes').querySelector('b') &&
    ['公会私聊', '12:00 UTC', '约五分钟', '尽快', '<b>改为留言</b>', '仅供协商'].every(s => q('communication').textContent.includes(s))`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '已校对'`);
  await click('#submit button');
  const review = cli(['reviews'], '', 'A').items[0];
  assert.equal(review.review_expired, false);
  await check(`q('reviewWindow').textContent.includes('${review.review_until}') && !q('dispute').hidden && !q('claimPayment')`);
  await login('B');
  await check(`q('claimReminders').textContent.includes('我已提交 · 等待核验')`);
  await click('#myJobs');
  await click('#deliveries');
  await check(`q('items').textContent.includes('未验收到期自动立案')`);
  await login('A');
  await check(`q('claimReminders').textContent.includes('${review.review_until}') && !q('square').textContent.includes('已校对')`);
  await click('#claimReminders button');
  await check(`visible('reviewWindow') && q('body').textContent === '已校对' && visible('accept')`);
  await evaluate(`const realFetch = window.fetch; window.fetch = async (...args) => {
    if (args[0] === '/v1/challenge') return realFetch(...args);
    await realFetch(...args); window.fetch = realFetch; throw Error('lost receipt');
  }`);
  await click('#accept');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('accept').hidden && q('available').textContent === '500 G'`);
  await check(`visible('myJobs') && visible('library')`);
  const event = cli(['outcomes'], '', 'A').items[0].closing_event_id;
  await check(`q('message').textContent.includes('${event}')`);
  await check(`q('closing').innerText.includes('手动验收') && q('closing').innerText.includes('结案事件 ${event}') &&
    q('closing').innerText.includes('本人实付 500 G')`);
  assert.equal(cli(['wallet']).available_g, 1500);
  await click('#board');
  await check(`q('claimReminders').hidden`);

  // While the publisher is reading the reminder, the worker freezes payment.
  const options = ['--duration-seconds', '600', '--review-seconds', '300'];
  const task = cli(['post', '第二单', '--criteria', '说明', '--reward', '100', '--deposit', '10',
    ...options, '--key', 'second'], '', 'A').task_id;
  const attempt = cli(['take', task, '--version', '1', ...options, '--key', 'second']).attempt_id;
  cli(['submit', attempt, '--key', 'second'], '第二份交付');
  await login('A');
  await check(`q('claimReminders').textContent.includes('请在截止前核验')`);
  cli(['dispute', attempt, '--key', 'freeze'], '需进一步核对');
  await click('#claimReminders button');
  await check(`q('state').textContent === '异议中' && q('accept').hidden && !q('claimPayment') &&
    q('reviewWindow').hidden && !q('reviewWindow').textContent`);
  await check(`q('communication').hidden && !q('communicationNotes').textContent`);
  await click('#board');
  await check(`q('claimReminders').hidden && q('reviews').textContent.includes('（1）')`);
});

test('Delivery conflicts: recheck the same attempt after a competing acceptance or objection', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const options = ['--duration-seconds', '600', '--review-seconds', '300'];
  function deliver(key) {
    const task = cli(['post', key, '--criteria', '校对', '--reward', '100', '--deposit', '10',
      ...options, '--key', key], '', 'A').task_id;
    const attempt = cli(['take', task, '--version', '1', ...options, '--key', key]).attempt_id;
    cli(['submit', attempt, '--key', key], '校对结果');
    return attempt;
  }
  const paid = deliver('first');
  const frozen = deliver('second');
  await login('A');
  await click('#claimReminders button');
  await check(`visible('accept') && q('submittedAt').textContent.includes('${paid}')`);
  const event = cli(['accept', paid, '--key', 'collect'], '', 'A').event_id;
  await evaluate(`q('dispute').elements.body.value = '待核对'`);
  await click('#submitDispute');
  await check(`visible('staleReview') && q('staleReview').textContent.includes('状态已变化') &&
    q('accept').disabled && q('submitDispute').disabled && q('reviewWindow').hidden && q('retry').hidden`);
  await evaluate(`window.confirm = () => false`);
  await click('#reload');
  await check(`q('dispute').elements.body.value === '待核对' && visible('staleReview')`);
  await evaluate(`window.confirm = () => true`);
  await click('#reload');
  await check(`q('staleReview').hidden && q('accept').hidden && q('dispute').hidden && q('reviewWindow').hidden &&
    q('closing').innerText.includes('手动验收') && q('closing').innerText.includes('结案事件 ${event}') &&
    q('closing').innerText.includes('本人实付 100 G') && q('closing').innerText.includes('接单者实收赏金 100 G')`);
  await click('#closing button');
  await check(`q('closing').innerText.includes('支付赏金 · 100 G') && !q('closing').innerText.includes('退还押金')`);

  await login('A');
  await click('#claimReminders button');
  await check(`visible('accept') && q('submittedAt').textContent.includes('${frozen}')`);
  await evaluate(`const normal = window.fetch; window.failShow = () => {
    window.fetch = (url, init) => {
      if (url !== '/v1/show') return normal(url, init);
      window.fetch = normal;
      throw Error('offline');
    };
  }; failShow()`);
  await click('#reload');
  await check(`visible('staleReview') && q('reviewWindow').hidden && q('accept').disabled && !q('submitDispute').disabled`);
  await click('#reload');
  await check(`q('staleReview').hidden && !q('accept').disabled && visible('reviewWindow')`);
  cli(['dispute', frozen, '--key', 'freeze'], '请补充说明');
  await click('#accept');
  await check(`q('accept').disabled && q('submitDispute').disabled && q('retry').hidden`);
  await evaluate(`failShow()`);
  await click('#reload');
  await check(`q('accept').disabled && q('submitDispute').disabled && q('staleReview').innerText.includes('状态已变化')`);
  await click('#reload');
  await check(`q('state').innerText === '异议中' && q('staleReview').hidden && q('accept').hidden &&
    q('caseDetails').innerText.includes('请补充说明')`);
  assert.equal(cli(['wallet']).escrow_g, 10);
  assert.equal(cli(['outcomes'], '', 'A').total, 1);
});

test('Worker profile: return to the same review despite a newer delivery, dispute or retake', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  const publisher = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['invite', `${root}/B.invite`], '', 'A');
  const worker = cli(['join', 'B', `${root}/B.invite`]).member_id;
  const terms = ['--duration-seconds', '600'];
  function startJob(key) {
    const {task_id} = cli(['post', '校对', '--criteria', '检查', '--reward', '50', '--deposit', '5',
      ...terms, '--key', key], '', 'A');
    return cli(['take', task_id, '--version', '1', ...terms, '--key', key]);
  }
  const first = startJob('first');
  cli(['submit', first.attempt_id, '--key', 'first'], '第一份交付');
  await login('A');
  await click('#reviews');
  await click('#items button');
  await click('#workerProfile');
  const second = startJob('second');
  cli(['submit', second.attempt_id, '--key', 'second'], '第二份交付');
  cli(['dispute', first.attempt_id, '--key', 'freeze'], '需复核');
  assert.equal(cli(['reviews'], '', 'A').items[0].attempt_id, second.attempt_id);
  await check(`q('people').textContent.includes('未发布公开档案') && q('people').textContent.includes('${first.attempt_id}') &&
    !q('people').textContent.includes('第一份交付')`);
  await click('#people .returnTask');
  await check(`!q('detail').hidden && q('taskId').textContent.includes('${first.attempt_id}') &&
    q('body').textContent === '第一份交付' && q('state').textContent === '异议中' && q('accept').hidden`);

  // Even the same worker and task ID do not authorize switching attempts.
  cli(['publish-profile', '--key', 'bio'], '校稿');
  const third = startJob('third');
  await click('#postings');
  await click('#items button');
  await click('#workerProfile');
  cli(['abandon', third.attempt_id, '--key', 'stop'], '本轮结束');
  const current = cli(['take', third.task_id, '--version', '2', ...terms, '--key', 'retake']);
  await click('#people .returnTask');
  await check(`!q('community').hidden && q('detail').hidden && q('message').textContent.includes('尝试已变化')`);
  await click('#people .row button');
  await check(`q('recipient').value === '${worker}' && q('recipient').readOnly && !q('chatBody').value &&
    q('contactContext').textContent.includes('${third.attempt_id}')`);
  await click('#contactContext button');
  await check(`!q('conversations').hidden && q('message').textContent.includes('尝试已变化')`);
  await click('#directory');
  await check(`!q('people').querySelector('.returnTask') && !q('people').textContent.includes('${third.attempt_id}')`);
  assert.equal(cli(['inbox'], '', 'A').items.length, 0);
  assert.equal(cli(['outcomes'], '', 'A').total, 0);

  // B mislabels a correction after retaking the same job. Never switch A's review to the old attempt.
  cli(['submit', current.attempt_id, '--key', 'revised'], '第二轮交付');
  const correction = cli(['dm', publisher, '--attempt-id', third.attempt_id, '--key', 'wrong'], '更正：第三页');
  // Opening or refreshing a delivery must not fetch mail.
  await evaluate(`window.mailReads = [];
    const fetchMail = window.fetch;
    window.fetch = (url, init) => {
      if (url === '/v1/message' || url === '/v1/messages' || url === '/v1/unread') mailReads.push([url, JSON.parse(init.body)]);
      return fetchMail(url, init);
    }`);
  await click('#reviews');
  await click('#items button');
  await click('#reload');
  await check(`!mailReads.length && visible('accept') && q('body').textContent === '第二轮交付'`);
  await click('#contactParty');
  await check(`mailReads[0][1].member_id === '${worker}' && !mailReads[0][1].attempt_id &&
    q('contactContext').textContent.includes('${current.attempt_id}') && q('messages').innerText.includes('更正：第三页') &&
    !q('dmDirectory') && !q('tagAttempt') && q('ack').hidden`);
  await click('#messages .reply');
  await evaluate(`q('chatBody').value = '请确认版本'`);
  await click('#latest');
  await check(`q('chatBody').value === '请确认版本' && q('replyLabel').textContent.includes('${correction.message_id}')`);
  await click('#sendMessage');
  const answer = cli(['messages', '--with', publisher]).items[0];
  assert.equal(answer.reply_to_id, correction.message_id);
  assert.equal(answer.body, '请确认版本');
  assert.ok(!answer.attempt_id);
  assert.equal(cli(['inbox'], '', 'A').total_unread, 1);
  await click('#loadUnread');
  await check(`visible('ack') && q('messages').innerText.includes('更正：第三页')`);
  await click('#ack');
  assert.equal(cli(['inbox'], '', 'A').total_unread, 0);
  cli(['dispute', current.attempt_id, '--key', 'new-dispute'], '需复核');
  await click('#contactContext button');
  await check(`visible('detail') && q('submittedAt').innerText.includes('${current.attempt_id}') &&
    q('body').innerText === '第二轮交付' && !q('detail').textContent.includes('更正：第三页') &&
    q('state').innerText === '异议中' && q('accept').hidden`);
  assert.equal(cli(['outcomes'], '', 'A').total, 0);
});

test('Delivery drafts: keep each job separate, discard on retake or submission elsewhere', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const terms = ['--duration-seconds', '600'];
  function startJob(key) {
    const {task_id} = cli(['post', '查词', '--criteria', '核对', '--reward', '10', '--deposit', '5',
      ...terms, '--key', key], '', 'A');
    return cli(['take', task_id, '--version', '1', ...terms, '--key', key]);
  }
  const first = startJob('one');
  const second = startJob('two');
  await login('B');
  await evaluate(`const send = window.fetch;
    window.sentDraft = false;
    window.fetch = (url, init) => {
      if (/草稿|只给旧尝试/.test(init.body)) window.sentDraft = true;
      return send(url, init);
    }`);
  async function work(job, draft) {
    await click('#work');
    await click(`[data-work="${job.task_id}"] button`);
    await check(`q('taskId').textContent.includes('${job.attempt_id}') && !q('submit').hidden &&
      q('submit').elements.body.value === '${draft}'`);
  }
  await work(first, '');
  await evaluate(`q('submit').elements.body.value = '第一份草稿'`);
  await work(second, '');
  await evaluate(`q('submit').elements.body.value = '第二份草稿'`);
  await work(first, '第一份草稿');
  await evaluate(`q('submit').elements.body.value = ''`);
  await work(second, '第二份草稿');
  await work(first, '');
  await evaluate(`q('submit').elements.body.value = '只给旧尝试'`);
  await work(second, '第二份草稿');
  cli(['abandon', first.attempt_id, '--key', 'stop'], '另端放弃');
  const again = cli(['take', first.task_id, '--version', '2', ...terms, '--key', 'again']);
  await work(again, '');
  cli(['submit', second.attempt_id, '--key', 'done'], '另端正式交付');
  await click('#deliveries');
  await click('#items button');
  await check(`q('submit').hidden && !q('submit').elements.body.value && q('body').textContent === '另端正式交付'`);
  await check(`!window.sentDraft`);
});
