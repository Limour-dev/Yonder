import {test} from 'node:test';
import {trial, until} from './trial.mjs';
import {tradeRoles} from './journey/roles.mjs';
import {collaborate} from './journey/collaboration.mjs';
import {subcontract} from './journey/subcontract.mjs';
import {shareLessons} from './journey/citations.mjs';
import {resolveDisputes} from './journey/disputes.mjs';
import {checkRetakes} from './journey/retakes.mjs';

// Keep one trial: later steps rely on earlier jobs, balances and the current browser page.
test('Web ↔ CLI: both roles, lost response, private text, directed offers, timed subcontracting and library citations', {timeout: 90000}, async t => {
  const clients = await trial(t);
  const balance = who => clients.cli(['wallet'], '', who).available_g;
  const members = await tradeRoles(clients);
  await collaborate(clients, members);
  await subcontract(clients, members.key, balance);
  await shareLessons(clients);
  await resolveDisputes(clients, members);
  await checkRetakes(clients, balance);
});

test('A verified member.key overrides the selection without changing the next join', async t => {
  const {cli, guild, login, click, check, evaluate, open} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const origin = (await evaluate(`q('siteOrigin').textContent`)).value;
  await click('#resetApi');
  await check(`q('guestLibrary').hash === '#api=yonder.limour.top'`);
  await login('A');
  await check(`!q('guild').hidden && q('siteLabel').textContent === '${origin}'`);
  await open();
  await check(`q('siteOrigin').textContent === 'https://yonder.limour.top'`);
  await evaluate(`q('apiOrigin').value = 'https://name:secret@guild.invalid/path'`);
  await click('#connection button');
  await check(`q('message').textContent.includes('HTTPS') && !q('genesisNotice').hidden`);
  await check(`(async () => {
    const {createMember, loadMember} = await import('./identity.js');
    const other = 'https://other.invalid:8443';
    const locked = await createMember('test', other);
    if ((await loadMember(locked, 'test')).origin !== other) return false;
    const doc = JSON.parse(await createMember('', other));
    doc.extensions.connection.origin = 'https://changed.invalid';
    return loadMember(JSON.stringify(doc), '').then(() => false, () => true);
  })()`);
});

