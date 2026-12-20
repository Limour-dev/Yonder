import {test} from 'node:test';
import assert from 'node:assert/strict';
import {skillClient} from './skill.mjs';
import {trial, until} from './trial.mjs';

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

test('Discussion: web and CLI exchange IDs, reply to replies, retry and withdraw independently', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  const author = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const example = cli(['publish-article', '算例', ...share, 'example'], '公开算例').article_id;
  const article = cli(['publish-article', '时区手册', ...share, 'rule'], '原文细节', 'A').article_id;
  await login('B');
  await click('#library');
  await click('#articles button');
  await check(`q('reader').textContent.includes('0 个话题')`);
  await click('#reader .discuss');
  await click('#reader .composePost');
  await evaluate(`q('discussionBody').value = '跨日反例'; q('discussionKind').value = 'challenge';
    q('discussionCiteArticle').value = '${example}'`);
  await click('#discussionForm button[type=submit]');
  await check(`!q('discussionForm').hidden && !q('shareDiscussion').validity.valid`);
  await click('#shareDiscussion');
  await evaluate(`q('discussionBody').dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`!q('shareDiscussion').checked`);
  await click('#shareDiscussion');
  await click('#discussionForm button[type=submit]');
  const [hit] = cli(['discussions', article, '--type', 'challenge'], '', 'A').items;
  const topic = hit.discussion_id;
  assert.equal(cli(['discussion', topic], '', 'A').opening.cite_article_id, example);
  const hostile = '**午夜** <img src=x onerror=alert(1)> [危险](javascript:alert(1)) ![图](https://example.org/x)';
  const reply = cli(['reply-discussion', topic, topic, ...share, 'answer'], hostile, 'A').post_id;
  await click('#library');
  await check(`q('articles').textContent.includes('1 个话题 · 1 条回复 · 最近讨论')`);
  await evaluate(`q('discussionKeyword').value = '午夜'`);
  await click('#searchDiscussions button');
  await check(`q('reader').textContent.includes('${reply}') && q('reader').textContent.includes('**午夜** <img') &&
    !q('reader').querySelector('img,script,a') && !q('reader').textContent.includes('跨日反例')`);
  await click('#reader article button');
  await check(`q('reader').textContent.includes('仅显示指定发言') && q('discussionId').value === '${reply}'`);
  await click('#articles .discuss');
  await click('#discussionList button');
  await check(`q('discussionPosts').textContent.includes('${author}（本文作者）') &&
    q('discussionPosts').querySelector('.articleBody strong').textContent === '午夜' &&
    !q('discussionPosts').querySelector('img,script,a') && !q('discussionPosts').lastElementChild.querySelector('.withdrawPost')`);
  await evaluate(`window.copied = []; Object.defineProperty(navigator, 'clipboard', {value: {writeText: id => copied.push(id)}})`);
  await click('#reader .copyId');
  await click('#discussionPosts article:last-child .copyId');
  await check(`copied.join() === '${topic},${reply}'`);
  await click('#discussionPosts article:last-child .composePost');
  await check(`q('discussionTarget').textContent.includes('${reply}') && !q('discussionBody').value && !q('discussionCiteArticle').value`);
  await evaluate(`q('discussionBody').value = '复算确认'; q('discussionCitePost').value = '${topic}';
    const send = window.fetch; window.keys = [];
    window.fetch = async (url, init) => {
      const response = await send(url, init);
      if (url === '/v1/reply-discussion' && keys.push(init.headers['Idempotency-Key']) === 1) throw Error('lost');
      return response;
    }`);
  await click('#shareDiscussion');
  await click('#discussionForm button[type=submit]');
  await check(`visible('retry')`);
  await click('#retry');
  await check(`keys.length === 2 && keys[0] && keys[0] === keys[1] && q('discussionForm').hidden`);
  const posts = cli(['discussion', topic], '', 'A').items;
  assert.equal(posts.length, 2);
  assert.equal(posts[0].reply_to_id, reply);
  assert.equal(posts[0].cite_post_id, topic);
  await check(`q('discussionPosts').querySelectorAll(':scope > article').length === 3 &&
    q('discussionPosts').textContent.includes('回复 ${author} · ${reply}')`);
  await click('#discussionPosts article:first-child .withdrawPost');
  await check(`q('reader').textContent.includes('发言已撤下') && !q('reader').textContent.includes('跨日反例')`);
  assert.equal(cli(['discussion-post', posts[0].post_id], '', 'A').post.cite_post_status, 'withdrawn');
  await click('#library');
  await check(`q('articles').textContent.includes('时区手册')`);
  await evaluate(`q('discussionId').value = '${topic}'`);
  cli(['withdraw-article', article, '--key', 'remove'], '', 'A');
  await click('#findDiscussion button');
  await check(`q('reader').textContent.includes('原文已撤下') && q('reader').textContent.includes('复算确认') &&
    q('reader').textContent.includes('引用发言 ${topic} 已撤下') && !q('reader').querySelector('.composePost') &&
    !q('books').textContent.includes('时区手册') && !q('books').textContent.includes('原文细节')`);
  await evaluate(`q('discussionKeyword').value = '午夜'`);
  await click('#searchDiscussions button');
  await check(`q('reader').textContent.includes('本页没有匹配') && !q('reader').querySelector('article')`);
  await evaluate(`window.fetch = () => Promise.reject(Error('offline'))`);
  await click('#library');
  await check(`!q('books').textContent.includes('时区手册')`);
  await evaluate(`window.fetch = send`);
  await evaluate(`q('discussionId').value = '${posts[0].post_id}'`);
  await click('#findPost');
  await check(`q('reader').textContent.includes('仅显示指定发言') && !q('reader').textContent.includes('午夜')`);
  await click('#discussionPosts .withdrawPost');
  assert.equal(cli(['discussion-post', posts[0].post_id], '', 'A').post.body, null);
  assert.equal(cli(['discussion-post', reply], '', 'A').post.body, hostile);
});

test('Discussion: a withdrawn citation invalidates the article preview and offline search snapshot', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, guild, cli} = await trial(t);
  cli(['join', 'B', `${guild}/root.invite`]);
  const share = ['--share-with-guild', '--key'];
  const book = cli(['publish-article', '讨论手册', ...share, 'book'], '手册正文').article_id;
  const source = cli(['publish-article', '旧记录', ...share, 'source'], '旧数据明细').article_id;
  const topic = cli(['discuss', book, ...share, 'open'], '如何核对？').discussion_id;
  const reply = cli(['reply-discussion', topic, topic, '--cite-article', source, ...share, 'reply'], '独立核对意见').post_id;

  await login('B');
  await click('#library');
  await click('#newArticle');
  await evaluate(`q('articleBody').value = '我的草稿'; q('citeId').value = '${source}'`);
  await click('#articleForm .previewCitation');
  await check(`q('articles').textContent.includes('旧记录') && q('articleForm').textContent.includes('旧数据明细')`);
  cli(['withdraw-article', source, '--key', 'gone']);
  await evaluate(`q('discussionId').value = '${reply}'`);
  await click('#findPost');
  await check(`q('reader').textContent.includes('引用文献 ${source} 已撤下') && q('reader').textContent.includes('独立核对意见')`);
  await check(`!q('books').textContent.includes('旧记录') && !q('books').textContent.includes('旧数据明细')`);
  await check(`q('articles').textContent.includes('讨论手册') && q('articleBody').value === '我的草稿' && q('citeId').value === '${source}'`);
  // Reading the same citation in the full topic must not dismiss a different preview.
  await evaluate(`q('citeId').value = '${book}'; q('discussionId').value = '${topic}'`);
  await click('#articleForm .previewCitation');
  await click('#findDiscussion button');
  await check(`q('reader').textContent.includes('如何核对？') && q('articleForm').textContent.includes('手册正文')`);
  await evaluate(`window.fetch = () => Promise.reject(Error('offline'))`);
  await click('#library');
  await check(`!q('articles').textContent.includes('旧记录') && !q('articles').textContent.includes('旧数据明细')`);
});

test('Discussion links: cross-article references in both directions recheck each endpoint', {timeout: 60000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, guild, cli} = ui;
  const act = readerAction(ui);
  cli(['join', 'B', `${guild}/root.invite`]);
  const share = ['--share-with-guild', '--key'];
  const other = cli(['publish-article', '独立验证', ...share, 'other'], '另文内容').article_id;
  const book = cli(['publish-article', '原题', ...share, 'book'], '原题内容').article_id;
  const cited = cli(['discuss', book, ...share, 'source'], '来源发言内容').post_id;
  const first = cli(['discuss', other, '--cite-post', cited, ...share, 'first'], '最早发言内容').post_id;
  for (let i = 0; i < 20; i++) {
    cli(['reply-discussion', first, first, '--cite-article', book, ...share, `reply${i}`], '复核');
  }
  await login('B');
  await click('#library');
  await click('#articles .discuss');
  await act('跨文献讨论');
  await check(`q('reader').textContent.includes('其他文献的讨论引用本文') &&
    q('reader').querySelectorAll('article').length === 20 && !q('reader').textContent.includes('复核')`);
  await act('继续查找更早引用');
  await check(`q('reader').querySelectorAll('article').length === 1 && q('reader').textContent.includes('${first}') &&
    !q('reader').textContent.includes('发言内容')`);
  await act(`引用发言 ${cited}`);
  await check(`q('reader').textContent.includes('来源发言内容') && q('articleId').value === '${book}'`);
  await evaluate(`q('articleId').value = '${other}'`);
  await click('#findArticle button');
  await act('引用关系');
  await act('跨文献讨论');
  await check(`q('reader').textContent.includes('本文讨论引用其他文献')`);
  cli(['withdraw-discussion-post', cited, '--key', 'gone']);
  await act('继续查找更早引用');
  await check(`q('reader').textContent.includes('本页没有跨文献引用') && !q('reader').textContent.includes('${cited}')`);
  await act('刷新至首页');
  cli(['withdraw-article', book, '--key', 'close']);
  await act(`引用文献 ${book}`);
  await check(`!q('books').textContent.includes('原题内容') && !q('reader').querySelector('article')`);
  await click('#articles .discuss');
  await act('跨文献讨论');
  await check(`q('reader').textContent.includes('本页没有跨文献引用')`);
  cli(['withdraw-article', other, '--key', 'close2']);
  await act('刷新至首页');
  await check(`q('reader').textContent.includes('不存在或已撤下') && !q('books').textContent.includes('另文内容')`);
});

test('Discussion: paragraph annotations keep the original edition and cannot revive withdrawn text', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  author(['invite', `${root}/B.invite`]);
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const original = author(['publish-article', '旧版手册', ...share, 'old'], '开篇\n\n旧段 <img src=x>').article_id;
  await login('B');
  await click('#library');
  await click('#articles button');
  await check(`q('paragraphNumber').max === '2'`);
  await evaluate(`q('paragraphNumber').value = '2'`);
  await click('#reader form button');
  await check(`q('reader').querySelector('pre').textContent === '旧段 <img src=x>' && !q('reader').querySelector('img') &&
    !q('reader').textContent.includes('开篇')`);
  await click('#reader .composePost');
  await check(`q('discussionParagraph').value === '2' && !q('discussionBody').value`);
  await evaluate(`q('discussionBody').value = '独立批注'; q('discussionParagraph').value = '3'`);
  await click('#shareDiscussion');
  await click('#discussionForm button[type=submit]');
  await check(`q('message').textContent.includes('段号超出') && !q('shareDiscussion').checked`);
  const revision = author(['publish-article', '新版', '--relation', 'revision', '--cite', original, ...share, 'new'],
    '插入\n\n新段\n\n末段').article_id;
  await evaluate(`q('discussionParagraph').value = '2'`);
  await click('#shareDiscussion');
  await click('#discussionForm button[type=submit]');
  const [hit] = author(['discussions', original]).items;
  assert.equal(hit.paragraph, 2);
  assert.equal(author(['discussions', revision]).items.length, 0);
  const topic = hit.discussion_id;
  await click('#discussionPosts article button');
  await check(`q('articleId').value === '${original}' && q('reader').querySelector('pre').textContent.includes('旧段')`);
  await evaluate(`q('discussionId').value = '${topic}'`);
  await click('#findPost');
  author(['withdraw-article', original, '--key', 'remove']);
  await click('#discussionPosts article button');
  await check(`q('message').textContent.includes('已撤下') && !q('books').textContent.includes('旧段')`);
  await evaluate(`q('discussionId').value = '${topic}'`);
  await click('#findPost');
  await check(`q('reader').textContent.includes('独立批注') && !q('reader').textContent.includes('查看原文第')`);
});

test('Discussion: filtering, late reads and drafts stay scoped to an article and reply target', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const publish = key => cli(['publish-article', '同名文献', ...share, key], key, 'A').article_id;
  const first = publish('first'), second = publish('second');
  const old = cli(['discuss', first, '--type', 'question', ...share, 'original'], '原先问题 <img src=x>');
  for (let i = 0; i < 20; i++) cli(['discuss', first, '--type', 'question', ...share, `q${i}`], `问题 ${i}`);
  const other = cli(['discuss', second, ...share, 'other'], '另一个话题');
  await login('A');
  await click('#library');
  await click('#recentDiscussions');
  await check(`q('discussionList').firstElementChild.textContent.includes('${other.discussion_id}')`);
  await evaluate(`q('discussionFilter').value = 'question'; q('discussionFilter').dispatchEvent(new Event('change'))`);
  await until(async () => (await evaluate(`!document.querySelector('main').hasAttribute('aria-busy')`)).value);
  await check(`q('discussionList').querySelectorAll('article').length === 20 && !q('discussionList').textContent.includes('另一个话题')`);
  await click('#discussionList > button');
  await check(`q('discussionFilter').value === 'question' && q('discussionList').querySelectorAll('article').length === 1 &&
    q('discussionList').textContent.includes('原先问题 <img src=x>') && !q('discussionList').querySelector('img')`);
  await evaluate(`const send = window.fetch; let release;
    const buffered = new Promise(ready => {
      window.fetch = async (url, init) => {
        const response = await send(url, init);
        if (url !== '/v1/discussion') return response;
        const result = await response.json();
        await new Promise(resolve => { release = resolve; ready(); });
        return {ok:true, status:200, json:async () => result};
      };
    });
    q('discussionList').querySelector('button').click(); buffered`);
  await click('#articles .discuss');
  await evaluate(`window.fetch = send; release(); new Promise(resolve => setTimeout(resolve, 0))`);
  await check(`q('reader').textContent.includes('另一个话题') && !q('reader').textContent.includes('原先问题')`);
  await click('#discussionList button');
  await check(`!q('reader').querySelector('.withdrawPost')`);
  await click('#reader .composePost');
  await evaluate(`q('discussionBody').value = '第二篇的草稿'; q('discussionCiteArticle').value = '${first}'`);
  await click('#shareDiscussion');
  const open = async id => {
    await evaluate(`q('discussionId').value = '${id}'; q('discussionId').dispatchEvent(new Event('input'))`);
    await click('#findDiscussion button');
  };
  await open(old.discussion_id);
  await check(`q('discussionForm').hidden && !q('shareDiscussion').checked && q('articleId').value === '${first}'`);
  await evaluate(`window.confirm = () => false`);
  await click('#reader .composePost');
  await check(`q('discussionForm').hidden`);
  await open(other.discussion_id);
  await click('#reader .composePost');
  await check(`visible('discussionForm') && q('discussionBody').value === '第二篇的草稿' && !q('shareDiscussion').checked`);
  await open(old.discussion_id);
  await evaluate(`window.confirm = () => true`);
  await click('#reader .composePost');
  await check(`!q('discussionBody').value && !q('discussionCiteArticle').value && q('discussionTarget').textContent.includes('${first}')`);
  await evaluate(`q('discussionBody').value = '第一篇的回复'`);
  await click('#shareDiscussion');
  cli(['withdraw-discussion-post', old.post_id, '--key', 'removed']);
  await click('#discussionForm button[type=submit]');
  await check(`q('message').textContent.includes('未发布') && !q('shareDiscussion').checked && q('discussionBody').value === '第一篇的回复'`);
  await open(old.discussion_id);
  await check(`q('reader').textContent.includes('发言已撤下') && !q('reader').querySelector('.composePost')`);
  await check(`q('reader').querySelector('details pre').textContent === '第一篇的回复' && q('discussionForm').hidden`);
  assert.equal(cli(['discussion', old.discussion_id]).items.length, 0);
  assert.equal(cli(['discussion', other.discussion_id]).items.length, 0);
});

test('Discussion: paging older replies rechecks both the article and the opening', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, guild, cli} = await trial(t);
  const asAuthor = (args, body) => cli(args, body, 'A');
  asAuthor(['join', 'A', `${guild}/root.invite`]);
  const share = ['--share-with-guild', '--key'];
  const article = asAuthor(['publish-article', '原文标题', ...share, 'source'], '原文内容').article_id;
  const topic = asAuthor(['discuss', article, ...share, 'start'], '首帖内容').discussion_id;
  for (let i = 0; i <= 20; i++) asAuthor(['reply-discussion', topic, topic, ...share, `r${i}`], `记录 ${i}`);
  await login('A');
  await click('#library');
  await evaluate(`q('discussionId').value = '${topic}'`);
  await click('#findDiscussion button');
  await check(`q('discussionPosts').querySelectorAll('article').length === 21 && q('reader').textContent.includes('记录 20')`);
  asAuthor(['withdraw-discussion-post', topic, '--key', 'hide']);
  asAuthor(['withdraw-article', article, '--key', 'close']);
  await click('#discussionPosts > button');
  await check(`q('discussionPosts').querySelectorAll('article').length === 2 && q('reader').textContent.includes('记录 0') &&
    !q('reader').textContent.includes('首帖内容') && !q('reader').textContent.includes('记录 20') &&
    !q('reader').querySelector('.composePost') && q('reader').textContent.includes('原文已撤下')`);
});

// Match the visible action in the reader, not an incidental position among other buttons.
function readerAction({evaluate, check}) {
  return async (label, index = 0) => {
    const button = `[...q('reader').querySelectorAll('button')].filter(b => b.textContent === '${label}')[${index}]`;
    await check(`${button}?.checkVisibility()`);
    await evaluate(`${button}.click()`);
    await until(async () => (await evaluate(`!document.querySelector('main').hasAttribute('aria-busy')`)).value);
  };
}

test('Discussion journey: offline author revises after a CLI challenge and independent Skill verification', {timeout: 60000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, root, guild, cli, stop, start} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  const a = author(['join', 'A', `${guild}/root.invite`]).member_id;
  for (const who of ['B', 'C']) author(['invite', `${root}/${who}.invite`]);
  const b = cli(['join', 'B', `${root}/B.invite`]).member_id;
  const c = cli(['join', 'C', `${root}/C.invite`], '', 'C').member_id;
  const skill = skillClient(root, 'C');
  const verify = (args, body) => JSON.parse(skill(['--full', ...args], body));
  const share = ['--share-with-guild', '--key'];
  const rule = '事件一律按 UTC 自然日归档。';
  const original = author(['publish-article', '蓝钟旧规', ...share, 'original'], `每天 03:30 UTC 换班。\n\n${rule}`).article_id;

  // A is offline. B finds the rule by title; C starts only with the topic type.
  const [book] = cli(['search', '蓝钟']).items;
  assert.equal(cli(['article', book.article_id, '--paragraph', '2']).body, rule);
  cli(['watch-article', book.article_id, '--key', 'watch']);
  const challenge = '周二凌晨 03:29 仍属周一班，为什么归周二？';
  const topic = cli(['discuss', book.article_id, '--type', 'challenge', '--paragraph', '2', ...share, 'case'], challenge).discussion_id;
  const [hit] = verify(['discussions', '--type', 'challenge']).items;
  const {article_id, discussion_id, opening} = verify(['discussion', hit.discussion_id]);
  assert.deepEqual([article_id, discussion_id, opening.author, opening.body], [original, topic, b, challenge]);
  assert.equal(verify(['article', article_id, '--paragraph', String(opening.paragraph)]).body, rule);
  const evidence = verify(['publish-article', '换班实测', ...share, 'sample'], '周二 03:29 周一班，03:30 周二班。').article_id;
  const result = '复核边界：按换班而非午夜划分。';
  const reply = verify(['reply-discussion', discussion_id, opening.post_id, '--cite-article', evidence,
    '--cite-post', opening.post_id, ...share, 'verify'], result).post_id;
  assert.deepEqual(cli(['discussion-unread', topic]).items.map(p => p.post_id), [reply]);
  assert.deepEqual(cli(['discussion-links', evidence]).items.map(p => p.post_id), [reply]);
  assert.deepEqual(cli(['search-discussions', '复核边界']).items.map(p => p.post_id), [reply]);

  // Resume on the same port so C's saved connection still works after the outage.
  await ui.open();
  const port = (await evaluate('location.port')).value;
  const outage = new Date().toISOString().replace('Z', '+00:00');
  await stop();
  await start('--port', port, '--resume-timers', '--outage-start', outage);
  await login('A');
  await click('#library');
  await click('#discussionUpdates');
  await check(`q('reader').textContent.includes('话题 ${topic} · 1 条未读')`);
  await act('从最早未读查看');
  await act('复查发言');
  await act('查看完整话题');
  await check(`q('discussionPosts').textContent.includes('${challenge}') && q('discussionPosts').textContent.includes('${result}') &&
    q('discussionPosts').textContent.includes('回复 ${b} · ${topic}') && !q('reader').querySelector('.withdrawPost')`);
  await act(`引用文献 ${evidence}`);
  await check(`q('reader').textContent.includes('03:30 周二班')`);
  await evaluate(`q('articleId').value = '${original}'`);
  await click('#findArticle button');
  await act('另发修订');
  const fixed = '每天 03:30 UTC 前归前一天，从换班起归当天。';
  await evaluate(`q('articleTitle').value = '蓝钟修订'; q('articleBody').value = '${fixed}'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  const [{revision_id}] = cli(['revision-updates']).items;
  assert.notEqual(revision_id, original);
  assert.deepEqual(cli(['article-relations', original]).items.map(r => [r.article_id, r.relation, r.author]),
    [[revision_id, 'revision', a]]);
  assert.equal(cli(['article', revision_id]).body, fixed);
  assert.deepEqual(cli(['discussions', revision_id]).items, []);

  // Fresh browser session: start with the old article ID, not a topic ID or a notice.
  await login('B');
  await click('#library');
  await evaluate(`q('articleId').value = '${original}'`);
  await click('#findArticle button');
  await check(`q('reader').textContent.includes('${rule}') && !q('reader').textContent.includes('${fixed}')`);
  await act('查看讨论');
  await act('打开话题');
  await check(`q('reader').textContent.includes('话题 ${topic}') && q('discussionPosts').textContent.includes('发言 ${reply}') &&
    q('discussionPosts').textContent.includes('${result}')`);
  author(['withdraw-article', original, '--key', 'remove']);
  await act('刷新话题');
  await check(`q('reader').textContent.includes('原文已撤下') && q('discussionPosts').textContent.includes('${challenge}') &&
    !q('reader').querySelector('.composePost') && !q('books').textContent.includes('蓝钟旧规') && !q('books').textContent.includes('${rule}')`);
  await act('撤下发言');
  await act('查看完整话题');
  await check(`q('reader').textContent.includes('引用发言 ${topic} 已撤下') && !q('books').textContent.includes('${challenge}') &&
    q('discussionPosts').textContent.includes('${result}')`);
  const frozen = verify(['discussion', topic]);
  assert.equal(frozen.article_status, 'withdrawn');
  assert.equal(frozen.opening.body, null);
  assert.equal(frozen.opening.post_id, topic);
  assert.doesNotMatch(JSON.stringify(frozen), /蓝钟旧规|一律按 UTC 自然日归档|为什么归周二/);
  const [survivor] = frozen.items;
  assert.deepEqual([survivor.post_id, survivor.author, survivor.body, survivor.reply_to_id], [reply, c, result, topic]);
  assert.deepEqual([survivor.cite_post_status, survivor.cite_article_status], ['withdrawn', 'published']);
  assert.deepEqual(verify(['search-discussions', '复核边界']).items, []);
  assert.deepEqual(verify(['discussion-links', evidence]).items, []);
  const revision = verify(['article', revision_id]);
  assert.deepEqual([revision.body, revision.cite_id, revision.cite_status], [fixed, original, 'withdrawn']);
});

