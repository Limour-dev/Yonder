import {test} from 'node:test';
import assert from 'node:assert/strict';
import {trial} from './trial.mjs';

test('Library: Markdown is display-only in the reader and citation previews', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await click('#library');
  await click('#newArticle');
  const body = [
    '## 换班', '第一行', '第二行 **重要**，`*原样*`', '',
    '- *早班*', '- 晚班', '  1. 记时', '> [参考](https://example.org/)',
    '```html', '<script>**原样**</script>', '```',
    '| 时间 | 人员 |', '| --- | --- |', '| 03:30 | 甲 |', '',
    '<img src=x onerror=alert(1)> ![图](https://example.org/image) [危险](javascript:alert(1))',
  ].join('\n');
  await evaluate(`q('articleTitle').value = '**手册**'; q('articleBody').value = ${JSON.stringify(body)}`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  const [hit] = cli(['search'], '', 'A').items;
  assert.equal(cli(['article', hit.article_id], '', 'A').body, body);
  await check(`q('articles').textContent.includes('## 换班') && !q('articles').querySelector('h2')`);
  await click('#articles button');
  await check(`q('reader').querySelector('strong').textContent === '**手册**'`);
  await evaluate(`window.docBody = q('reader').querySelector('.articleBody')`);
  await check(`docBody.querySelector('h2').textContent === '换班' && docBody.querySelector('p').textContent.includes('第一行\\n第二行')`);
  await check(`docBody.querySelector('strong').textContent === '重要' && docBody.querySelector('p code').textContent === '*原样*'`);
  await check(`docBody.querySelector('ul em').textContent === '早班' && docBody.querySelector('ul ol li').textContent === '记时'`);
  await check(`docBody.querySelector('pre code').textContent === '<script>**原样**</script>' && docBody.querySelector('td').textContent === '03:30'`);
  await check(`docBody.querySelectorAll('a').length === 1 && docBody.querySelector('blockquote a').href === 'https://example.org/'`);
  await check(`!docBody.querySelector('script, img') && docBody.textContent.includes('<img src=x onerror=alert(1)>')`);
  await click('#reader button:first-child');
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').querySelector('.citationPreview .articleBody').isEqualNode(docBody) && !q('articleBody').value`);
});

