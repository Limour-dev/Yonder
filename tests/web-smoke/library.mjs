import {test} from 'node:test';
import assert from 'node:assert/strict';
import {skillClient} from './skill.mjs';
import {trial, until} from './trial.mjs';

test('Guest library: fresh HTML, independent profile, search, sharing, history and member recheck',
  {timeout: 60000}, async t => {
    const {clients: [guest, friend], guild, root, cli, start, stop} = await trial(t, [], ['firefox', 'firefox']);
    const {member_id: author} = cli(['join', 'internal-author', `${guild}/root.invite`]);
    cli(['invite', `${root}/reader.invite`]);
    const reader = (args, body = '') => cli(args, body, 'A');
    reader(['join', 'internal-reader', `${root}/reader.invite`]);
    const share = ['--share-with-guild', '--key'];
    const source = cli(['publish-article', 'internal-source', ...share, 'source'], 'needle').article_id;
    const title = 'Guide <img src="/private">';
    const article = cli(['publish-article', title, '--cite', source, ...share, 'book'],
      ['## Needle', '```', 'x'.repeat(260), '```', 'a | b', '---|---', '1 | 2',
        '', '<script>window.bad=true</script> ![photo](https://example.invalid/x)'].join('\n')).article_id;
    cli(['discuss', article, ...share, 'talk'], 'internal-comment');
    cli(['article-access', article, '--share-with-guests', '--key', 'open']);
    const revision = cli(['publish-article', 'internal-revision', '--relation', 'revision', '--cite', article,
      ...share, 'revision'], 'needle').article_id;
    // Only one grant from this author. Another member's results push it onto page two.
    for (let i = 0; i < 20; i++) {
      const {article_id} = reader(['publish-article', `Index ${i}`, ...share, `index${i}`], 'needle');
      reader(['article-access', article_id, '--share-with-guests', '--key', `grant${i}`]);
    }
    const noPrivateData = `!['internal-', '${author}', '${source}', '${revision}'].some(s => document.body.textContent.includes(s))`;
    const path = `/library/${article}`;
    const waitFor = (client, expression) => until(async () => {
      try { return (await client.evaluate(`document.readyState === 'complete' && !document.body.hidden && (${expression})`)).value; }
      catch (error) {
        if (!/context|realm|navigat/i.test(error.message)) throw error;
      }
    });
    await guest.viewport(360);
    await guest.open();
    await guest.evaluate(`q('guestLibrary').click()`);
    await waitFor(guest, `location.pathname === '/library' && !!document.querySelector('#searchBooks input')`);
    await guest.evaluate(`document.querySelector('#searchBooks input').value = 'needle';
      document.querySelector('#searchBooks button').click()`);
    await waitFor(guest, `location.search === '?q=needle'`);
    await guest.check(`document.querySelectorAll('article').length === 20 && ${noPrivateData}`);
    await guest.evaluate(`document.querySelector('[rel=next]').click()`);
    await waitFor(guest, `location.search.startsWith('?q=needle&before=')`);
    const page = (await guest.evaluate('location.search')).value;
    await guest.check(`document.querySelectorAll('article').length === 1 && ${noPrivateData}`);
    await guest.evaluate(`document.querySelector('article a').click()`);
    await waitFor(guest, `location.pathname === '${path}' && !!document.querySelector('.articleBody table')`);
    await guest.check(`document.title.startsWith(${JSON.stringify(title)}) && !window.bad && !document.querySelector('img') &&
      ${noPrivateData} &&
      document.documentElement.scrollWidth <= innerWidth && !performance.getEntriesByType('resource').some(r =>
        /app\\.js|identity|wallet|market|chat|lobby|\\/v1\\/|private|example\\.invalid/.test(r.name))`);
    await guest.evaluate(`Object.defineProperty(navigator, 'clipboard', {value: {writeText: text => window.copied = text}});
      document.querySelector('.copyLink').click()`);
    await guest.check(`copied === location.origin + '${path}'`);
    const copied = new URL((await guest.evaluate('copied')).value);
    await friend.open(copied.pathname.slice(1));
    await friend.check(`location.href === '${copied.href}' && document.querySelector('.articleBody h2').textContent === 'Needle'`);
    // Open a second browsing context without carrying a member session into it.
    await guest.evaluate(`window.tab = window.open(location.href, '_blank'); void 0`);
    await waitFor(guest, `tab?.document.querySelector('.articleBody h2')?.textContent === 'Needle'`);
    await guest.evaluate('tab.close()');
    await guest.evaluate('history.back()');
    await waitFor(guest, `location.search === '${page}' && document.querySelector('input')?.value === 'needle'`);
    cli(['article-access', article, '--guild-only', '--key', 'close']);
    await guest.evaluate('history.forward()');
    await waitFor(guest, `location.pathname === '${path}' && document.title.includes('不可用')`);
    await guest.check(`!document.body.innerText.includes('Needle')`);
    await guest.evaluate('history.back()');
    await waitFor(guest, `location.search === '${page}' && !document.querySelector('article')`);
    await friend.evaluate('location.reload()');
    await waitFor(friend, `document.title.includes('不可用')`);
    await friend.evaluate(`document.querySelector('#memberLogin').click()`);
    await waitFor(friend, `document.querySelector('#returning')?.open`);
    await friend.evaluate(`window.q = id => document.getElementById(id)`);
    await friend.upload('key', `${root}/A/member.key`);
    await friend.click('#enter');
    await friend.check(`location.pathname === '${path}' && !location.search && q('reader').textContent.includes('仅公会') &&
      q('reader').textContent.includes('${source}') && q('reader').textContent.includes('Needle')`);
    await friend.click('#reader a');
    await friend.evaluate(`q('articleKeyword').value = 'Guide'`);
    await friend.click('#findArticles button');
    await friend.check(`location.pathname === '/library' && !location.search && q('articles').querySelector('a').href === '${copied.href}'`);
    await friend.click('#articles a');
    await friend.check(`location.pathname === '${path}' && document.title.startsWith('Guide')`);
    await friend.evaluate('history.back()');
    await waitFor(friend, `location.pathname === '/library' && q('articleKeyword').value === 'Guide' && !!q('articles').querySelector('a')`);
    await friend.evaluate('history.forward()');
    await waitFor(friend, `location.pathname === '${path}' && q('reader').textContent.includes('Needle')`);
    await friend.click('#board');
    await friend.check(`location.pathname === '/' && !q('guild').hidden`);

    cli(['article-access', article, '--share-with-guests', '--key', 'reopen']);
    await stop();
    await start();
    await guest.open(path.slice(1));
    await guest.check(`document.querySelector('.articleBody h2').textContent === 'Needle' && ${noPrivateData}`);
    await guest.open(`library/${revision}`);
    await guest.check(`document.title.includes('不可用') && ${noPrivateData}`);
    cli(['withdraw-article', article, '--key', 'withdraw']);
    await guest.open(path.slice(1));
    await guest.check(`document.title.includes('不可用') && !document.querySelector('article')`);
    assert.equal(reader(['article', revision]).guest_readable, false);
  });

