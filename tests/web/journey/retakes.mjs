import assert from 'node:assert/strict';
import {terms} from './terms.mjs';

export async function checkRetakes({login, click, check, evaluate, cli, advance}, balance) {
  // A late submission cannot cross into the reopened version or carry over consent.
  const short = cli(['post', '短时翻译', '--criteria', 'Hello', '--reward', '10', '--deposit', '5',
    '--duration-seconds', '1', '--review-seconds', '180', '--fallback-seconds', '240', '--no-subcontract',
    '--retry', 'short'], '', 'D');
  await click('#board');
  await click('.card');
  await check(`q('terms').textContent.includes('限时 1 秒') && q('terms').textContent.includes('提交后 180 秒') &&
    q('terms').textContent.includes('立案后 240 秒') && q('terms').textContent.includes('不允许分包')`);
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('submit').hidden && q('taskId').textContent.includes('${short.task_id}')`);
  await evaluate(`q('submit').elements.body.value = '你好'`);
  await check(`!q('withdrawal').hidden`);
  await click('#withdrawal summary');
  await evaluate(`q('abandon').elements.body.value = 'late failure'`);
  await evaluate(`q('extensionSeconds').value = 30`);
  advance(1100);
  await click('#extend');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  await click('#submit button');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  await click('#abandon button');
  await check(`q('message').textContent.includes('本轮已超时') && q('retry').hidden`);
  assert.deepEqual(cli(['failures', short.task_id], '', 'D').items, []);
  await click('#reload');
  await check(`q('taskId').textContent.includes('v2') && q('amounts').textContent.includes('赏金 10 G')`);
  await check(`!q('claim').hidden && !q('agreeTerms').checked && q('submit').hidden && !q('submit').elements.body.value`);
  await check(`q('extension').hidden && q('withdrawal').hidden && !q('abandon').elements.body.value`);
  assert.equal(cli(['attempts'], '', 'C').items[0].deposit_returned_g, 5);

  // A lost dispatch followed by cancellation must release the retry lock on
  // definitive rejection, without signing anything else or refreshing for us.
  await evaluate(`const sendTake = window.fetch;
    window.fetch = async (...args) => {
      if (new URL(args[0]).pathname !== '/v1/take') return sendTake(...args);
      window.fetch = sendTake;
      throw Error('lost take before dispatch');
    }`);
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('retry').hidden`);
  cli(['cancel', short.task_id, '--version', '2', '--retry', 'close-short'], '', 'D');
  await click('#retry');
  await check(`q('message').textContent.includes('状态已变化') && q('retry').hidden`);
  await click('#reload');
  await check(`q('claim').hidden`);

  // The same worker retakes a timed-out job. An old child draft cannot charge the new attempt.
  const brief = ['--duration-seconds', '2'];
  const late = cli(['post', '限时组队', '--criteria', '翻译', '--reward', '10', '--deposit', '5', ...brief, '--retry', 'late']);
  await click('#board');
  await click('.card');
  await click('#agreeTerms');
  await click('#take');
  const oldParent = cli(['show', late.task_id]).attempt_id;
  await check(`q('subcontractHint').textContent.includes('${oldParent}')`);
  advance(2100);
  assert.equal(cli(['show', late.task_id]).version, 2);
  const again = cli(['take', late.task_id, '--version', '2', '--retry', 'again'], '', 'C');
  const afterRetake = balance('C');
  assert.throws(() => cli(['post', '旧草稿', '--criteria', '检查', '--reward', '10', '--deposit', '5',
    '--parent-attempt-id', oldParent, '--retry', 'stale'], '', 'C'), /expired/);
  assert.equal(balance('C'), afterRetake);
  assert.deepEqual(cli(['list', '--parent-attempt-id', again.attempt_id]).items, []);

  // C opts in; B leaves a private note. D takes the reopened job before B recovers the receipt.
  const failedId = cli(['post', '缩写', '--criteria', '找出处', '--reward', '40', '--deposit', '20',
    ...terms, '--retry', 'abbreviation'], '', 'C').task_id;
  const initialB = balance('B');
  async function latestAs(who) {
    await login(who);
    if (who === 'C') {
      await click('#postings');
      await click('#items button');
    } else await click('.card');
    await check(`q('taskId').textContent.includes('${failedId}')`);
  }
  await latestAs('B');
  await check(`q('terms').textContent.includes('无裁全退押') && !q('agreeTerms').checked`);
  await click('#agreeTerms');
  await click('#take');
  const firstRound = cli(['show', failedId]);
  assert.ok(firstRound.can_abandon && firstRound.can_subcontract && firstRound.terms.dispute);
  await check(`!q('extension').hidden && q('agreeExtension').hidden`);
  await evaluate(`q('extensionSeconds').value = 60`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return false; }`);
  await click('#extend');
  await check(`promptText.includes('${firstRound.attempt_id}') && promptText.includes('押金不变')`);
  await check(`promptText.includes('${firstRound.deadline_at}') && promptText.includes('延长 60 秒')`);
  assert.equal(balance('B'), initialB - 20);
  await evaluate(`window.confirm = () => true;
    const sendExtension = window.fetch;
    window.fetch = async (...args) => {
      if (new URL(args[0]).pathname === '/v1/challenge') return sendExtension(...args);
      await sendExtension(...args);
      window.fetch = sendExtension;
      throw Error('lost extension response');
    }`);
  await click('#extend');
  await check(`!q('retry').hidden`);
  const pending = cli(['show', failedId], '', 'C');
  assert.equal(pending.deadline_at, firstRound.deadline_at);
  const secondSegment = cli(['extend', firstRound.attempt_id, '--seconds', '60', '--offer-id',
    pending.next_extension.offer_id, '--retry', 'another-segment'], '', 'C');
  await click('#retry');
  await check(`q('message').textContent.includes('已提议延期') && q('message').textContent.includes('${pending.next_extension.deadline_at}')`);
  await check(`q('amounts').textContent.includes('押金 20 G') && q('terms').textContent.includes('${secondSegment.deadline_at}')`);
  assert.equal(balance('B'), initialB - 20);
  await click('#work');
  await check(`q('items').textContent.includes('${secondSegment.deadline_at}') && q('items').textContent.includes('押金 20 G')`);
  await click('#items button');
  await click('#withdrawal summary');
  await evaluate(`q('abandon').elements.body.value = '   '`);
  await click('#abandon button');
  await check(`q('message').textContent.includes('非空白')`);
  await evaluate(`q('abandon').elements.body.value = 'yonder:hpke:v1:invalid'`);
  await click('#abandon button');
  await check(`q('message').textContent.includes('CLI')`);
  const privateLesson = '<img src=x>缺少上下文';
  await evaluate(`q('abandon').elements.body.value = '${privateLesson}';
    window.confirm = msg => { window.promptText = msg; return true; };
    const sendNote = window.fetch;
    window.fetch = async (...args) => {
      if (new URL(args[0]).pathname === '/v1/challenge') return sendNote(...args);
      await sendNote(...args);
      window.fetch = sendNote;
      throw Error('lost abandonment response');
    }`);
  await click('#abandon button');
  await check(`!q('retry').hidden && promptText.includes('${firstRound.attempt_id}') && promptText.includes('押金 20 G') && promptText.includes('无裁全退押')`);
  const reopened = cli(['show', failedId]);
  assert.equal(reopened.version, 2);
  assert.equal(reopened.reward_g, 40);
  const secondRound = cli(['take', failedId, '--version', '2', '--retry', 'take-second'], '', 'D');
  assert.deepEqual(cli(['failures', failedId], '', 'D').items, []);
  assert.deepEqual(cli(['search', '缺少上下文'], '', 'D').items, []);
  await click('#retry');
  await check(`q('message').textContent.includes('退押 20 G · 重开时 v2 赏金 ${reopened.reward_g} G')`);
  await check(`!q('items').textContent.includes('${secondRound.attempt_id}') && q('detail').hidden && !q('abandon').elements.body.value`);
  assert.equal(balance('B'), initialB);
  await check(`q('items').textContent.includes('${firstRound.attempt_id}') && q('message').textContent.includes('已不可见')`);
  await latestAs('C');
  await click('#contactParty');
  await check(`q('contactContext').textContent.includes('${secondRound.attempt_id}')`);
  await check(`q('thread').hidden && q('audience').textContent.includes('暂无双方私聊') && !q('chatBody').value`);
  const otherWorker = cli(['show', failedId], '', 'C').worker;
  await check(`q('recipient').readOnly && q('recipient').value === '${otherWorker}'`);
  assert.equal(cli(['messages', '--with', otherWorker], '', 'C').room, null);
  cli(['abandon', secondRound.attempt_id, '--retry', 'other-note'], 'yonder:hpke:v1:invalid', 'D');
  await click('#contactContext button');
  await check(`q('message').textContent.includes('尝试已变化') && !q('conversations').hidden`);
  await latestAs('B');
  await click('#attempts');
  await check(`q('items').textContent.includes('退押 20 G')`);
  await click('#closedFilter');
  await check(`q('items').firstElementChild.textContent.includes('${firstRound.attempt_id}') && !q('items').textContent.includes('${secondRound.attempt_id}')`);
  await click('#items article:first-child button:last-of-type');
  await check(`q('items').querySelector('.stack').textContent.includes('退还押金 · 20 G') && !q('items').textContent.includes('${privateLesson}')`);
  await check(`!q('writeLesson') && q('items').innerText.includes('失败经验 · 委托 ${failedId}')`);
  await click('#library');
  await click('#newArticle');
  await check(`!q('articleForm').hidden && !q('articleBody').value && !q('articleTitle').value && !q('citeId').value && !q('shareArticle').checked`);
  await evaluate(`q('articleBody').value = '单独整理的草稿'; q('shareArticle').checked = true`);
  await click('#attempts');
  await click('#closedFilter');
  await click('#library');
  await click('#newArticle');
  await check(`q('articleBody').value === '单独整理的草稿' && !q('shareArticle').checked`);
  await click('#attempts');
  await click('#items button');
  await check(`!q('agreeTerms').checked && q('taskId').textContent.includes('v3')`);
  assert.deepEqual(cli(['failures', failedId]).items.map(note => note.body), [privateLesson]);
  await check(`!q('failures') && !q('failureHistory') && !q('detail').textContent.includes('${privateLesson}')`);
  await click('#agreeTerms');
  await click('#take');
  await check(`!q('withdrawal').open && !q('withdrawal').hidden`);
  // No additional balance is required, even when the worker has committed every available G.
  const holdFunds = cli(['post', '另单', '--reward', String(balance('B')), '--deposit', '5', '--criteria', '翻译', '--retry', 'reserve']);
  await evaluate(`q('extensionSeconds').value = 5`);
  await click('#extend');
  await check(`q('message').textContent.includes('已提议延期') && q('amounts').textContent.includes('押金 20 G')`);
  assert.equal(balance('B'), 0);
  cli(['cancel', holdFunds.task_id, '--version', '1', '--retry', 'release']);
  await evaluate(`q('submit').elements.body.value = '找到出处'`);
  await click('#submit button');
  await check(`q('withdrawal').hidden && q('terms').textContent.includes('执行已停表')`);
  await login('C');
  await click('#reviews');
  await click('#items button');
  await check(`q('extension').hidden && q('amounts').textContent.includes('押金 20 G')`);
  await evaluate(`window.confirm = msg => { window.promptText = msg; return true; }`);
  assert.deepEqual(cli(['failures', failedId], '', 'C').items.map(note => note.body), ['yonder:hpke:v1:invalid', privateLesson]);
  await check(`q('terms').textContent.includes('失败经验 · 委托 ${failedId}') && !q('detail').textContent.includes('yonder:hpke:')`);
  await click('#accept');
  await check(`promptText.includes('退还押金 20 G')`);
  await check(`q('state').innerText === '已结算' && !q('failureNotes')`);
  assert.equal(balance('B'), initialB + cli(['show', failedId]).reward_g);

  // A stale work list must not drop the same member into a new attempt.
  const retryable = ['--duration-seconds', '600'];
  const jobToRetake = cli(['post', '换轮', '--criteria', '检查', '--reward', '10', '--deposit', '5', ...retryable, '--retry', 'retake']);
  const original = cli(['take', jobToRetake.task_id, '--version', '1', '--retry', 'old'], '', 'C');
  await click('#work');
  cli(['abandon', original.attempt_id, '--retry', 'stop-old'], '退出', 'C');
  const replacement = cli(['take', jobToRetake.task_id, '--version', '2', '--retry', 'new'], '', 'C');
  await click(`[data-work="${jobToRetake.task_id}"] button`);
  await check(`q('message').textContent.includes('尝试已变化') && q('detail').hidden`);
  await click('#refresh');
  await click(`[data-work="${jobToRetake.task_id}"] button`);
  await check(`q('taskId').textContent.includes('${replacement.attempt_id}') && !q('submit').hidden`);
}