test('Discussion notices: retry at the same position after restart, cross-client reads and revocation', {timeout: 30000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, root, guild, cli, stop, start} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  author(['invite', `${root}/B.invite`]);
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const article = author(['publish-article', '原文标题', ...share, 'source'], '原文内容').article_id;
  await login('B');
  await click('#library');
  await click('#articles button');
  await act('关注本文新话题和修订');
  const watch = cli(['discussion-watches']).items[0];
  await check(`q('message').textContent.includes('${watch.watch_id}')`);
  await act('关注本文新话题和修订');
  await check(`q('message').textContent.includes('已关注')`);
  const topic = author(['discuss', article, ...share, 'start'], '首帖内容').discussion_id;
  const reply = key => author(['reply-discussion', topic, topic, ...share, key], key).post_id;
  reply('unrelated');
  await click('#reader .discuss');
  await click('#discussionList button');
  await act('关注本话题回复');
  const second = reply('second');
  await click('#talk');
  await check(`q('inboxDiscussions').textContent === '讨论未读 · 2 条'`);
  await click('#inboxDiscussions');
  await check(`visible('books') && q('reader').textContent.includes('话题 ${topic} · 2 条未读')`);
  await act('从最早未读查看');
  await check(`!q('reader').textContent.includes('首帖内容') && q('reader').querySelector('article').textContent.includes('${topic}')`);
  await act('复查发言');
  await check(`q('reader').textContent.includes('首帖内容')`);
  await act('本话题未读');
  await evaluate(`window.confirm = () => false`);
  await act('确认读到这里', 1);
  assert.deepEqual(cli(['discussion-unread', topic]).items.map(p => p.post_id), [topic, second]);
  await evaluate(`window.confirm = () => true`);
  const port = (await evaluate('location.port')).value;
  const outage = new Date().toISOString().replace('Z', '+00:00');
  await stop();
  await act('确认读到这里');
  await check(`visible('retry') && document.querySelector('main').inert`);
  await start('--port', port, '--resume-timers', '--outage-start', outage);
  const later = reply('later');
  await click('#retry');
  await check(`!visible('retry') && q('reader').textContent.includes('已确认到 ${topic}') &&
    q('reader').querySelectorAll('article').length === 2`);
  assert.deepEqual(cli(['discussion-unread', topic]).items.map(p => p.post_id), [second, later]);
  cli(['mark-discussion', topic, second, '--key', 'elsewhere']);
  await act('确认读到这里');
  await check(`q('message').textContent.includes('刷新本话题未读') && !visible('retry')`);
  await click('#library');
  await check(`q('articles').textContent.includes('原文标题')`);
  await click('#discussionUpdates');
  await act('从最早未读查看');
  author(['withdraw-discussion-post', later, '--key', 'withdraw']);
  author(['withdraw-article', article, '--key', 'remove']);
  await act('刷新本话题未读');
  await check(`q('reader').textContent.includes('已确认到 ${second}') && q('reader').textContent.includes('原文已撤下') &&
    q('reader').textContent.includes('发言 ${later} · 已撤下') && !q('books').textContent.includes('原文标题')`);
  await act('复查发言');
  await check(`q('reader').textContent.includes('发言已撤下') && !q('reader').textContent.includes('later') &&
    !q('reader').textContent.includes('关注本话题回复')`);
  await act('本话题未读');
  cli(['rotate', '--credential-id', cli(['me']).credential_id]);
  await act('确认读到这里');
  await check(`q('message').textContent.includes('已失效') && !visible('retry')`);
  await act('复查发言');
  await check(`q('message').textContent.includes('已失效') && !visible('reader')`);
  assert.equal(cli(['inbox']).discussion_unread, 1);
  await login('B');
  await click('#library');
  await click('#discussionWatches');
  await check(`q('reader').textContent.includes('暂无主动关注')`);
  await click('#discussionUpdates');
  await act('从最早未读查看');
  await act('确认读到这里');
  await check(`q('reader').textContent.includes('本话题暂无未读')`);
  assert.equal(cli(['discussion-unread', topic]).read_post_id, later);
});