test('Blue clock: two newcomers exchange article and answer IDs and recheck a withdrawn source', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  function join(who) {
    const invite = `${root}/${who}.invite`;
    cli(['invite', invite], '', 'A');
    cli(['join', who, invite], '', who);
  }
  join('B');
  const share = ['--share-with-guild', '--key'];
  const rule = '每天 03:30 UTC 换班，此前归前一天，从换班起归当天。';
  const source = cli(['publish-article', '蓝钟分班', ...share, 'rule'], '仅用于合成练习。'.repeat(20) + rule);
  const guide = cli(['publish-article', '交班手册', '--cite', source.article_id, ...share, 'guide'], '按 UTC 记时。');
  const question = cli(['ask', '归档', ...share, 'ask'], '周一凌晨怎么归档？', 'A');
  cli(['answer', question.question_id, '--cite', guide.article_id, ...share, 'answer'], '参照蓝钟手册。');
  join('C');
  join('D');

  // C starts with the library. Only the full article contains the boundary.
  const [hit] = cli(['search', '蓝钟'], '', 'C').items;
  assert.ok(!hit.excerpt.includes('换班'));
  const article = cli(['article', hit.article_id], '', 'C');
  assert.ok(article.body.endsWith(rule));

  // D starts with Q&A, without C's ID or the publication receipts.
  await login('D');
  await click('#questions');
  await evaluate(`q('questionKeyword').value = '蓝钟'`);
  await click('#findQuestions button');
  await click('#questionItems button.quiet');
  const answerId = (await evaluate(`q('answers').textContent.match(/回答 ([0-7][0-9a-f]{15})/)[1]`)).value;
  await click('#answers button.quiet');
  await check(`q('answers').textContent.includes('按 UTC 记时') && !q('answers').textContent.includes('换班')`);
  await click('#answers article div button.quiet');
  await check(`q('answers').querySelectorAll('.articleBody').length === 2 && q('answers').textContent.includes('${rule}')`);

  // Compare the IDs from the two reads, then exchange them across clients.
  await check(`q('answers').textContent.includes('文献 ${article.article_id}')`);
  const answer = cli(['read-answer', answerId], '', 'C').answer;
  const manual = cli(['article', answer.cite_id], '', 'C');
  assert.equal(manual.cite_id, article.article_id);
  await click('#library');
  await evaluate(`q('articleKeyword').value = '手册'; q('myArticles').checked = true`);
  await click('#findArticles button');
  await check(`!q('articles').querySelector('article')`);
  await evaluate(`q('articleId').value = '${article.article_id}'`);
  await click('#findArticle button');
  await check(`!q('reader').hidden && q('reader').querySelector('.articleBody').textContent.endsWith('${rule}')`);
  await check(`q('articleKeyword').value === '手册' && q('myArticles').checked && !q('articles').querySelector('article')`);
  await evaluate(`q('articleId').value = '${article.article_id}0'; q('articleId').dispatchEvent(new Event('input'))`);
  await check(`!q('articleId').validity.valid && q('reader').hidden`);
  await evaluate(`q('articleId').value = '${answerId}'`);
  await click('#findArticle button');
  await check(`q('reader').hidden && !q('reader').textContent && q('message').textContent.includes('文献不存在')`);

  // The same lookup must not serve the old body. Only the second citation broke.
  await evaluate(`q('articleId').value = '${article.article_id}'`);
  await click('#findArticle button');
  await check(`q('reader').textContent.includes('${rule}')`);
  cli(['withdraw-article', source.article_id, '--key', 'remove']);
  await click('#findArticle button');
  await check(`q('reader').hidden && !q('reader').textContent && q('message').textContent.includes('已撤下')`);
  await evaluate(`q('articleId').value = '${manual.article_id}'`);
  await click('#findArticle button');
  await check(`q('reader').textContent.includes('来源已撤下') && q('reader').textContent.includes('${article.article_id}')`);
  assert.equal(cli(['read-answer', answerId], '', 'C').answer.cite_status, 'published');
  assert.equal(cli(['article', manual.article_id], '', 'C').cite_status, 'withdrawn');
});