// Exercise a signed upload and independently authorized member and guest downloads.
test('A long article is one Markdown document for both the author and a guest', async t => {
  const {cli, guild, login, click, check, evaluate, open} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await click('#library');
  await click('#newArticle');
  await evaluate(`q('articleTitle').value = '夜航';
    q('articleBody').value = '开头\\n\\n~~~\\n' + '海🌏'.repeat(10000) + '<img>\\n~~~\\n\\n**尾声**'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await click('#articles button');
  await check(`visible('reader') && !visible('articles') && !visible('moreArticles')`);
  const complete = `document.querySelector('.articleBody code')?.textContent === '海🌏'.repeat(10000) + '<img>' &&
    document.querySelector('.articleBody strong')?.textContent === '尾声' && !document.querySelector('img')`;
  await check(complete);
  await click('#reader .guestAccess');
  const path = (await evaluate('location.pathname.split("/").pop() + location.search')).value;
  const article = new URLSearchParams(path.split('?')[1]).get('article');
  await open(path);
  await until(async () => (await evaluate(complete)).value);
  await open('guest.html?q=夜航');
  await until(async () => (await evaluate(`document.querySelector('#results a')?.pathname + document.querySelector('#results a')?.search === '/tools/yonder/${path}'`)).value);
  cli(['article-access', article, '--guild-only'], '', 'A');
  await open(path);
  await until(async () => (await evaluate(`q('results').textContent.includes('文献不可用')`)).value);
  await open((await evaluate(`q('memberLogin').search`)).value);
  await check(`visible('key') && q('enter').textContent.includes('重查图书馆') && location.pathname + location.search === '/tools/yonder/${path}'`);
});

test('Discussion posts and replies open as complete Markdown, together or separately', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['publish-article', '夜航'], '航线', 'A');
  await login('A');
  await click('#library');
  await click('#articles .discuss');
  for (const label of ['首帖', '回复']) {
    await click('#reader .composePost');
    await evaluate(`q('discussionBody').value = '~~~\\n' + '海🌏'.repeat(10000) + '${label}\\n~~~'`);
    await click('#shareDiscussion');
    await click('#discussionForm button[type=submit]');
  }
  await check(`[...q('discussionPosts').querySelectorAll('code')].map(n => n.textContent).join('') ===
    '海🌏'.repeat(10000) + '首帖' + '海🌏'.repeat(10000) + '回复'`);
  await evaluate(`window.downloads = []; window.inFlight = window.peak = 0;
    const realFetch = window.fetch;
    window.fetch = async (url, init) => {
      if (!String(url).endsWith('/original')) return realFetch(url, init);
      downloads.push(JSON.parse(init.body).source);
      peak = Math.max(peak, ++inFlight);
      try { return await realFetch(url, init); } finally { --inFlight; }
    };`);
  await click('#articles .discuss');
  await click('#discussionList button');
  await check(`q('discussionPosts').textContent.includes('节选') && downloads.length === 0`);
  await click('#discussionPosts article button');
  await check(`downloads.length === 1 && q('discussionPosts').querySelector('code').textContent.endsWith('首帖')`);
  const {post_id} = cli(['search-discussions', '回复'], '', 'A').items[0];
  await evaluate(`q('discussionId').value = '${post_id}'`);
  await click('#findPost');
  await check(`q('discussionPosts').querySelector('code').textContent === '海🌏'.repeat(10000) + '回复'`);
  await check(`downloads.length === 2 && new Set(downloads).size === 2`);
  await click('#articles .discuss');
  await click('#discussionList button:nth-of-type(2)');
  await check(`downloads.length === 4 && peak === 2 && q('discussionPosts').querySelectorAll('code').length === 2`);
});


test('Footnotes lead to the cited paragraphs and back to the later work', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const first = cli(['publish-article', '排班表'], '不同的段落\n\n[阿澄] <img src=x>', 'A').article_id;
  const last = cli(['publish-article', '航海日志'], '一场海难', 'A').article_id;
  await login('A');
  await click('#library');
  await click('#newArticle');
  await evaluate(`q('articleTitle').value = '灯塔'; q('articleBody').value = '这一格仍然空着';
    q('citeId').value = '${last}\\n${first} 2'`);
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').querySelectorAll('details').length === 2 &&
    q('articleForm').textContent.includes('阿澄') && !q('articleForm').textContent.includes('不同的段落')`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await click(`#articles [data-article="${first}"] button`);
  await click('#reader .backlinks');
  await check(`q('reader').textContent.includes('灯塔') && q('reader').textContent.includes('第 2 段')`);
  await click('#reader .later a');
  await click('#reader .pinpoint');
  await check(`q('reader').querySelector('pre').textContent === '[阿澄] <img src=x>' && !q('reader').querySelector('img')`);
});


test('A question leads to two readings and a later correction without replacing either paragraph', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const log = cli(['publish-article', '交接册 <img>'], '前言\n\n乙栏是签名。', 'A').article_id;
  const reply = cli(['publish-article', '异读', '--cite', log, '--relation', 'response'], '乙栏是推测。', 'B').article_id;
  cli(['publish-article', '那夜谁守塔？', '--cite', reply, '--paragraph', '1', '--cite', log, '--paragraph', '2'],
    '先看异议 [1]，再看最早的解释 [2]。', 'A');
  cli(['publish-article', '勘误', '--cite', log, '--relation', 'revision'], '乙栏留白。', 'A');
  await login('B');
  await click('#library');
  await evaluate(`q('articleKeyword').value = '谁守塔'`);
  await click('#findArticles button');
  await click('#articles button');
  await check(`[...q('reader').querySelectorAll('.source a')].map(a => a.textContent).join('|') ===
    '查看来源 · 异读|查看来源 · 交接册 <img>' && !q('reader').querySelector('img')`);
  await click('#reader .footnote:first-of-type .pinpoint');
  await click('#reader .footnote:last-of-type .pinpoint');
  const second = '#reader .footnote:last-of-type';
  await click(`${second} .source .row button:last-child`);
  await check(`q('reader').querySelector('.footnote:last-of-type .later a').textContent === '勘误' &&
    [...q('reader').querySelectorAll('pre')].map(n => n.textContent).join('|') === '乙栏是推测。|乙栏是签名。'`);
  await click(`${second} .later button[value=response]`);
  await check(`q('reader').querySelector('.footnote:last-of-type .later a').textContent === '异读' &&
    !q('reader').textContent.includes('勘误')`);
  // The response is visible twice: a source here, and a later work under the other source.
  cli(['withdraw-article', reply], '', 'B');
  await click('#reader .footnote:first-of-type .pinpoint');
  await check(`q('reader').textContent.includes('[1] 普通引用 · ${reply}') && q('reader').textContent.includes('来源已撤下') &&
    !/推测|异读|第 1 段/.test(q('reader').textContent) && q('reader').querySelector('pre').textContent === '乙栏是签名。'`);
  cli(['withdraw-article', log], '', 'A');
  await click(`${second} .source .row button:last-child`);
  await check(`q('reader').textContent.includes('[2] 普通引用 · ${log}') && !/签名|交接册|第 2 段|勘误/.test(q('reader').textContent)`);
});