test('Discussion notices: author preferences, replacement watches and direct replies', {timeout: 30000}, async t => {
  const ui = await trial(t);
  const {login, click, check, root, guild, cli} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  author(['invite', `${root}/B.invite`]);
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const article = author(['publish-article', '规则', ...share, 'rule'], '细节').article_id;
  const open = key => cli(['discuss', article, ...share, key], key).discussion_id;
  await login('A');
  await click('#library');
  await click('#discussionWatches');
  await check(`q('reader').textContent.includes('讨论唤醒默认关闭')`);
  await act('关闭作者提醒');
  const muted = open('muted');
  assert.equal(author(['inbox']).discussion_unread, 0);
  await click('#articles .discuss');
  await act('关注本文新话题和修订');
  const watched = open('watched');
  await click('#discussionWatches');
  const old = author(['discussion-watches']).items[0].watch_id;
  author(['drop-discussion-watch', old, '--key', 'drop']);
  const current = author(['watch-article', article, '--key', 'again']).watch_id;
  await act('取消关注');
  await check(`q('message').textContent.includes('这次关注已失效')`);
  await act('刷新至首页');
  await check(`q('reader').textContent.includes('${current}')`);
  await act('取消关注');
  await check(`q('reader').textContent.includes('暂无主动关注')`);
  open('ignored');
  const own = author(['reply-discussion', muted, muted, ...share, 'own'], '回复').post_id;
  cli(['reply-discussion', muted, own, ...share, 'direct'], '直接回复');
  await act('开启作者提醒');
  const enabled = open('enabled');
  assert.deepEqual(author(['discussion-updates']).items.map(p => p.discussion_id), [enabled, watched, muted]);
  await click('#discussionUpdates');
  await check(`q('reader').textContent.includes('${watched}') && q('reader').textContent.includes('${muted}')`);
});

