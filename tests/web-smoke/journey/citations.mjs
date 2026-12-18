import assert from 'node:assert/strict';

export async function shareLessons({click, check, evaluate, cli}) {
  // No automatic indexing. A writes a separate article; a newcomer finds and cites it.
  await click('#library');
  await check(`!q('articles').querySelector('article')`);
  await click('#newArticle');
  await check(`!q('articleBody').value && !q('shareArticle').checked && !q('citeId').value`);
  await evaluate(`q('articleTitle').value = '时区换算'; q('articleBody').value = '北京时间比 UTC 快8小时 <img src=x>'`);
  await click('#articleForm button[type=submit]');
  assert.deepEqual(cli(['search']).items, []);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('articleForm').hidden && q('myArticles').checked && !q('articles').querySelector('img')`);
  await click('#invite');
  const newcomer = (await evaluate(`q('issuedCode').value`)).value;
  await click('#issued button:last-child');
  cli(['join', 'D'], newcomer, 'D');
  const [hit] = cli(['search', 'utc'], '', 'D').items;
  const lesson = cli(['article', hit.article_id], '', 'D');
  assert.equal(lesson.article_id, hit.article_id);
  const [, hours] = /北京时间比 UTC 快(\d+)小时/.exec(lesson.body);
  const answer = `02:00 UTC 对应北京时间 ${Number(hours) + 2}:00`;
  assert.equal(answer, '02:00 UTC 对应北京时间 10:00');
  const example = cli(['publish-article', '换算示例', '--share-with-guild', '--cite', lesson.article_id,
    '--key', 'example'], answer, 'D');
  assert.equal(example.cite_id, lesson.article_id);
  for (const keyword of ['协调世界时', '已核对译名']) {
    assert.deepEqual(cli(['search', keyword], '', 'D').items, []);
  }
  await click('#myArticles');
  await evaluate(`q('articleKeyword').value = '10:00'`);
  await click('#findArticles button');
  await click('#articles button');
  await check(`q('reader').textContent.includes('${example.article_id}') && !q('reader').textContent.includes('撤下文献')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${example.article_id}'`);
  await check(`!q('articleTitle').value && !q('articleBody').value && !q('shareArticle').checked`);
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').querySelector('details').open && q('articleForm').textContent.includes('10:00')`);
  await click('#articleForm details button');
  await check(`q('articleForm').textContent.includes('<img src=x>') && !q('articleForm').querySelector('img')`);
  await check(`!q('articleBody').value && !q('shareArticle').checked && q('citeId').value === '${example.article_id}'`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`q('reader').textContent.includes('<img src=x>') && !q('reader').querySelector('img')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${lesson.article_id}' && !q('articleForm').querySelector('details')`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`/撤下收据 [0-7][0-9a-f]{15}/.test(q('message').textContent)`);
  assert.deepEqual(cli(['search', '快8小时'], '', 'D').items, []);
  await click('#articles button');
  await check(`q('articles').textContent.includes('来源已撤下') && q('reader').textContent.includes('无法核对原文')`);
  await check(`!q('reader').textContent.includes('查看来源') && !q('reader').textContent.includes('快8小时')`);

  // A asks after a library miss. D answers via CLI, then the asker verifies the source before choosing.
  await evaluate(`q('articleKeyword').value = '换日'`);
  await click('#findArticles button');
  await click('#searchQuestions');
  await check(`q('questionKeyword').value === '换日' && !q('questionItems').querySelector('article')`);
  await click('#newQuestion');
  await check(`!q('questionBody').value && !q('questionTitle').value && !q('shareQuestion').checked`);
  await evaluate(`q('questionTitle').value = '换日'; q('questionBody').value = '周一 20:00 UTC 对应北京时间？'`);
  await click('#askForm button');
  assert.deepEqual(cli(['questions']).items, []);
  await click('#shareQuestion');
  await click('#askForm button');
  await check(`q('answerForm').hidden && q('questionPost').textContent.includes('20:00 UTC')`);
  const [question] = cli(['questions', '--unanswered'], '', 'D').items;
  const reply = cli(['answer', question.question_id, '--cite', example.article_id, '--share-with-guild',
    '--key', 'midnight'], '周二 04:00 <img src=x>', 'D');
  await click('#board');
  await check(`!q('pendingQuestions').hidden && q('unansweredQuestions').hidden`);
  await click('#pendingQuestions');
  await click('#questionItems button');
  await check(`q('answers').textContent.includes('周二 04:00') && !q('answers').querySelector('img')`);
  await click('#answers button.quiet');
  await check(`q('answers').textContent.includes('10:00') && q('answers').textContent.includes('来源已撤下')`);
  await check(`!q('answers').textContent.includes('快8小时') && q('answers').querySelectorAll('button.quiet').length === 1`);
  await click('#answers button:last-child');
  await check(`q('answers').querySelector('.chosen') && q('message').textContent.includes('已采纳')`);
  assert.equal(cli(['question', question.question_id]).chosen.answer_id, reply.answer_id);
  const asked = cli(['ask', '反向换算', '--share-with-guild', '--key', 'reverse'], '北京时间 10:00 呢？');
  await click('#board');
  await check(`q('pendingQuestions').hidden && !q('unansweredQuestions').hidden`);
  await click('#unansweredQuestions');
  await click('#questionItems button');
  await check(`!q('answerForm').hidden && !q('shareAnswer').checked && !q('answerBody').value`);
  const guide = cli(['publish-article', '换算说明', '--share-with-guild', '--cite', example.article_id,
    '--key', 'guide'], '参考例题 <img src=x>', 'D');
  // A similarly titled, live article is a valid ID but covers the wrong timezone.
  const tokyo = cli(['publish-article', '换算说明', '--share-with-guild', '--key', 'tokyo'], '东京时间', 'D');
  const cite = id => evaluate(`q('answerCite').value = '${id}'; q('answerCite').dispatchEvent(new Event('input', {bubbles: true}))`);
  await evaluate(`q('answerBody').value = '02:00 UTC'`);
  await cite(tokyo.article_id);
  await click('#answerForm .previewCitation');
  await check(`q('answerForm').textContent.includes('东京时间') && q('answerForm').textContent.includes('文献 ${tokyo.article_id}')`);
  await click('#shareAnswer');
  await cite(guide.article_id + '0');
  await check(`!q('answerCite').validity.valid && !q('shareAnswer').checked && !q('answerForm').querySelector('details')`);
  await click('#answerForm .previewCitation');
  await check(`q('message').textContent.includes('16 位文献 ID') && !q('answerForm').querySelector('details')`);
  await cite(asked.question_id);
  await click('#answerForm .previewCitation');
  await check(`q('message').textContent.includes('文献不存在') && q('answerBody').value === '02:00 UTC'`);

  // A preview doesn't reserve a source. Withdrawal before submit must prevent publication.
  const temporary = cli(['publish-article', '临时换算说明', '--share-with-guild', '--key', 'temporary'], '减去八小时', 'D');
  await cite(temporary.article_id);
  await click('#answerForm .previewCitation');
  await check(`q('answerForm').textContent.includes('减去八小时')`);
  cli(['withdraw-article', temporary.article_id, '--key', 'remove-temporary'], '', 'D');
  await click('#shareAnswer');
  await click('#answerForm button[type=submit]');
  await check(`q('message').textContent.includes('已撤下') && !q('answerForm').querySelector('details')`);
  await click('#answerForm .previewCitation');
  await check(`q('message').textContent.includes('已撤下') && !q('shareAnswer').checked && q('answerBody').value === '02:00 UTC'`);

  await cite(guide.article_id);
  await click('#answerForm .previewCitation');
  await check(`q('answerForm').textContent.includes('参考例题 <img src=x>') && !q('answerForm').querySelector('img')`);
  await check(`!q('answerForm').textContent.includes('10:00') && !q('shareAnswer').checked`);
  await click('#shareAnswer');
  await click('#answerForm details button');
  await check(`q('answerForm').textContent.includes('10:00') && q('answerCite').value === '${guide.article_id}'`);
  assert.deepEqual(cli(['question', asked.question_id]).items, []);
  await click('#answerForm button[type=submit]');
  await check(`!q('answerForm').querySelector('details') && !q('answerCite').value`);
  const [webAnswer] = cli(['question', asked.question_id]).items;
  assert.equal(webAnswer.cite_id, guide.article_id);
  assert.equal(webAnswer.body, '02:00 UTC');
  await click('#backQuestions');
  await evaluate(`q('questionFilter').value = ''; q('questionKeyword').value = '周二'`);
  await click('#findQuestions button');
  await check(`q('questionItems').textContent.includes('已采纳') && !q('questionItems').textContent.includes('反向换算')`);
  await check(`q('questionItems').textContent.includes('周二 04:00') && !q('questionItems').querySelector('img')`);
  await click('#questionItems button');
  await check(`q('answers').querySelector('.chosen') && q('questionPost').textContent.includes('周二')`);
  await click('#backQuestions');
  // The chosen answer is not the one matching the keyword. Don't confuse the two.
  const alternate = cli(['answer', asked.question_id, '--share-with-guild', '--key', 'alternate'], '减八小时', 'D');
  // A saved answer ID ignores the current keyword. Refresh keeps that exact answer even after a choice.
  await evaluate(`q('answerId').value = '${asked.question_id}'`);
  await click('#findAnswer button');
  await check(`q('message').textContent.includes('未找到回答') && q('questionDetail').hidden`);
  await evaluate(`q('answerId').value = '${webAnswer.answer_id}'`);
  await click('#findAnswer button');
  await check(`q('questionPost').textContent.includes('${asked.question_id}') && q('questionPost').textContent.includes('尚未采纳')`);
  await check(`q('answers').children.length === 1 && q('answers').textContent.includes('02:00 UTC') && q('moreAnswers').hidden`);
  cli(['choose-answer', asked.question_id, alternate.answer_id, '--key', 'choose']);
  await click('#refreshQuestion');
  await check(`q('questionPost').textContent.includes('已采纳另一条回答') && q('answerForm').hidden`);
  await check(`q('answers').children.length === 1 && !q('answers').querySelector('.chosen') && !q('answers').textContent.includes('减八小时')`);
  await click('#backQuestions');
  await check(`q('questionKeyword').value === '周二'`);
  await click('#questionItems button.quiet');
  await check(`q('answers').querySelector('.chosen').textContent.includes('${reply.answer_id}') && !q('answers').querySelector('img')`);
  await check(`q('questionPost').textContent.includes('只显示指定的回答')`);
  await click('#backQuestions');
  await evaluate(`q('questionKeyword').value = '02:00 utc'`);
  await click('#findQuestions button');
  await check(`q('questionItems').textContent.includes('未采纳的回答摘录 · 来源在架')`);
  await evaluate(`q('questionKeyword').value = 'not submitted'`);
  await click('#questionItems button');
  await click('#refreshQuestion');
  await check(`q('questionPost').textContent.includes('已采纳的回答不含此关键词') && q('answerForm').hidden`);
  await check(`!q('answers').querySelector('.chosen') && q('answers').textContent.includes('${webAnswer.answer_id}')`);
  await click('#answers button.quiet');
  await check(`q('answers').textContent.includes('参考例题') && !q('answers').querySelector('img')`);
  await check(`!q('answers').textContent.includes('10:00') && q('answers').textContent.includes('${example.article_id}')`);
  await click('#answers article div button.quiet');
  await check(`q('answers').textContent.includes('10:00') && q('answers').textContent.includes('无法核对原文')`);
  // The direct source disappears while the filtered answer and both sources are open.
  cli(['withdraw-article', guide.article_id, '--key', 'remove-guide'], '', 'D');
  await click('#answers button.quiet');
  await check(`!q('answers').textContent.includes('参考例题') && !q('answers').textContent.includes('10:00')`);
  await check(`q('answers').textContent.includes('来源已撤下') && !q('answers').querySelector('button')`);
  await click('#questionPost button');
  await check(`q('answers').querySelector('.chosen').textContent.includes('减八小时') && q('answers').children.length === 2`);
  await check(`q('answers').querySelector('.chosen').textContent.includes('未引用文献') && q('answers').textContent.includes('来源已撤下')`);
}