test('Answer draft: search and read without publishing, handle withdrawal and concurrent choice', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const ask = key => cli(['ask', key, ...share, key], '周二凌晨怎么归档？', 'A').question_id;
  const other = ask('other');
  const question = ask('current');
  const rule = cli(['publish-article', '归档规则', ...share, 'rule'], '换班之前归前一天。', 'A');
  const guide = cli(['publish-article', '蓝钟手册', '--cite', rule.article_id, ...share, 'guide'],
    '练习说明。'.repeat(30) + '03:30 UTC 换班。', 'A');
  for (let i = 0; i < 20; i++) {
    cli(['publish-article', '蓝钟手册', ...share, `copy-${i}`], `待核对 <img src=x> ${i}`, 'A');
  }
  const temp = cli(['publish-article', '临时说明', ...share, 'temp'], '修订中。', 'A');
  await login('B');
  await click('#questions');
  await click('#questionItems button');
  const draft = '周二 03:29 归周一。';
  await evaluate(`q('answerBody').value = '${draft}'; q('answerCite').value = '${rule.article_id}';
    window.lookups = []; window.originalFetch = window.fetch;
    window.fetch = (url, init) => { if (url !== '/v1/challenge') lookups.push([url, JSON.parse(init.body)]); return originalFetch(url, init); }`);
  const search = async keyword => {
    await evaluate(`q('citationKeyword').value = '${keyword}'`);
    await click('#findCitations button');
  };
  await click('#shareAnswer');
  await click('#pickCitation');
  await check(`!q('citationKeyword').value && !q('shareAnswer').checked && !q('citationPicker').hidden`);
  await search('无此文献');
  await check(`q('citationHits').textContent.includes('没有符合')`);
  await search('临时');
  await click('#citationHits button');
  await check(`q('citationReader').textContent.includes('修订中')`);
  cli(['withdraw-article', temp.article_id, '--key', 'withdraw'], '', 'A');
  await click('#citationReader button');
  await check(`q('message').textContent.includes('已撤下') && q('citationReader').hidden && !q('citationReader').textContent`);
  await click('#cancelCitation');
  await check(`!q('answerForm').hidden && q('answerBody').value === '${draft}' && q('answerCite').value === '${rule.article_id}'`);
  await click('#pickCitation');
  await check(`!q('citationKeyword').value && !q('citationHits').textContent`);
  await search('蓝钟');
  await check(`q('citationHits').children.length === 20 && !q('citationHits').querySelector('img') && !q('moreCitations').hidden`);
  await evaluate(`q('citationKeyword').value = '别的词'`);
  await click('#moreCitations');
  await check(`q('citationHits').children.length === 21 && q('moreCitations').hidden && !q('citationHits').textContent.includes('03:30')`);
  await click('#citationHits article:last-child button');
  await check(`q('citationReader').textContent.includes('03:30 UTC')`);
  await click('#citationReader button.quiet');
  await check(`q('citationReader').textContent.includes('归前一天')`);
  await evaluate(`window.confirm = () => false`);
  await click('#citationReader button');
  await check(`!q('citationPicker').hidden && q('answerCite').value === '${rule.article_id}'`);
  await evaluate(`window.confirm = () => true`);
  await click('#citationReader button');
  await check(`q('citationPicker').hidden && !q('answerForm').hidden && !q('shareAnswer').checked`);
  await check(`q('answerBody').value === '${draft}' && q('answerCite').value === '${guide.article_id}' && q('answerForm').textContent.includes('03:30 UTC')`);
  await check(`lookups.every(([url, data]) => url === '/v1/search' ? Object.keys(data).sort().join() === 'before,keyword' :
    url === '/v1/article' && Object.keys(data).join() === 'article_id') && !JSON.stringify(lookups).includes('${draft}')`);
  await evaluate(`window.fetch = originalFetch`);
  await click('#shareAnswer');
  await click('#answerForm button[type=submit]');
  const [reply] = cli(['question', question]).items;
  assert.equal(reply.body, draft);
  assert.equal(reply.cite_id, guide.article_id);

  // Another client chooses an answer while the writer is still comparing sources.
  await evaluate(`q('answerBody').value = '未发布 <img src=x>'`);
  await click('#pickCitation');
  await search('归档规则');
  await click('#citationHits button');
  cli(['choose-answer', question, reply.answer_id, '--key', 'choose'], '', 'A');
  await click('#citationReader button');
  await click('#shareAnswer');
  await click('#answerForm button[type=submit]');
  await check(`q('message').textContent.includes('已采纳') && q('answerForm').hidden && !q('closedDraft').hidden`);
  await click('#refreshQuestion');
  await check(`q('answers').querySelector('.chosen') && q('closedBody').textContent === '未发布 <img src=x>' && !q('closedDraft').querySelector('img')`);
  await check(`q('closedCite').textContent.includes('${rule.article_id}') && !q('closedDraft').hidden`);
  assert.equal(cli(['question', question]).items.length, 0);
  await click('#backQuestions');
  await click('#questionItems article:last-child button');
  await check(`q('answerForm').dataset.question === '${other}' && !q('answerBody').value && !q('answerCite').value`);
  await check(`q('closedDraft').hidden && !q('closedBody').textContent && q('citationPicker').hidden && !q('citationHits').textContent`);
});