test('Discussion notices: paged watches and topics, oldest batch confirmed without skipping the tail', {timeout: 60000}, async t => {
  const ui = await trial(t);
  const {login, click, check, root, guild, cli} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  author(['invite', `${root}/B.invite`]);
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const article = author(['publish-article', '分页', ...share, 'book'], '内容').article_id;
  const topics = [];
  for (let i = 0; i <= 20; i++) {
    const topic = cli(['discuss', article, ...share, `topic${i}`], `话题 ${i}`).discussion_id;
    topics.push(topic);
    author(['watch-discussion', topic, '--key', `watch${i}`]);
  }
  const [first] = topics;
  await login('A');
  await click('#library');
  await ui.evaluate(`q('discussionKeyword').value = '话题'`);
  await click('#searchDiscussions button');
  await check(`q('reader').querySelectorAll('article').length === 20 && !q('reader').textContent.includes('${first}')`);
  await ui.evaluate(`q('discussionKeyword').value = '别的词'`);
  await act('继续搜索更早发言');
  await check(`q('reader').querySelectorAll('article').length === 1 && q('reader').textContent.includes('${first}')`);
  await click('#discussionWatches');
  await act('下一页关注');
  await check(`q('reader').querySelectorAll('article').length === 1 && q('reader').textContent.includes('${first}')`);
  await click('#discussionUpdates');
  await check(`!q('reader').textContent.includes('${first}')`);
  const replies = [];
  for (let i = 0; i < 20; i++) {
    replies.push(cli(['reply-discussion', first, first, ...share, `reply${i}`], `回复 ${i}`).post_id);
  }
  await act('下一页未读');
  await check(`q('reader').textContent.includes('话题 ${first} · 21 条未读')`);
  await act('从最早未读查看');
  await check(`q('reader').textContent.includes('还有未读') && !q('reader').textContent.includes('${replies[19]}')`);
  await act('确认读到这里', 19);
  await check(`q('reader').textContent.includes('已确认到 ${replies[18]}') && q('reader').querySelectorAll('article').length === 1 &&
    q('reader').textContent.includes('发言 ${replies[19]}')`);
  assert.equal(author(['inbox']).discussion_unread, 21);
});

