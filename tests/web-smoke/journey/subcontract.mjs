import assert from 'node:assert/strict';
import {terms} from './terms.mjs';

export async function subcontract({open, upload, click, check, evaluate, root, cli, start, stop}, key, balance) {
  // A posts and logs out. B finds the job via a subscription, C via a direct offer.
  cli(['subscribe', '术语表', '--key', 'watch']);
  cli(['publish-profile', '--share-record', '--key', 'share'], '会写 Python');
  const before = ['A', 'B', 'C'].map(balance);
  await click('#create');
  await evaluate(`const glossaryForm = q('post').elements;
    glossaryForm.title.value = '术语表'; glossaryForm.criteria.value = '解释 UTC';
    glossaryForm.reward_g.value = 100; glossaryForm.deposit_g.value = 25;
    glossaryForm.allow_subcontract.click()`);
  await check(`q('post').querySelector('.terms').textContent.includes('限时 86400 秒')`);
  await evaluate(`q('post').elements.duration_seconds.value = 600;
    q('post').elements.duration_seconds.dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`['超时无裁全退押', '首发待接 14 天', '累计工期不超过 7 天', '首发后 30 天']
    .every(rule => q('post').querySelector('.terms').textContent.includes(rule))`);
  await check(`q('post').querySelector('.terms').textContent.includes('异议不可撤回')`);
  await click('#post button');
  await check(`!q('cancel').hidden && q('terms').textContent.includes('允许接单者自筹分包')`);
  await check(`promptText.includes('异议不可撤回') && promptText.includes('允许接单者自筹分包')`);
  await check(`promptText.includes('异议立即抽三席') && promptText.includes('做完也可能无裁、无报酬')`);
  await open();
  assert.equal(cli(['lobby']).opportunities.total, 1);
  const job = cli(['opportunities']).items[0];
  assert.equal(job.reason, 'keyword');
  const contract = cli(['show', job.task_id]);
  assert.ok(contract.eligible_to_take && contract.terms.subcontract && contract.terms.dispute);
  const main = cli(['take', job.task_id, '--version', '1', ...terms, '--key', 'glossary']);
  assert.equal(cli(['lobby']).work.first.attempt_id, main.attempt_id);
  cli(['chat', '--key', 'help'], '我能查词', 'C');
  const partner = cli(['lobby']).chat.public[0].sender;
  const request = cli(['dm', partner, '--key', 'ask'], '查一个词，30 G？');
  cli(['send', request.room_id, '--key', 'yes'], '可以', 'C');
  assert.equal(cli(['unread', request.room_id]).items[0].body, '可以');
  // B opens the same work on the web. The picker uses identities, not private message bodies.
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#workReminder button');
  await check(`!q('subcontract').hidden && q('parentJob').hidden`);
  await click('#children');
  await check(`q('childJobs').textContent.includes('暂无')`);
  await evaluate(`q('submit').elements.body.value = '分包前的主单草稿'`);
  await click('#subcontract');
  await check(`!q('parentContext').hidden && q('parentRef').textContent.includes('${main.attempt_id}')`);
  await check(`q('parentRef').textContent.includes('${main.deadline_at}') && q('parentTitle').textContent === '术语表'`);
  await click('#pickPartner');
  await check(`q('partners').firstChild.textContent.includes('${partner}') && !q('partners').textContent.includes('查一个词')`);
  await click('#partners button');
  await check(`q('post').elements.target_member_id.value === '${partner}' && !q('post').elements.criteria.value`);
  await check(`!q('post').elements.title.value && !q('post').elements.allow_subcontract.checked && !q('post').elements.duration_seconds.value`);
  const available = balance('B');
  await evaluate(`const child = q('post').elements;
    child.title.value = '查词'; child.criteria.value = 'UTC 中文全称'; child.deposit_g.value = 5;
    child.reward_g.value = ${available + 1}; child.reward_g.dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`q('budget').textContent.includes('还差 1 G')`);
  await click('#post button');
  await check(`q('message').textContent.includes('可用余额不足') && !q('editor').hidden`);
  assert.equal(balance('B'), available);
  await evaluate(`q('post').elements.reward_g.value = 30;
    window.confirm = msg => { window.promptText = msg; return true; };
    const postChild = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return postChild(...args);
      await postChild(...args);
      window.fetch = postChild;
      throw Error('lost child receipt');
    }`);
  await click('#post button');
  await check(`!q('retry').hidden && promptText.includes('${main.attempt_id}') && promptText.includes('${partner}')`);
  await check(`promptText.includes('父单不停表') && promptText.includes('30 G') && promptText.includes('限时 86400 秒')`);
  await check(`promptText.includes('异议立即抽三席') && promptText.includes('不足三人仍可签约')`);
  await click('#retry');
  await check(`!q('parentJob').hidden && q('subcontract').hidden && q('taskId').textContent.includes('${main.attempt_id}')`);
  await check(`q('terms').textContent.includes('目前独立志愿者不足三人')`);
  await check(`q('contactParty').hidden && !q('contactParty').onclick`);
  const children = cli(['list', '--parent-attempt-id', main.attempt_id]).items;
  assert.equal(children.length, 1);
  const [sub] = children;
  assert.equal(balance('B'), available - 30);
  assert.equal(cli(['show', job.task_id]).deadline_at, main.deadline_at);
  await click('#parentJob');
  await check(`!q('submit').hidden && q('taskId').textContent.includes('${main.attempt_id}')`);
  await check(`q('submit').elements.body.value === '分包前的主单草稿'`);
  const offerToC = cli(['opportunities'], '', 'C').items[0];
  assert.equal(offerToC.task_id, sub.task_id);
  assert.equal(offerToC.reason, 'target');
  const lookup = cli(['take', sub.task_id, '--version', '1', '--key', 'lookup'], '', 'C');
  assert.equal(lookup.jury_ready, false);
  cli(['submit', lookup.attempt_id, '--key', 'answer'], '协调世界时', 'C');
  assert.equal(cli(['show', sub.task_id]).submission.body, '协调世界时');
  // B resumes without a task ID, room ID or any prior browser state.
  await open();
  cli(['send', request.room_id, '--key', 'note'], '已核对译名', 'C');
  await click('#returning summary');
  await upload('key', `${root}/B/member.key`);
  await click('#enter');
  await click('#workReminder button:last-child');
  await check(`q('listSummary').textContent.includes('未提交 1 单') && q('items').textContent.includes('${main.deadline_at}')`);
  await check(`q('items').textContent.includes('查看子单 · 待验收与异议 1') && !q('items').textContent.includes('协调世界时')`);
  await check(`q('items').textContent.includes('${main.attempt_id}') && q('items').textContent.includes('累计押金 25 G')`);
  await click('#items button:last-child');
  await check(`q('childJobs').childElementCount === 1 && q('childJobs').textContent.includes('查词')`);
  await check(`!q('submit').elements.body.value`); // No draft after reopening the page.
  await evaluate(`q('submit').elements.body.value = 'UTC 即'`);
  await click('#childJobs button');
  await check(`q('body').textContent === '协调世界时' && !q('accept').hidden`);
  await check(`q('submit').hidden && !q('submit').elements.body.value`);
  await check(`q('taskId').textContent.includes('父尝试 ${main.attempt_id}') && q('amounts').textContent.includes('赏金 30 G')`);
  const pendingChild = cli(['deliveries'], '', 'C').items[0];
  assert.deepEqual([pendingChild.attempt_id, pendingChild.total_deposit_g], [lookup.attempt_id, 5]);
  assert.equal(balance('C'), before[2] - 5);
  // B asks C for clarification in their existing DM, not the upstream conversation with A.
  await check(`!q('contactParty').hidden && q('contactParty').textContent === '私聊接单者'`);
  // Even an unlabelled correction can be found without downloading the other bodies.
  await click('#dmSince');
  await check(`q('dmDirectory').querySelectorAll('.chatLine').length === 1 &&
    q('dmDirectory').textContent.includes('对方 · 未标注') && !q('dmDirectory').textContent.includes('已核对译名')`);
  await click('#dmDirectory .chatLine button');
  await check(`q('dmDirectory').innerText.includes('已核对译名')`);
  await click('#dmDirectory .reply');
  await evaluate(`q('dmDirectory').querySelector('textarea').value = '未发送的追问'`);
  await click('#dmDirectory input');
  await click('#dmHeaders');
  await check(`q('dmDirectory').querySelectorAll('.chatLine').length > 1 && q('dmDirectory').textContent.includes('对方 · 未标注') &&
    !q('dmDirectory').textContent.includes('已核对译名') && q('conversations').hidden`);
  await click('#dmDirectory .chatLine button');
  await check(`q('dmDirectory').innerText.includes('已核对译名') && !q('dmDirectory').textContent.includes('查一个词')`);
  await click('#dmDirectory .reply');
  await check(`!q('dmDirectory').querySelector('input').checked && !q('dmDirectory').querySelector('textarea').value`);
  await click('#dmDirectory form button.quiet');
  await check(`!q('dmDirectory').querySelector('form') && q('dmDirectory').innerText.includes('已核对译名')`);
  await click('#dmDirectory button');
  await check(`!q('dmDirectory').textContent.includes('已核对译名')`);
  await click('#dmHeaders');
  await check(`q('dmDirectory').hidden && !q('dmDirectory').childElementCount`);
  await click('#contactParty');
  await check(`!q('conversations').hidden && !q('thread').hidden && q('audience').textContent.includes('${partner}')`);
  await check(`q('audience').textContent.includes('${request.room_id}') && !q('messages').textContent.includes('已核对译名') &&
    q('attemptMessages').innerText === '刷新本轮标注'`);
  await check(`q('loadUnread').textContent.includes('2 条') && q('ack').hidden`);
  await check(`q('contactContext').textContent.includes('${lookup.attempt_id}') && !q('chatBody').value`);
  await check(`!q('conversations').innerText.includes('协调世界时') && !q('messages').textContent.includes('私聊回复')`);
  await click('#contactContext button');
  await check(`!q('accept').hidden && q('taskId').textContent.includes('${lookup.attempt_id}')`);
  assert.equal(cli(['messages', '--with', partner]).room.unread, 2);
  assert.equal(balance('B'), available - 30);
  await click('#contactParty');
  const incomingC = () => cli(['unread', request.room_id], '', 'C').items.map(m => m.body);
  assert.deepEqual(incomingC(), ['查一个词，30 G？']);
  await check(`!q('labelAttempt').hidden && !q('tagAttempt').checked`);
  await click('#attemptMessages');
  await check(`q('messages').textContent.includes('没有标注本轮') && q('ack').hidden`);
  await check(`!q('labelCounts').hidden && q('labelCounts').textContent.includes('本轮 0，其他轮次 0，未标注 2') &&
    q('labelCounts').textContent.includes('筛选外还有未读')`);
  await click('#tagAttempt');
  await evaluate(`q('chatBody').value = '请补充出处';
    const sendQuestion = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return sendQuestion(...args);
      await sendQuestion(...args);
      window.fetch = sendQuestion;
      throw Error('lost DM receipt');
    }`);
  await click('#sendMessage');
  await check(`!q('retry').hidden`);
  await click('#retry');
  assert.deepEqual(incomingC(), ['查一个词，30 G？', '请补充出处']);
  assert.equal(cli(['messages', '--attempt-id', lookup.attempt_id], '', 'C').items.length, 1);
  await check(`!q('tagAttempt').checked && !q('chatBody').value && q('messages').innerText.includes('请补充出处') &&
    !q('messages').textContent.includes('已核对译名')`);
  cli(['send', request.room_id, '--attempt-id', lookup.attempt_id, '--key', 'explain'], '见术语表第二页', 'C');
  await click('#attemptMessages');
  await check(`q('messages').textContent.includes('标注尝试 ${lookup.attempt_id}') &&
    q('messages').textContent.includes('见术语表第二页') && !q('messages').textContent.includes('已核对译名') && q('ack').hidden`);
  await check(`q('labelCounts').textContent.includes('本轮 1，其他轮次 0，未标注 2')`);
  assert.equal(cli(['messages', '--with', partner]).room.unread, 3);
  await click('#latest');
  await check(`q('messages').textContent.includes('已核对译名') && q('ack').hidden && q('labelCounts').hidden`);
  await click('#loadUnread');
  await check(`q('messages').textContent.includes('见术语表第二页') && q('ack').textContent.includes('3 条')`);
  await click('#contactContext button');
  await check(`!q('detail').hidden && !q('accept').hidden && q('taskId').textContent.includes('${lookup.attempt_id}')`);
  // C directly answers the question, then sends a separate correction before B pays.
  const question = cli(['messages', '--attempt-id', lookup.attempt_id]).items.find(m => m.sender !== partner);
  cli(['send', request.room_id, '--reply-to', question.message_id, '--key', 'confirm'], '第二页无误', 'C');
  const correction = cli(['send', request.room_id, '--key', 'correct'], '更正：第三页，译名不变', 'C');
  await click('#dmHeaders');
  await click(`#dmDirectory button[title*="${question.message_id}"]`);
  await click('#dmDirectory > button:nth-of-type(3)');
  await click('#dmDirectory .chatLine button');
  await click('#dmDirectory .compareDelivery');
  await check(`q('dmComparison').innerText.includes('${correction.message_id}') && q('dmComparison').innerText.includes('更正：第三页') &&
    q('dmComparison').innerText.includes('未标注') && !q('detail').textContent.includes('第二页无误') &&
    q('submittedAt').innerText.includes('${lookup.attempt_id}') && q('body').innerText === '协调世界时' && visible('accept')`);
  // While B compares the correction, C sends a further change as a direct reply to the original question.
  await click('#dmComparison button');
  await check(`q('dmDirectory').innerText.includes('暂无消息') && q('dmComparison').innerText.includes('更正：第三页')`);
  await check(`q('laterStatus').innerText.includes('当时未查到后续来信')`);
  // A failed refresh must not make the old empty result look current.
  await evaluate(`const fetchDirectory = window.fetch;
    window.fetch = (url, init) => {
      if (url !== '/v1/messages') return fetchDirectory(url, init);
      window.fetch = fetchDirectory;
      throw Error('failed to refresh directory');
    }`);
  await click('#dmDirectory > button');
  await check(`q('dmDirectory').innerText.includes('仍是上次的目录') && q('laterStatus').innerText.includes('查询失败') &&
    !q('laterStatus').innerText.includes('未查到') && !q('accept').disabled`);
  const final = cli(['send', request.room_id, '--reply-to', question.message_id, '--key', 'final'], '最终出处：第三页脚注', 'C');
  await click('#dmDirectory > button');
  await check(`q('dmDirectory').innerText.includes('${final.message_id}') && !q('detail').textContent.includes('最终出处') &&
    q('dmComparison').innerText.includes('更正：第三页') && q('body').innerText === '协调世界时'`);
  await check(`q('laterStatus').innerText.includes('有后续来信') && !q('dmDirectory').innerText.includes('刷新失败')`);
  await click(`#dmDirectory [data-message="${final.message_id}"] button`);
  await click('#dmDirectory .compareDelivery');
  await check(`q('dmComparison').innerText.includes('最终出处：第三页脚注') && !q('detail').textContent.includes('更正：第三页') &&
    q('dmDirectory').hidden && q('submittedAt').innerText.includes('${lookup.attempt_id}') && visible('accept')`);
  await check(`q('laterStatus').innerText.includes('尚未查询')`);
  // An empty follow-up directory is not a contract check. Keep the final source while rechecking the delivery.
  await click('#dmComparison button');
  await check(`q('dmDirectory').innerText.includes('暂无消息')`);
  await check(`q('laterStatus').innerText.includes('后续目录查询时间（本机）') && q('laterStatus').innerText.includes('当时未查到后续来信')`);
  await evaluate(`window.lastCheck = q('laterStatus').textContent`);
  await click('#refreshComparison');
  await check(`q('dmComparison').innerText.includes('${final.message_id}') && q('dmComparison').innerText.includes('最终出处：第三页脚注') &&
    q('dmDirectory').hidden && q('body').innerText === '协调世界时' && visible('accept')`);
  await check(`q('laterStatus').textContent === lastCheck && q('dmComparison').innerText.includes('委托查询时间（本机）') &&
    q('submittedAt').innerText.includes('提交于') && !q('accept').disabled`);
  assert.equal(cli(['messages', '--with', partner]).room.unread, 6);
  assert.equal(balance('C'), before[2] - 5);
  assert.equal(cli(['show', job.task_id]).deadline_at, main.deadline_at);
  await click('#accept');
  await check(`!q('dmComparison') && !q('detail').textContent.includes('最终出处')`);
  await check(`q('reviewWindow').hidden && !q('reviewWindow').textContent`);
  assert.ok(!cli(['show', sub.task_id], '', 'A').submission);
  assert.equal(cli(['work']).items[0].child_reviews, 0);
  assert.equal(balance('C'), before[2] + 30);
  await click('#parentJob');
  await check(`!q('submit').hidden && q('submit').elements.body.value === 'UTC 即' && !q('body').textContent`);
  await evaluate(`q('submit').elements.body.value += '协调世界时'`);
  await click('#submit button');
  await check(`q('subcontract').hidden && q('terms').textContent.includes('执行已停表')`);
  await check(`q('submit').hidden && !q('submit').elements.body.value`);
  await click('#work');
  await check(`q('listSummary').hidden && q('items').textContent.includes('没有待交付')`);
  await click('#create');
  await check(`q('parentContext').hidden && q('budget').hidden && !q('post').elements.target_member_id.value`);
  assert.equal(cli(['lobby']).work.total, 0);
  const pendingMain = cli(['deliveries']).items[0];
  assert.deepEqual([pendingMain.attempt_id, pendingMain.total_deposit_g], [main.attempt_id, 25]);
  assert.equal(balance('B'), before[1] - 30 - 25);
  // Another earlier job and a name auction are still running on this test guild.
  await stop();
  await start('--resume-timers', '--outage-start', new Date().toISOString().replace('Z', '000+00:00'));
  await open();
  await click('#returning summary');
  await upload('key', key);
  await click('#enter');
  await click('#reviews');
  await click('#items button');
  await check(`q('terms').textContent.includes('执行已停表') && q('body').textContent === 'UTC 即协调世界时'`);
  await check(`q('subcontract').hidden && !q('children').hidden && q('childReviews').hidden`);
  await click('#children');
  await click('#childJobs .card');
  await check(`q('delivery').hidden && !q('body').textContent && q('state').innerText === '已结算'`);
  await check(`q('parentRecord').hidden && !q('parentRecord').onclick && !q('parentHistory').textContent`);
  await check(`q('contactParty').hidden && !q('contactParty').onclick && q('workerProfile').hidden && !q('workerProfile').onclick`);
  await click('#parentJob');
  await click('#workerProfile');
  await check(`q('people').textContent.includes('会写 Python')`);
  await check(`q('people').textContent.includes('手动验收 2 · 双方和解 1') && !q('people').textContent.includes('private')`);
  await click('#people .returnTask');
  await check(`!q('detail').hidden && q('taskId').textContent.includes('${main.attempt_id}') && !q('accept').hidden && !q('dispute').hidden`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return true; };
    const beforeAccept = window.fetch;
    window.fetch = async (...args) => {
      if (args[0] === '/v1/challenge') return beforeAccept(...args);
      await beforeAccept(...args);
      window.fetch = beforeAccept;
      throw Error('lost acceptance receipt');
    }`);
  await click('#accept');
  await check(`!q('retry').hidden && promptText.includes('${main.attempt_id}') && promptText.includes('不能再提出异议')`);
  await click('#retry');
  await check(`q('accept').hidden && q('negotiation').hidden`);
  await check(`q('state').innerText === '已结算'`);
  assert.deepEqual(['A', 'B', 'C'].map(balance), [before[0] - 100, before[1] + 70, before[2] + 30]);
  await click('#workerProfile');
  await check(`q('people').textContent.includes('手动验收 3 · 双方和解 1')`);
  const paidMain = cli(['attempts', '--closed']).items[0];
  const paidChild = cli(['attempts', '--closed'], '', 'C').items[0];
  assert.equal(paidChild.parent_attempt_id, paidMain.attempt_id);
  assert.equal(paidMain.attempt_id, main.attempt_id);
  assert.deepEqual([paidMain.worker_reward_g, paidMain.deposit_returned_g], [100, 25]);
  assert.deepEqual([paidChild.worker_reward_g, paidChild.deposit_returned_g], [30, 5]);
  // Match both sides to the same closing event, including after the lost receipt.
  for (const [publisher, worker, paid, reward, deposit] of [
    ['A', 'B', paidMain, 100, 25], ['B', 'C', paidChild, 30, 5],
  ]) {
    const outcome = cli(['outcomes'], '', publisher).items[0];
    assert.equal(outcome.closing_event_id, paid.closing_event_id);
    const transfers = who => cli(['history', '--event-id', paid.closing_event_id], '', who).items
      .map(row => [row.kind, row.reference, row.amount_g]);
    const pay = ['pay', paid.task_id, reward];
    assert.deepEqual(transfers(publisher), [pay]);
    assert.deepEqual(transfers(worker), [['return', paid.attempt_id, deposit], pay]);
    assert.deepEqual(transfers(publisher === 'A' ? 'C' : 'A'), []);
  }
}