test('A reader finds an objection, checks the old paragraph and cites both without moving to a revision', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const old = cli(['publish-article', '交接册'], '前言\n\n乙栏：[澄]', 'A').article_id;
  const other = cli(['publish-article', '签收单'], '领油', 'A').article_id;
  const topic = cli(['discuss', old, '--type', 'challenge', '--cite-article', other], '证据呢？', 'A').discussion_id;
  await login('A');
  await click('#library');
  await evaluate(`q('discussionId').value = '${topic}'`);
  await click('#findPost');
  await click('#reader .composePost');
  await evaluate(`q('discussionParagraph').value = 2; q('discussionBody').value = '不能证明谁在灯塔值夜 <img>'`);
  await click('#checkAnnotation');
  await check(`q('annotationPreview').querySelector('pre').textContent === '乙栏：[澄]'`);
  await click('#shareDiscussion');
  await click('#discussionForm button[type=submit]');
  cli(['publish-article', '交接册补订', '--cite', old, '--relation', 'revision'], '前言\n\n新版留白', 'A');

  await login('B');
  await click('#library');
  await evaluate(`q('articleKeyword').value = '灯塔值夜'`);
  await click('#findArticles button');
  await check(`!q('articles').querySelector('article')`);
  await evaluate(`q('libraryScope').value = 'posts'`);
  await click('#findArticles button');
  await check(`q('articles').textContent.includes('不能证明') && !q('articles').querySelector('img')`);
  await click('#articles button:last-child');
  await check(`q('articles').querySelector('pre').textContent === '乙栏：[澄]'`);
  await click('#articles button');
  const post = (await evaluate(`q('discussionId').value`)).value;
  await click('#reader .citePost');
  const source = `${old} 2 @${post}`;
  await check(`q('citeId').value === '${source}' && !q('articleBody').value && !q('shareArticle').checked`);
  await evaluate(`q('citeId').value = '${other} @${post}'`);
  await click('#articleForm .previewCitation');
  await check(`q('message').textContent.includes('不属于') && !q('articleForm').querySelector('details')`);
  await evaluate(`q('citeId').value = '${source}'`);
  await click('#articleForm .previewCitation');
  await check(`q('articleForm').textContent.includes('乙栏：[澄]') && q('articleForm').textContent.includes('灯塔值夜') &&
    !q('articleForm').textContent.includes('前言') && !q('articleForm').querySelector('img')`);
  await evaluate(`q('articleTitle').value = '港史'; q('articleBody').value = '当夜值守者不详。'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await click('#articles button');
  await click('#reader .citedPost');
  await check(`q('discussionId').value === '${post}' && q('reader').textContent.includes('不能证明')`);

  // A once-valid preview is not authority to reuse a withdrawn post.
  await click('#reader .citePost');
  await click('#articleForm .previewCitation');
  await evaluate(`q('articleTitle').value = '续篇'; q('articleBody').value = '保留草稿'`);
  await click('#shareArticle');
  cli(['withdraw-discussion-post', post], '', 'A');
  await click('#articleForm button[type=submit]');
  await check(`q('message').textContent.includes('未发布') && q('articleBody').value === '保留草稿' && !q('shareArticle').checked`);
  await click('#closeArticle');
  await click('#articles button');
  await check(`!q('reader').querySelector('.citedPost') && q('reader').textContent.includes('发言 ${post} 已撤下')`);
  await click('#reader .pinpoint');
  await check(`q('reader').querySelector('pre').textContent === '乙栏：[澄]'`);
  cli(['withdraw-article', old], '', 'A');
  await click('#articles button');
  await check(`!q('reader').querySelector('.pinpoint') && !q('reader').textContent.includes('第 2 段') &&
    !q('reader').textContent.includes('新版留白') && q('reader').textContent.includes('来源已撤下')`);
});