test('Article relations: independent response, author revision and stable backlinks across clients', {timeout: 30000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, root, guild, cli} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  const a = author(['join', 'A', `${guild}/root.invite`]).member_id;
  author(['invite', `${root}/B.invite`]);
  const b = cli(['join', 'B', `${root}/B.invite`]).member_id;
  const share = ['--share-with-guild', '--key'];
  const original = author(['publish-article', '原文标题', ...share, 'source'], '旧版正文').article_id;
  const citation = cli(['publish-article', '普通例题', '--cite', original, ...share, 'example'], '例题正文').article_id;
  const open = async who => {
    await login(who);
    await click('#library');
    await click(`#articles [data-article="${original}"] button`);
  };
  const publish = async () => {
    await click('#shareArticle');
    await click('#articleForm button[type=submit]');
  };
  await open('B');
  await act('关注本文新话题和修订');
  await check(`!q('reader').textContent.includes('另发修订')`);
  await act('另写回应');
  await check(`q('articleRelation').value === 'response' && q('citeId').value === '${original}' &&
    q('citeId').required && !q('articleTitle').value && !q('articleBody').value && !q('shareArticle').checked`);
  await evaluate(`q('articleTitle').value = '独立回应 <img src=x>'; q('articleBody').value = '反例正文'`);
  await click('#shareArticle');
  const select = value => evaluate(`q('articleRelation').value = '${value}';
    q('articleRelation').dispatchEvent(new Event('input', {bubbles:true}))`);
  await select('revision');
  await check(`!q('shareArticle').checked`);
  await publish();
  await check(`q('message').textContent.includes('只有原作者') && !q('shareArticle').checked && !visible('retry')`);
  await select('response');
  await publish();
  const [response, cited] = author(['article-relations', original]).items;
  assert.deepEqual([response.relation, response.author, cited.relation, cited.article_id], ['response', b, 'citation', citation]);
  assert.equal(author(['article', response.article_id]).body, '反例正文');
  await open('A');
  await check(`!q('reader').textContent.includes('另写回应')`);
  await act('另发修订');
  await check(`q('articleRelation').value === 'revision' && q('citeId').value === '${original}'`);
  await evaluate(`q('articleTitle').value = '新版标题'; q('articleBody').value = '新版正文';
    const send = window.fetch; window.keys = [];
    window.fetch = async (url, init) => {
      const result = await send(url, init);
      if (url === '/v1/publish-article' && keys.push(init.headers['Idempotency-Key']) === 1) throw Error('lost');
      return result;
    }`);
  await publish();
  await check(`visible('retry')`);
  await click('#retry');
  await check(`keys.length === 2 && keys[0] && keys[0] === keys[1] && q('articleForm').hidden`);
  const [{revision_id}] = cli(['revision-updates']).items;
  assert.deepEqual(cli(['article-relations', original]).items.map(r => r.article_id), [revision_id, response.article_id, citation]);
  assert.equal(cli(['article', citation]).cite_id, original);
  await click('#articles .discuss');
  await act('引用关系');
  await check(`q('reader').textContent.includes('修订 ${original}') && q('reader').textContent.includes('原文标题') &&
    !q('reader').textContent.includes('旧版正文')`);
  await act('查看来源');
  await check(`q('reader').textContent.includes('旧版正文') && !q('reader').textContent.includes('新版正文')`);
  await act('引用关系');
  await check(`q('reader').textContent.includes('修订 · 新版标题') && q('reader').textContent.includes('回应 · 独立回应 <img src=x>') &&
    q('reader').textContent.includes('普通引用 · 普通例题') && !q('reader').querySelector('img,.articleBody') &&
    q('reader').textContent.includes('${revision_id} · 作者 ${a}') && q('reader').textContent.includes('${response.article_id} · 作者 ${b}')`);
  await act('查看后文', 1);
  await check(`q('reader').textContent.includes('回应 ${original}') && q('reader').textContent.includes('反例正文')`);
  await act('引用关系');
  author(['withdraw-article', original, '--key', 'remove']);
  await act('刷新至首页');
  await check(`q('reader').textContent.includes('${original} · 来源已撤下') && !q('reader').textContent.includes('查看来源') &&
    !q('books').textContent.includes('原文标题') && !q('books').textContent.includes('旧版正文')`);
  await act('阅读全文');
  await check(`q('reader').textContent.includes('反例正文') && q('reader').textContent.includes('来源已撤下')`);
});

