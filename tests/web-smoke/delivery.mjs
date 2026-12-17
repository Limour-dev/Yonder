import {test} from 'node:test';
import assert from 'node:assert/strict';
import {setTimeout as wait} from 'node:timers/promises';
import {trial} from './trial.mjs';

test('Web: agree to worker claims, check the review window and retry a lost payment receipt', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  await login('A');
  await click('#create');
  await click('#timing summary');
  await check(`q('timing').open && !visible('switchMode')`);
  await evaluate(`const f = q('post').elements;
    f.title.value = '校对'; f.criteria.value = '简短文本'; f.reward_g.value = 500; f.deposit_g.value = 100;
    f.duration_seconds.value = 600; f.review_seconds.value = 1`);
  await click('#post button:last-child');
  await check(`q('terms').textContent.includes('提交满 1 秒起')`);
  await login('B');
  await click('.card');
  await check(`q('terms').textContent.includes('无需发布者确认') && !q('agreeTerms').checked`);
  await click('#agreeTerms');
  await click('#take');
  await evaluate(`q('submit').elements.body.value = '已校对'`);
  await click('#submit button');
  const review = cli(['reviews'], '', 'A').items[0];
  assert.equal(review.can_claim_payment, false);
  await check(`q('reviewWindow').textContent.includes('${review.claimable_at}') && !q('dispute').hidden`);
  await wait(1050);
  await login('A');
  await check(`q('claimReminders').textContent.includes('接单者现在可自行领款，查询时尚未付款') &&
    q('claimReminders').textContent.includes('${review.claimable_at}') && !q('square').textContent.includes('已校对')`);
  await click('#claimReminders button');
  await check(`visible('reviewWindow') && q('reviewWindow').textContent.includes('查询时接单者已可自行领款，尚未付款') && q('body').textContent === '已校对' &&
    !q('dispute').hidden && !q('accept').hidden && q('claimPayment').hidden`);
  await login('B');
  await check(`q('claimReminders').textContent.includes('我已提交 · 现在可领款')`);
  await check(`visible('claimReminders') && !visible('chatter') && !visible('switchMode')`);
  await click('#myJobs');
  await click('#deliveries');
  await check(`q('items').textContent.includes('查询时已可领款，尚未付款')`);
  await click('#board');
  await click('#claimReminders button');
  await check(`!q('claimPayment').hidden && q('accept').hidden`);
  await evaluate(`const realFetch = window.fetch; window.fetch = async (...args) => {
    if (args[0] === '/v1/challenge') return realFetch(...args);
    await realFetch(...args); window.fetch = realFetch; throw Error('lost receipt');
  }`);
  await click('#claimPayment');
  await check(`!q('retry').hidden`);
  await click('#retry');
  await check(`q('claimPayment').hidden && q('available').textContent === '1,500 G'`);
  await check(`!visible('switchMode')`);
  const event = cli(['outcomes'], '', 'A').items[0].closing_event_id;
  await check(`q('message').textContent.includes('${event}')`);
  await check(`q('closing').innerText.includes('无异议领款 · 已付款') && q('closing').innerText.includes('结案事件 ${event}') &&
    q('closing').innerText.includes('实收赏金 500 G · 退押 100 G') && !q('closing').textContent.includes('本人实付')`);
  await click('#closing button');
  await check(`q('closing').innerText.includes('收到赏金 · 500 G') && q('closing').innerText.includes('退还押金 · 100 G')`);
  await click('#myJobs');
  await click('#attempts');
  await check(`q('items').textContent.includes('无异议领款')`);
  await click('#board');
  await check(`q('claimReminders').hidden`);

  // While the publisher is reading the reminder, the worker freezes payment.
  const options = ['--duration-seconds', '600', '--review-seconds', '300'];
  const task = cli(['post', '第二单', '--criteria', '说明', '--reward', '100', '--deposit', '10',
    ...options, '--key', 'second'], '', 'A').task_id;
  const attempt = cli(['take', task, '--version', '1', ...options, '--key', 'second']).attempt_id;
  cli(['submit', attempt, '--key', 'second'], '第二份交付');
  await login('A');
  await check(`q('claimReminders').textContent.includes('请在接单者可领款前核验')`);
  cli(['dispute', attempt, '--key', 'freeze'], '需进一步核对');
  await click('#claimReminders button');
  await check(`q('state').textContent === '异议中' && q('accept').hidden && q('claimPayment').hidden &&
    q('reviewWindow').hidden && !q('reviewWindow').textContent`);
  await click('#board');
  await check(`q('claimReminders').hidden && q('reviews').textContent.includes('（1）')`);
});

