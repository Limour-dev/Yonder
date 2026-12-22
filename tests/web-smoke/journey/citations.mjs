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
  await check(`q('articleForm').hidden && q('libraryScope').value === 'mine' && !q('articles').querySelector('img')`);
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
  const example = cli(['publish-article', '换算示例', '--cite', lesson.article_id], `例一\n\n${answer}`, 'D');
  assert.equal(example.citations[0].cite_id, lesson.article_id);
  for (const keyword of ['协调世界时', '已核对译名']) {
    assert.deepEqual(cli(['search', keyword], '', 'D').items, []);
  }
  await evaluate(`q('libraryScope').value = 'all'; q('articleKeyword').value = '10:00'`);
  await click('#findArticles button');
  await check(`q('articles').textContent.includes('核对第 2 段')`);
  await click('#articles button:last-child');
  await check(`q('articles').querySelector('pre').textContent === '${answer}'`);
  await click('#articles button');
  await check(`q('reader').textContent.includes('${example.article_id}') && !q('reader').textContent.includes('撤下文献')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${example.article_id}'`);
  await check(`!q('articleTitle').value && !q('articleBody').value && !q('shareArticle').checked`);
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').querySelector('details').open && q('articleForm').textContent.includes('10:00')`);
  await check(`!q('articleForm').querySelector('details button') && !q('articleForm').textContent.includes('快8小时')`);
  await check(`!q('articleBody').value && !q('shareArticle').checked && q('citeId').value === '${example.article_id}'`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`q('reader').textContent.includes('<img src=x>') && !q('reader').querySelector('img')`);
  await click('#reader button:first-child');
  await check(`q('citeId').value === '${example.article_id}\\n${lesson.article_id}' && !q('articleForm').querySelector('details')`);
  await click('#closeArticle');
  await click('#reader button:last-child');
  await check(`/撤下收据 [0-7][0-9a-f]{15}/.test(q('message').textContent)`);
  assert.deepEqual(cli(['search', '快8小时'], '', 'D').items, []);
  await click('#articles button');
  await check(`q('articles').textContent.includes('来源已撤下') && q('reader').textContent.includes('无法核对原文')`);
  await check(`!q('reader').textContent.includes('查看来源') && !q('reader').textContent.includes('快8小时')`);

  // Q&A remains available via CLI. No lobby action or implicit choice.
  const ask = cli(['ask', '换日'], '周一 20:00 UTC 对应北京时间？', 'A');
  const [question] = cli(['questions', '--unanswered'], '', 'D').items;
  const reply = cli(['answer', question.question_id, '--cite', example.article_id], '周二 04:00 <img src=x>', 'D');
  await click('#board');
  await check(`!q('pendingQuestions') && !q('unansweredQuestions') && !q('quickLinks').textContent.includes('采纳')`);
  assert.equal(question.question_id, ask.question_id);
  assert.equal(cli(['questions', '--pending'], '', 'A').items[0].question_id, question.question_id);
  assert.equal(cli(['read-answer', reply.answer_id], '', 'A').answer.cite_id, example.article_id);
  cli(['choose-answer', question.question_id, reply.answer_id], '', 'A');
  assert.equal(cli(['question', question.question_id]).chosen.answer_id, reply.answer_id);
}