test('Guest library paging uses only visible hits and keeps the search cursor on return', {timeout: 60000}, async t => {
  const {open, evaluate, check, login, click, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`]);
  const ids = [];
  for (let i = 0; i < 22; i++) {
    const {article_id} = cli(['publish-article', `page ${i}`, '--share-with-guild', '--key', `page${i}`], 'a&b');
    if (i !== 10) {
      cli(['article-access', article_id, '--share-with-guests', '--key', `share${i}`]);
      ids.push(article_id);
    }
  }
  await open('library?q=a%26b');
  await check(`document.querySelectorAll('article').length === 20 && !document.body.innerText.includes('page 10')`);
  const next = (await evaluate(`document.querySelector('[rel=next]').getAttribute('href')`)).value;
  assert.equal(next, `/library?q=a%26b&before=${ids[1]}`);
  await open(next.slice(1));
  await check(`document.querySelectorAll('article').length === 1 && document.querySelector('article a').textContent === 'page 0'`);
  await evaluate(`document.querySelector('article a').click()`);
  await until(async () => (await evaluate(`location.pathname === '/library/${ids[0]}' && document.readyState === 'complete'`)).value);
  await evaluate('history.back()');
  await until(async () => (await evaluate(`location.pathname + location.search === '${next}' &&
    !document.body?.hidden && document.querySelector('article a')?.textContent === 'page 0'`)).value);
  await login('B');
  await click('#library');
  await click('#moreArticles');
  await click('#articles a');
  await click('#reader a');
  await check(`q('articles').childElementCount === 2 && q('articles').querySelector('a').textContent === 'page 1'`);
});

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
  await evaluate(`q('articleTitle').value = '新题'; q('articleBody').value = '独立整理';
    const send = window.fetch; window.keys = [];
    window.fetch = async (url, init) => {
      const response = await send(url, init);
      if (url === '/v1/publish-article' && keys.push(init.headers['Idempotency-Key']) === 1) throw Error('lost');
      return response;
    }`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`visible('retry') && q('articleBody').value === '独立整理'`);
  await click('#retry');
  await check(`keys.length === 2 && keys[0] && keys[0] === keys[1] && q('articleForm').hidden`);
  const links = cli(['article-relations', hit.article_id], '', 'A').items;
  assert.deepEqual(links.map(r => r.relation), ['citation']);
  assert.equal(cli(['article', links[0].article_id], '', 'A').body, '独立整理');
});

test('Guest access: author confirmation, lost receipt, cross-device close and fresh status', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const id = cli(['publish-article', 'book', '--share-with-guild', '--key', 'book'], 'text').article_id;
  await login('A');
  await click('#library');
  await click('#articles button');
  await check(`q('reader').textContent.includes('仅公会') && !q('reader').querySelector('.guestAccess')`);
  await login('B');
  await click('#library');
  await click('#articles button');
  await evaluate(`window.confirm = msg => {window.warning = msg; return false}`);
  await click('#reader .guestAccess');
  await check(`warning.includes('${id}') && warning.includes('标题、全文') && warning.includes('副本无法收回')`);
  assert.equal(cli(['article', id]).guest_readable, false);
  await evaluate(`window.confirm = () => true; window.keys = []; const send = window.fetch;
    window.fetch = async (url, init) => {
      const response = await send(url, init);
      if (url === '/v1/article-access' && keys.push(init.headers['Idempotency-Key']) === 1) throw Error('lost');
      return response;
    }`);
  await click('#reader .guestAccess');
  await check(`visible('retry')`);
  assert.equal(cli(['article', id]).guest_readable, true);
  cli(['article-access', id, '--guild-only', '--key', 'close']);
  await click('#retry');
  await check(`keys.length === 2 && keys[0] && keys[0] === keys[1] && q('reader').textContent.includes('仅公会')`);
  await click('#reader .guestAccess');
  await check(`['articles','reader'].every(id => q(id).textContent.includes('游客可读'))`);
  await click('#reader .guestAccess');
  await check(`['articles','reader'].every(id => q(id).textContent.includes('仅公会'))`);
  assert.equal(cli(['article', id]).guest_readable, false);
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

  // D finds the answer with the CLI and follows its source by ID in the browser.
  const answerId = cli(['questions', '蓝钟'], '', 'D').items[0].matched_answer_id;
  await login('D');
  await check(`!q('qa') && !q('questionReminder') && !q('questions')`);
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

test('Discussion: web and CLI exchange IDs, reply to replies, retry and withdraw independently', {timeout: 30000}, async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  const author = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const share = ['--share-with-guild', '--key'];
  const article = cli(['publish-article', '时区手册', ...share, 'rule'], '原文细节', 'A').article_id;
  await login('B');
  await click('#library');
  await click('#articles button');
  await check(`q('reader').textContent.includes('0 个话题')`);
  await click('#reader .discuss');
  await click('#reader .composePost');
  await evaluate(`q('discussionBody').value = '跨日反例'; q('discussionKind').value = 'challenge'`);
  await click('#discussionForm button[type=submit]');
  await check(`!q('discussionForm').hidden && !q('shareDiscussion').validity.valid`);
  await click('#shareDiscussion');
  await evaluate(`q('discussionBody').dispatchEvent(new Event('input', {bubbles:true}))`);
  await check(`!q('shareDiscussion').checked`);
  await click('#shareDiscussion');
  await click('#discussionForm button[type=submit]');
  const [hit] = cli(['discussions', article, '--type', 'challenge'], '', 'A').items;
  const topic = hit.discussion_id;
  assert.equal(cli(['discussion', topic], '', 'A').opening.body, '跨日反例');
  const hostile = '**午夜** <img src=x onerror=alert(1)> [危险](javascript:alert(1)) ![图](https://example.org/x)';
  const reply = cli(['reply-discussion', topic, topic, ...share, 'answer'], hostile, 'A').post_id;
  await click('#library');
  await check(`q('articles').textContent.includes('1 个话题 · 1 条回复 · 最近讨论')`);
  assert.equal(cli(['search-discussions', '午夜']).items[0].post_id, reply);
  await evaluate(`q('discussionId').value = '${reply}'`);
  await click('#findPost');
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
  await check(`q('discussionTarget').textContent.includes('${reply}') && !q('discussionBody').value && !q('discussionCiteArticle')`);
  await evaluate(`q('discussionBody').value = '复算确认';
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
  await check(`q('discussionPosts').querySelectorAll(':scope > article').length === 3 &&
    q('discussionPosts').textContent.includes('回复 ${author} · ${reply}')`);
  await click('#discussionPosts article:first-child .withdrawPost');
  await check(`q('reader').textContent.includes('发言已撤下') && !q('reader').textContent.includes('跨日反例')`);
  assert.equal(cli(['discussion-post', posts[0].post_id], '', 'A').post.body, '复算确认');
  await click('#library');
  await check(`q('articles').textContent.includes('时区手册')`);
  await evaluate(`q('discussionId').value = '${topic}'`);
  cli(['withdraw-article', article, '--key', 'remove'], '', 'A');
  await click('#findDiscussion button');
  await check(`q('reader').textContent.includes('原文已撤下') && q('reader').textContent.includes('复算确认') &&
    q('reader').textContent.includes('发言已撤下') && !q('reader').querySelector('.composePost') &&
    !q('books').textContent.includes('时区手册') && !q('books').textContent.includes('原文细节')`);
  assert.deepEqual(cli(['search-discussions', '午夜']).items, []);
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

test('Discussion: paging, late reads and drafts stay scoped to an article and reply target', {timeout: 30000}, async t => {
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
  await click('#articles article:last-child .discuss');
  await check(`q('discussionList').querySelectorAll('article').length === 20 && !q('discussionList').textContent.includes('另一个话题')`);
  await click('#discussionList > button');
  await check(`q('discussionList').querySelectorAll('article').length === 1 &&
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
  await evaluate(`q('discussionBody').value = '第二篇的草稿'`);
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
  await check(`!q('discussionBody').value && q('discussionTarget').textContent.includes('${first}')`);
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
  await check(`q('reader').textContent.includes('引用文献 ${evidence}') && q('reader').textContent.includes('批注第 2 段')`);
  await evaluate(`q('articleId').value = '${evidence}'`);
  await click('#findArticle button');
  await check(`q('reader').textContent.includes('03:30 周二班')`);
  await evaluate(`q('articleId').value = '${original}'`);
  await click('#findArticle button');
  const fixed = '每天 03:30 UTC 前归前一天，从换班起归当天。';
  author(['publish-article', '蓝钟修订', '--relation', 'revision', '--cite', original, ...share, 'fixed'], fixed);
  const [{revision_id}] = cli(['revision-updates']).items;
  assert.notEqual(revision_id, original);
  assert.deepEqual(cli(['article-relations', original]).items.map(r => [r.article_id, r.relation, r.author]),
    [[revision_id, 'revision', a]]);
  assert.equal(cli(['article', revision_id]).body, fixed);
  assert.deepEqual(cli(['discussions', revision_id]).items, []);

  // Fresh browser session: start with the old article ID, not a topic ID or a notice.
  await login('B');
  await click('#talk');
  await check(`q('inboxRevisions').textContent.includes('1 篇') && q('inboxRevisions').textContent.includes('revision-updates')`);
  await click('#library');
  await check(`!q('revisionUpdates') && !q('articleRelation') && !q('discussionFilter')`);
  await click('#articles button');
  await check(`q('reader').textContent.includes('修订 ${original}') && q('reader').textContent.includes('${fixed}')`);
  assert.equal(cli(['inbox']).revision_unread, 1);
  cli(['mark-revision', revision_id, '--key', 'seen']);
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
  cli(['watch-article', article, '--key', 'book']);
  const topic = author(['discuss', article, ...share, 'start'], '首帖内容').discussion_id;
  const reply = key => author(['reply-discussion', topic, topic, ...share, key], key).post_id;
  reply('unrelated');
  cli(['watch-discussion', topic, '--key', 'thread']);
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
  assert.deepEqual(cli(['discussion-watches']).items, []);
  await click('#discussionUpdates');
  await act('从最早未读查看');
  await act('确认读到这里');
  await check(`q('reader').textContent.includes('本话题暂无未读')`);
  assert.equal(cli(['discussion-unread', topic]).read_post_id, later);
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
  const watches = author(['discussion-watches']);
  assert.equal(author(['discussion-watches', '--before', String(watches.next_before)]).items[0].discussion_id, first);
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
  await act('引用并写文献');
  await evaluate(`q('articleTitle').value = '独立标题'; q('articleBody').value = '独立正文'; window.confirm = () => false`);
  await click('#shareArticle');
  await click('#articles article:last-child button');
  await act('引用并写文献');
  await check(`q('citeId').value === '${second}'`);
  await evaluate(`window.confirm = () => true`);
  await act('引用并写文献');
  await check(`!q('citeId').required && q('citeId').value === '${first}' && !q('shareArticle').checked`);
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').textContent.includes('正文 first')`);
  author(['withdraw-article', first, '--key', 'gone']);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('message').textContent.includes('已撤下') && !q('books').textContent.includes('正文 first') &&
    q('articleBody').value === '独立正文' && !q('shareArticle').checked && q('citeId').value === '${first}'`);
  await evaluate(`q('citeId').value = 'invalid'; q('citeId').dispatchEvent(new Event('input'))`);
  await click('#articleForm .previewCitation');
  await check(`!q('citeId').validity.valid && q('message').textContent.includes('16 位文献 ID')`);
  assert.deepEqual(author(['search']).items.map(a => a.article_id), [second]);
  await click('#articles button');
  author(['withdraw-article', second, '--key', 'gone-too']);
  await act('撤下文献');
  await check(`q('message').textContent.includes('已撤下') && !visible('reader') && !q('books').textContent.includes('正文 second')`);
});