test('Discussion to article: preview IDs, change post, withdraw and retry across clients', {timeout: 30000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, root, guild, cli} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  author(['invite', `${root}/B.invite`]);
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const source = author(['publish-article', '原题', ...share, 'source'], '原题正文').article_id;
  const topic = author(['discuss', source, ...share, 'topic'], '首帖正文').post_id;
  const reply = author(['reply-discussion', topic, topic, ...share, 'reply'], '回复正文').post_id;
  await login('B');
  await click('#library');
  await click('#articles .discuss');
  await act('打开话题');
  await act('据此写文献', 1);
  await check(`visible('articleForm') && q('citeId').readOnly && q('citeId').value === '${source}' &&
    q('articlePostId').value === '${reply}' && !q('articleTitle').value && !q('articleBody').value &&
    !q('articleRelation').value && !q('shareArticle').checked && !q('articleForm').textContent.includes('回复正文')`);
  assert.equal(cli(['search', '--mine']).items.length, 0);
  await evaluate(`q('articleTitle').value = '新题'; q('articleBody').value = '新解'; window.confirm = () => false`);
  await click('#shareArticle');
  await act('据此写文献');
  await check(`q('articlePostId').value === '${reply}'`);
  await evaluate('window.confirm = () => true');
  await act('据此写文献');
  await check(`q('articlePostId').value === '${topic}' && !q('shareArticle').checked && q('articleBody').value === '新解'`);
  await click('#articleForm .previewCitation');
  author(['withdraw-discussion-post', topic, '--key', 'gone']);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('message').textContent.includes('来源发言或原文已撤下') && !visible('retry') &&
    !q('reader').textContent.includes('首帖正文') && !q('articleForm').textContent.includes('原题正文') &&
    !q('shareArticle').checked && q('articleBody').value === '新解'`);
  assert.equal(cli(['search', '--mine']).items.length, 0);
  await click('#unlinkPost');
  await check(`!q('citeId').readOnly && !q('articlePostId').value && q('citeId').value === '${source}'`);
  await evaluate(`q('discussionId').value = '${reply}'`);
  await click('#findPost');
  await act('据此写文献');
  await evaluate(`const send = window.fetch; window.keys = [];
    window.fetch = async (url, init) => {
      const result = await send(url, init);
      if (url === '/v1/publish-article' && keys.push(init.headers['Idempotency-Key']) === 1) throw Error('lost');
      return result;
    }`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`visible('retry')`);
  const [{article_id}] = author(['article-relations', source]).items;
  const article = author(['article', article_id]);
  assert.deepEqual([article.cite_post_id, article.body, article.cite_post_status], [reply, '新解', 'published']);
  author(['withdraw-discussion-post', reply, '--key', 'gone2']);
  await click('#retry');
  await check(`keys.length === 2 && keys[0] === keys[1] && !q('articlePostId').value && !q('citeId').readOnly`);
  assert.equal(cli(['search', '--mine']).items.length, 1);
  await click('#articles button');
  await check(`q('reader').textContent.includes('来源发言 ${reply} 已撤下') && !q('reader').textContent.includes('回复正文')`);
  await act('引用关系');
  await check(`q('reader').textContent.includes('来源发言 ${reply} 已撤下')`);
  await act('查看来源');
  await act('引用关系');
  await check(`q('reader').textContent.includes('来源发言 ${reply} 已撤下') && !q('reader').textContent.includes('回复正文')`);
});

test('Article draft: switching sources and withdrawal after preview cannot silently change publication', {timeout: 30000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, guild, cli} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  const publish = key => author(['publish-article', key, '--share-with-guild', '--key', key], `正文 ${key}`).article_id;
  const first = publish('first'), second = publish('second');
  await login('A');
  await click('#library');
  await click('#articles button');
  await act('另发修订');
  await evaluate(`q('articleTitle').value = '独立标题'; q('articleBody').value = '独立正文'; window.confirm = () => false`);
  await click('#shareArticle');
  await click('#articles article:last-child button');
  await act('引用并写文献');
  await check(`q('articleRelation').value === 'revision' && q('citeId').value === '${second}'`);
  await evaluate(`window.confirm = () => true`);
  await act('引用并写文献');
  await check(`!q('articleRelation').value && !q('citeId').required && q('citeId').value === '${first}' && !q('shareArticle').checked`);
  await act('另发修订');
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').textContent.includes('正文 first')`);
  author(['withdraw-article', first, '--key', 'gone']);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('message').textContent.includes('已撤下') && !q('books').textContent.includes('正文 first') &&
    q('articleBody').value === '独立正文' && !q('shareArticle').checked && q('citeId').value === '${first}'`);
  await evaluate(`q('citeId').value = ''`);
  await check(`!q('citeId').validity.valid`);
  assert.deepEqual(author(['search']).items.map(a => a.article_id), [second]);
  await click('#articles button');
  author(['withdraw-article', second, '--key', 'gone-too']);
  await act('引用关系');
  await check(`q('message').textContent.includes('已撤下') && !visible('reader') && !q('books').textContent.includes('正文 second')`);
});

test('Revision notices: paged backlinks, explicit per-article confirmation and concurrent changes', {timeout: 60000}, async t => {
  const ui = await trial(t);
  const {login, click, check, evaluate, root, guild, cli} = ui;
  const act = readerAction(ui);
  const author = (args, body) => cli(args, body, 'A');
  author(['join', 'A', `${guild}/root.invite`]);
  author(['invite', `${root}/B.invite`]);
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const source = author(['publish-article', '原文标题', ...share, 'original'], '旧版正文').article_id;
  cli(['watch-article', source, '--key', 'watch']);
  author(['discuss', source, ...share, 'topic'], '首帖');
  const versions = [];
  for (let i = 0; i <= 20; i++) {
    versions.push(author(['publish-article', `版本 ${i}`, '--cite', source, '--relation', 'revision', ...share, `rev${i}`],
      `独立正文 ${i}`).article_id);
  }
  await login('B');
  await click('#library');
  await evaluate(`q('articleId').value = '${source}'`);
  await click('#findArticle button');
  await act('引用关系');
  await check(`q('reader').querySelectorAll('article').length === 20 && !q('reader').textContent.includes('${versions[0]}')`);
  await act('下一页反向引用');
  await check(`q('reader').querySelectorAll('article').length === 1 && q('reader').textContent.includes('${versions[0]}')`);
  await click('#talk');
  await check(`q('inboxRevisions').textContent === '修订未读 · 21 篇' && q('inboxDiscussions').textContent === '讨论未读 · 1 条'`);
  await click('#inboxRevisions');
  await check(`visible('books') && q('reader').querySelectorAll('article').length === 20 && !q('reader').textContent.includes('独立正文')`);
  await act('下一页修订');
  await check(`q('reader').querySelectorAll('article').length === 1 && q('reader').textContent.includes('${versions[0]}')`);
  await act('查看修订');
  await check(`q('reader').textContent.includes('独立正文 0')`);
  assert.equal(cli(['inbox']).revision_unread, 21);
  await click('#revisionUpdates');
  await evaluate(`window.confirm = () => false`);
  await act('确认这一篇');
  assert.equal(cli(['inbox']).revision_unread, 21);
  await evaluate(`window.confirm = () => true`);
  await act('确认这一篇', 1);
  assert.deepEqual(cli(['revision-updates']).items.map(n => n.revision_id), versions.filter((_, i) => i !== 19).reverse());
  cli(['mark-revision', versions[20], '--key', 'elsewhere']);
  await act('确认这一篇');
  await check(`!visible('retry') && q('message').textContent.includes('刷新「修订未读」')`);
  author(['withdraw-article', versions[18], '--key', 'withdraw-version']);
  author(['withdraw-article', source, '--key', 'withdraw-source']);
  await act('刷新至首页');
  await check(`q('reader').querySelectorAll('article').length === 18 && q('reader').textContent.includes('${source} · 来源已撤下') &&
    !q('reader').textContent.includes('${versions[18]}')`);
  await act('引用关系');
  await check(`q('reader').textContent.includes('修订 ${source} · 来源已撤下')`);
  await click('#revisionUpdates');
  await act('确认这一篇');
  const inbox = cli(['inbox']);
  assert.equal(inbox.revision_unread, 17);
  assert.equal(inbox.discussion_unread, 1);
});