test('Delivery conflicts: recheck the same attempt after a competing claim or objection', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const options = ['--duration-seconds', '600', '--review-seconds', '1'];
  function deliver(key) {
    const task = cli(['post', key, '--criteria', '校对', '--reward', '100', '--deposit', '10',
      ...options, '--key', key], '', 'A').task_id;
    const attempt = cli(['take', task, '--version', '1', ...options, '--key', key]).attempt_id;
    cli(['submit', attempt, '--key', key], '校对结果');
    return attempt;
  }
  const paid = deliver('first');
  const frozen = deliver('second');
  await wait(1050);
  await login('A');
  await click('#claimReminders button');
  await check(`visible('accept') && q('submittedAt').textContent.includes('${paid}')`);
  const event = cli(['claim-payment', paid, '--key', 'collect']).event_id;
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
    q('closing').innerText.includes('无异议领款 · 已付款') && q('closing').innerText.includes('结案事件 ${event}') &&
    q('closing').innerText.includes('本人实付 100 G') && q('closing').innerText.includes('接单者实收赏金 100 G')`);
  await click('#closing button');
  await check(`q('closing').innerText.includes('支付赏金 · 100 G') && !q('closing').innerText.includes('退还押金')`);

  await login('B');
  await click('#claimReminders button');
  await check(`visible('claimPayment') && q('submittedAt').textContent.includes('${frozen}')`);
  await evaluate(`const normal = window.fetch; window.failShow = () => {
    window.fetch = (url, init) => {
      if (url !== '/v1/show') return normal(url, init);
      window.fetch = normal;
      throw Error('offline');
    };
  }; failShow()`);
  await click('#reload');
  await check(`visible('staleReview') && q('reviewWindow').hidden && q('claimPayment').disabled && !q('submitDispute').disabled`);
  await click('#reload');
  await check(`q('staleReview').hidden && !q('claimPayment').disabled && visible('reviewWindow')`);
  cli(['dispute', frozen, '--key', 'freeze'], '请补充说明', 'A');
  await click('#claimPayment');
  await check(`q('claimPayment').disabled && q('submitDispute').disabled && q('retry').hidden`);
  await evaluate(`failShow()`);
  await click('#reload');
  await check(`q('claimPayment').disabled && q('submitDispute').disabled && q('staleReview').innerText.includes('状态已变化')`);
  await click('#reload');
  await check(`q('state').innerText === '异议中' && q('staleReview').hidden && q('claimPayment').hidden &&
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
  await click('#reviews');
  await click('#items button');
  // Inspect the requests, not just the DOM: never preload other messages and hide them locally.
  await evaluate(`window.mailReads = [];
    const fetchMail = window.fetch;
    window.fetch = (url, init) => {
      if (url === '/v1/message' || url === '/v1/messages' || url === '/v1/unread') mailReads.push([url, JSON.parse(init.body)]);
      return fetchMail(url, init);
    }`);
  await click('#dmSince');
  await check(`mailReads.length === 1 && mailReads[0][0] === '/v1/messages' && mailReads[0][1].headers_only === true &&
    mailReads[0][1].since_attempt_id === '${current.attempt_id}' && !mailReads[0][1].member_id &&
    q('dmDirectory').innerText.includes('其他轮次 ${third.attempt_id}') &&
    !q('dmDirectory').textContent.includes('更正')`);
  await click('#dmDirectory .chatLine button');
  await check(`mailReads.length === 2 && mailReads[1][0] === '/v1/message' &&
    mailReads[1][1].since_attempt_id === '${current.attempt_id}' && !mailReads[1][1].room_id &&
    mailReads[1][1].message_id === '${correction.message_id}' &&
    q('dmDirectory').innerText.includes('更正：第三页') && q('body').textContent === '第二轮交付'`);
  await click('#dmDirectory .compareDelivery');
  await check(`visible('dmComparison') && q('dmComparison').innerText.includes('其他轮次 ${third.attempt_id}') &&
    q('dmComparison').innerText.includes('${correction.message_id}') && q('dmComparison').innerText.includes('更正：第三页') &&
    q('submittedAt').innerText.includes('${current.attempt_id}') && q('body').textContent === '第二轮交付' &&
    q('dmDirectory').hidden && !q('dmDirectory').childElementCount && mailReads.length === 2`);
  await click('#reload');
  await check(`!q('dmComparison') && q('dmDirectory').hidden && !q('dmDirectory').childElementCount && mailReads.length === 2`);
  await evaluate(`mailReads.length = 0`);
  await click('#workerProfile');
  await click('#people .row button');
  await check(`mailReads.length === 1 && mailReads[0][0] === '/v1/messages' &&
    mailReads[0][1].attempt_id === '${current.attempt_id}' && q('latest').innerText === '查看全部历史'`);
  await check(`q('labelCounts').innerText.includes('本轮 0，其他轮次 1，未标注 0') &&
    !q('messages').textContent.includes('更正') && q('ack').hidden`);
  await click('#latest');
  await check(`q('messages').innerText.includes('标注的是其他轮次') && q('messages').innerText.includes('更正：第三页') &&
    q('messages').textContent.includes('${third.attempt_id}') && q('contactContext').textContent.includes('${current.attempt_id}')`);
  await click('#loadUnread');
  await check(`q('messages').innerText.includes('标注的是其他轮次') && !q('ack').hidden`);
  await click('#contactContext button');
  await check(`q('body').textContent === '第二轮交付' && q('taskId').textContent.includes('${current.attempt_id}')`);
  assert.equal(cli(['inbox'], '', 'A').total_unread, 1);

  // The CLI acknowledges the correction. A can still recover it without marking the new message.
  const {room, items} = cli(['messages', '--with', worker], '', 'A');
  cli(['read-chat', room.room_id, items[0].message_id, '--key', 'elsewhere'], '', 'A');
  cli(['send', room.room_id, '--attempt-id', current.attempt_id, '--reply-to', items[0].message_id,
    '--key', 'current'], '本轮见第二页');
  await click('#contactParty');
  await check(`q('labelCounts').innerText.includes('本轮 1，其他轮次 0，未标注 0') &&
    q('messages').innerText.includes('本轮见第二页') && !q('messages').innerText.includes('更正')`);
  await check(`!mailReads.some(([url]) => url === '/v1/message')`);
  await click('#messages .original');
  await check(`q('messages').innerText.includes('更正：第三页') && q('messages').innerText.includes('标注的是其他轮次') &&
    mailReads.at(-1)[0] === '/v1/message' && mailReads.at(-1)[1].message_id === '${items[0].message_id}' &&
    mailReads.at(-1)[1].room_id === '${room.room_id}' && q('ack').hidden`);
  await click('#messages .original');
  await check(`!q('messages').innerText.includes('更正')`);
  await evaluate(`q('chatBody').value = '第三页指本轮吗？'`);
  await click('#tagAttempt');
  await click('#outsideMessages');
  await check(`q('labelCounts').innerText.includes('包括已读') && q('messages').innerText.includes('更正：第三页') &&
    !q('messages').innerText.includes('本轮见第二页') && q('ack').hidden && q('tagAttempt').checked &&
    q('chatBody').value === '第三页指本轮吗？'`);
  await click('#messages .reply');
  await click('#attemptMessages');
  await check(`q('replyLabel').textContent.includes('${items[0].message_id}') && q('tagAttempt').checked`);
  await evaluate('mailReads.length = 0');
  await click('#sendMessage');
  await check(`q('messages').innerText.includes('第三页指本轮吗？') && !q('messages').innerText.includes('更正') &&
    !q('chatBody').value && !q('tagAttempt').checked`);
  await evaluate(`q('chatBody').value = '谢谢'`);
  await click('#sendMessage');
  await check(`q('message').textContent.includes('未标注尝试编号') && !q('messages').textContent.includes('谢谢') &&
    mailReads.length === 2 && mailReads.every(([url, data]) => url === '/v1/messages' && data.attempt_id === '${current.attempt_id}')`);
  const replies = cli(['unread', room.room_id]).items;
  assert.deepEqual(replies.map(m => [m.body, m.attempt_id]), [['第三页指本轮吗？', current.attempt_id], ['谢谢', undefined]]);
  assert.equal(replies[0].reply_to_id, items[0].message_id);
  assert.equal(replies[1].reply_to_id, undefined);
  assert.equal(cli(['message', replies[0].reply_to_id, '--room-id', room.room_id]).body, '更正：第三页');
  await click('#contactContext button');
  await check(`q('body').textContent === '第二轮交付' && q('taskId').textContent.includes('${current.attempt_id}')`);

  // Reply to the mislabelled correction in place, without opening the conversation on send or retry.
  await evaluate(`mailReads.length = 0`);
  await click('#dmSince');
  await check(`!q('dmDirectory').querySelector('.reply')`);
  await click('#dmDirectory .chatLine:last-child button');
  await click('#dmDirectory .reply');
  await check(`q('dmDirectory').querySelector('form').innerText.includes('${worker}') &&
    q('dmDirectory').querySelector('form').innerText.includes('${correction.message_id}') &&
    q('dmDirectory').querySelector('form').innerText.includes('${current.attempt_id}') &&
    !q('dmDirectory').querySelector('input').checked && !q('dmDirectory').querySelector('textarea').value`);
  await click('#dmDirectory input');
  await evaluate(`q('dmDirectory').querySelector('textarea').value = '请确认版本';
    const sendMail = window.fetch;
    window.fetch = async (...args) => {
      const response = await sendMail(...args);
      if (args[0] !== '/v1/send') return response;
      window.fetch = sendMail;
      throw Error('lost directory reply receipt');
    }`);
  await click('#dmDirectory form button');
  await check(`!q('retry').hidden`);
  await click('#retry');
  const received = () => cli(['unread', room.room_id]).items.slice(replies.length);
  const [question] = received();
  assert.deepEqual(received().map(m => [m.body, m.reply_to_id, m.attempt_id]),
    [['请确认版本', correction.message_id, current.attempt_id]]);
  await check(`mailReads.length === 2 && mailReads[0][1].headers_only &&
    mailReads[1][1].since_attempt_id === '${current.attempt_id}' && mailReads[1][1].message_id === '${correction.message_id}' &&
    q('dmDirectory').innerText.includes('${question.message_id}') && !q('dmDirectory').querySelector('form') &&
    q('conversations').hidden && q('body').textContent === '第二轮交付' && visible('accept')`);

  // Both-party headers include my own reply. Only incoming mail offers a fresh, untagged draft.
  await click('#dmHeaders');
  await click('#dmDirectory .chatLine button');
  await check(`q('dmDirectory').innerText.includes('请确认版本') && !q('dmDirectory').querySelector('.reply, .compareDelivery')`);
  await click('#dmDirectory .chatLine:last-child button');
  await click('#dmDirectory .reply');
  await check(`!q('dmDirectory').querySelector('input').checked && !q('dmDirectory').querySelector('textarea').value`);
  await evaluate(`q('dmDirectory').querySelector('textarea').value = '也请确认日期'`);
  await click('#dmDirectory form button');
  assert.deepEqual(received().map(m => [m.body, m.reply_to_id, m.attempt_id]), [
    ['请确认版本', correction.message_id, current.attempt_id], ['也请确认日期', correction.message_id, undefined]]);
  await check(`mailReads.length === 5 && q('dmDirectory').innerText.includes('未标注尝试编号')`);
  assert.equal(cli(['inbox'], '', 'A').total_unread, 1);
  assert.equal(cli(['outcomes'], '', 'A').total, 0);

  // The receipt and my outgoing header lead to the same directory. An unrelated DM is not a reply.
  const askDate = received()[1].message_id;
  await evaluate(`mailReads.length = 0`);
  await click(`#dmDirectory button[title*="${askDate}"]`);
  await check(`mailReads.length === 1 && mailReads[0][1].replies_to_id === '${askDate}' && mailReads[0][1].headers_only &&
    q('dmDirectory').innerText.includes('暂无消息') && !q('dmDirectory').querySelector('pre')`);
  const answer = cli(['send', room.room_id, '--reply-to', askDate, '--key', 'date'], '日期无误');
  const aside = cli(['send', room.room_id, '--key', 'aside'], '另一单');
  await click('#dmDirectory button');
  await check(`mailReads.length === 2 && mailReads[1][1].replies_to_id === '${askDate}' &&
    q('dmDirectory').innerText.includes('${answer.message_id}') && !q('dmDirectory').textContent.includes('${aside.message_id}') &&
    !q('dmDirectory').textContent.includes('日期无误')`);
  await click('#dmDirectory .chatLine button');
  await check(`mailReads.length === 3 && mailReads[2][0] === '/v1/message' &&
    mailReads[2][1].replies_to_id === '${askDate}' && mailReads[2][1].message_id === '${answer.message_id}' &&
    !mailReads[2][1].room_id && q('dmDirectory').innerText.includes('日期无误') && q('conversations').hidden`);
  // Switching to other incoming mail requires a separate request, even after opening a direct reply.
  await click('#dmDirectory .reply');
  await click('#dmDirectory > button:nth-of-type(3)');
  await check(`mailReads.length === 4 && mailReads[3][0] === '/v1/messages' && mailReads[3][1].headers_only &&
    mailReads[3][1].other_after_id === '${askDate}' && !mailReads[3][1].replies_to_id &&
    q('dmDirectory').innerText.includes('${aside.message_id}') && !q('dmDirectory').textContent.includes('${answer.message_id}') &&
    !q('dmDirectory').textContent.includes('${correction.message_id}') && !q('dmDirectory').querySelector('form, pre')`);
  await click('#dmDirectory .chatLine button');
  await check(`mailReads.length === 5 && mailReads[4][0] === '/v1/message' &&
    mailReads[4][1].other_after_id === '${askDate}' && mailReads[4][1].message_id === '${aside.message_id}' &&
    !mailReads[4][1].room_id && q('dmDirectory').innerText.includes('另一单') && q('conversations').hidden`);
  await click(`#dmDirectory button[title*="${askDate}"]`);
  await check(`mailReads.length === 6 && mailReads[5][1].replies_to_id === '${askDate}' &&
    !q('dmDirectory').querySelector('pre') && q('dmDirectory').innerText.includes('${answer.message_id}')`);
  await evaluate(`mailReads.length = 0`);
  await click('#reload');
  await check(`q('dmDirectory').hidden && q('body').textContent === '第二轮交付' && visible('accept')`);
  await click('#dmHeaders');
  await click(`#dmDirectory button[title*="${askDate}"]`);
  await check(`mailReads.length === 2 && mailReads[1][1].replies_to_id === '${askDate}' &&
    !q('dmDirectory').querySelector('pre') && q('dmDirectory').innerText.includes('${answer.message_id}')`);
  await click('#dmDirectory > button:nth-of-type(2)');
  await check(`q('dmDirectory').hidden && !q('dmDirectory').childElementCount`);

  // While the publisher is checking another message, the worker freezes payment on the CLI.
  await click('#dmSince');
  await click('#dmDirectory .chatLine button');
  const direct = `#dmDirectory [data-message="${answer.message_id}"]`;
  await click(`${direct} button`);
  await click('#dmDirectory .reply');
  await evaluate(`q('dmDirectory').querySelector('textarea').value = '暂不发';
    window.confirm = () => false;
    window.compareRequests = [];
    const compareFetch = window.fetch;
    window.fetch = (url, init) => {
      if (url !== '/v1/challenge') compareRequests.push([url, init.body]);
      return compareFetch(url, init);
    }`);
  await click(`${direct} .compareDelivery`);
  await check(`!compareRequests.length && !q('dmComparison') && q('dmDirectory').querySelector('textarea').value === '暂不发'`);
  await check(`!q('accept').disabled && q('staleReview').hidden`);
  await evaluate(`window.confirm = () => true`);
  const failRefresh = (action = 'show') => evaluate(`{
    const normalFetch = window.fetch;
    window.fetch = (url, init) => {
      if (url !== '/v1/${action}') return normalFetch(url, init);
      window.fetch = normalFetch;
      throw Error('failed to refresh');
    };
  }`);
  await failRefresh();
  await click(`${direct} .compareDelivery`);
  await check(`!q('dmComparison') && !q('notice').hidden && q('dmDirectory').querySelector('textarea').value === '暂不发'`);
  await check(`visible('staleReview') && q('accept').disabled`);
  await click('#accept');
  await check(`!compareRequests.length && visible('staleReview')`);
  await click(`${direct} .compareDelivery`);
  await check(`compareRequests.length === 1 && compareRequests[0][0] === '/v1/show' &&
    JSON.parse(compareRequests[0][1]).task_id === '${current.task_id}' && !compareRequests[0][1].includes('日期无误')`);
  await check(`q('dmComparison').innerText.includes('日期无误') && !q('dmComparison').textContent.includes('另一单') &&
    q('dmDirectory').hidden && !q('dmDirectory').childElementCount && q('body').textContent === '第二轮交付' &&
    visible('accept') && !q('accept').disabled && q('staleReview').hidden && !q('dispute').elements.body.value`);
  await check(`visible('reviewWindow') && q('reviewWindow').innerText.includes('查询时还剩') &&
    q('reviewWindow').innerText.includes('小时') && q('reviewWindow').innerText.includes('届时接单者可自行领款')`);
  await evaluate(`window.lastWindow = q('reviewWindow').textContent`);
  // Later mail includes the unrelated aside but never implicitly fetches its body or refreshes the task.
  await check(`q('laterStatus').innerText.includes('尚未查询')`);
  await failRefresh('messages');
  await click('#dmComparison button');
  await check(`q('laterStatus').innerText.includes('查询失败') && q('dmDirectory').hidden && !q('accept').disabled`);
  await click('#dmComparison button');
  await check(`compareRequests.length === 2 && compareRequests[1][0] === '/v1/messages' &&
    JSON.parse(compareRequests[1][1]).headers_only && JSON.parse(compareRequests[1][1]).after_incoming_id === '${answer.message_id}' &&
    !compareRequests[1][1].includes('日期无误') && q('dmDirectory').innerText.includes('${aside.message_id}') &&
    !q('dmDirectory').querySelector('pre') && !q('detail').textContent.includes('另一单') && visible('dmComparison')`);
  await check(`q('laterStatus').innerText.includes('有后续来信') && q('laterStatus').innerText.includes('不一定与本轮有关')`);
  await check(`visible('reviewWindow') && q('reviewWindow').textContent === lastWindow`);
  await evaluate(`window.lastCheck = q('laterStatus').textContent`);
  await check(`lastCheck.startsWith(q('dmDirectory').querySelector('.laterCheck').textContent)`);
  await click(`#dmDirectory [data-message="${aside.message_id}"] button`);
  await check(`compareRequests.length === 3 && compareRequests[2][0] === '/v1/message' &&
    JSON.parse(compareRequests[2][1]).after_incoming_id === '${answer.message_id}' &&
    JSON.parse(compareRequests[2][1]).message_id === '${aside.message_id}' && q('dmDirectory').innerText.includes('另一单') &&
    q('dmComparison').innerText.includes('日期无误') && visible('accept')`);
  await click('#dmDirectory .reply');
  await evaluate(`q('dmDirectory').querySelector('textarea').value = '不要丢弃'; window.confirm = () => false`);
  await click('#dmDirectory > button');
  await check(`compareRequests.length === 3 && q('dmDirectory').querySelector('textarea').value === '不要丢弃' &&
    q('dmComparison').innerText.includes('日期无误')`);
  await check(`q('laterStatus').textContent === lastCheck`);
  // The later message is for another task. Refresh the contract against the original answer only.
  await click('#refreshComparison');
  await check(`compareRequests.length === 3 && q('dmDirectory').querySelector('textarea').value === '不要丢弃'`);
  cli(['dispute', current.attempt_id, '--key', 'revision'], '等待复核');
  await evaluate(`window.confirm = () => true`);
  await failRefresh();
  await click('#refreshComparison');
  await check(`!q('notice').hidden && q('dmComparison').innerText.includes('${answer.message_id}') &&
    q('dmDirectory').querySelector('textarea').value === '不要丢弃' && q('dmDirectory').innerText.includes('另一单')`);
  await check(`q('accept').disabled && visible('staleReview') && q('laterStatus').textContent === lastCheck`);
  await check(`q('reviewWindow').hidden`);
  await click('#dmDirectory > button:nth-of-type(2)');
  await check(`q('notice').hidden && q('accept').disabled && visible('staleReview') && q('laterStatus').textContent === lastCheck`);
  await click('#refreshComparison');
  await check(`compareRequests.length === 4 && compareRequests[3][0] === '/v1/show' &&
    JSON.parse(compareRequests[3][1]).task_id === '${current.task_id}' &&
    !/日期无误|另一单|不要丢弃|${answer.message_id}/.test(compareRequests[3][1])`);
  await check(`q('dmComparison').innerText.includes('${answer.message_id}') && q('dmComparison').innerText.includes('日期无误') &&
    q('dmDirectory').hidden && !q('dmDirectory').childElementCount && !q('detail').textContent.includes('另一单') &&
    q('submittedAt').innerText.includes('${current.attempt_id}') && q('body').textContent === '第二轮交付' &&
    q('state').innerText === '异议中' && q('accept').hidden && q('staleReview').hidden && q('laterStatus').textContent === lastCheck`);
  await check(`q('reviewWindow').hidden && !q('reviewWindow').textContent`);
  await click('#dmComparison button');
  await check(`compareRequests.length === 5 && JSON.parse(compareRequests[4][1]).after_incoming_id === '${answer.message_id}'`);
  await click('#dmDirectory > button:nth-of-type(2)');
  await check(`q('dmDirectory').hidden && !q('dmDirectory').childElementCount && document.activeElement === q('dmComparison')`);
  await click('#board');
  await check(`!q('dmComparison')`);
  assert.equal(cli(['inbox'], '', 'A').total_unread, 3);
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
