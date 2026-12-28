import assert from 'node:assert/strict';
import {test} from 'node:test';
import {trial, until} from './trial.mjs';
import {collaborate} from './journey/collaboration.mjs';

test('Signing an edition freezes the exact words, not a payment', async t => collaborate(await trial(t)));

test('From a passage to its mentions and back to an unfinished reply, then read a correction', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const id = cli(['publish-article', '上游'], '前言\n\n第一只燕子', 'A').article_id;
  await login('B');
  await click('#library');
  await click('#articles .bookActions button');
  await click('#reader .watch');
  await check(`q('reader').querySelector('.unwatch')`);
  await click('#reader .passages summary');
  await until(async () => (await evaluate(`!!document.querySelector('#reader .passageIndex button:nth-child(2)')`)).value);
  await click('#reader .passageIndex button:nth-child(2)');
  await check(`document.querySelector('dialog[open] pre').textContent === '第一只燕子'`);
  await check(`document.querySelector('dialog[open] .unwatch')`);
  await click('dialog[open] .unwatch');
  await check(`q('reader').querySelector('.watch')`);
  await click('dialog[open] .watch');
  await check(`q('reader').querySelector('.unwatch')`);
  await click('dialog[open] .bringBack');
  await evaluate(`q('articleTitle').value = '下游'; q('articleBody').value += ' 来得早'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await click('#talk');
  await evaluate(`q('chatBody').value = '⟬D${id}:2⟭'`);
  await click('#sendMessage');
  await evaluate(`q('chatBody').value = '还在写'`);
  await click('#messages .doorway');
  await check(`document.querySelector('dialog[open] .byline').textContent.includes('公屏')`);
  await click('dialog[open] .bringBack');
  await check(`/^还在写⟬M[0-7][0-9a-f]{15}⟭$/.test(q('chatBody').value)`);
  await click('#messages .objectRef');
  await click('dialog[open] .mentions');
  await check(`document.querySelector('dialog[open]:last-child').textContent.includes('下游')`);
  await click('dialog[open]:last-child .entry > div:not(.mentionPlace) > .objectRef[title^="⟬D"]');
  await check(`document.querySelectorAll('dialog[open]').length === 3`);
  await click('dialog[open]:last-child .bringBack');
  await check(`/^还在写⟬M[0-7][0-9a-f]{15}⟭⟬D[0-7][0-9a-f]{15}⟭$/.test(q('chatBody').value)`);
  cli(['publish-article', '勘误', '--revision-of', id], '第二只燕子', 'A');
  await click('#inboxRefresh');
  await check(`q('inboxRevisions').textContent.includes('1 篇未读')`);
  await click('#inboxRevisions button');
  await check(`!!document.querySelector('dialog[open] .entry .objectRef')`);
  await click('dialog[open] .entry .objectRef');
  await check(`document.querySelector('dialog[open]:last-child .articleBody').textContent.includes('第二只燕子')`);
  await click('dialog[open]:last-child button');
  await click('dialog[open] .trails button:last-child');
  await click('dialog[open] .trails button:first-child');
  await check(`!!document.querySelector('dialog[open] .markRevision')`);
  await click('dialog[open] .markRevision');
  await check(`!q('inboxRevisions').textContent.includes('未读')`);
  await click('dialog[open] .trails button:last-child');
  await click('dialog[open] .unwatch');
  await check(`!document.querySelector('dialog[open] .unwatch')`);
});

test('A narrow reader keeps the exact passage and retries a lost watch receipt in place', async t => {
  const {cli, guild, login, viewport, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['publish-article', '河谷的日记'], '水位记录\n\n'.repeat(50) + '第五十一段', 'A');
  await login('A');
  const width = (await evaluate('innerWidth')).value;
  await viewport(360);
  try {
    await click('#library');
    await click('#articles .bookActions button');
    await click('#reader .passages summary');
    await until(async () => (await evaluate(`!!document.querySelector('.passageIndex')`)).value);
    await click('.passageIndex button:last-child');
    await click('.passageIndex button:last-child');
    await check(`document.querySelector('dialog[open] pre').textContent === '第五十一段'`);
    await check(`[q('reader'), document.querySelector('dialog[open]')].every(el => el.scrollWidth <= el.clientWidth)`);
    await evaluate(`const send = window.fetch; window.keys = []; window.fetch = async (url, options) => {
      const response = await send(url, options);
      if (url.endsWith('/watch-article')) {
        keys.push(new Headers(options.headers).get('Idempotency-Key'));
        if (keys.length === 1) throw Error('lost receipt');
      }
      return response;
    }`);
    await click('dialog[open] .watch');
    await click('dialog[open] .readerStatus button');
    await check(`keys.length === 2 && keys[0] && keys[0] === keys[1] && !!document.querySelector('dialog[open] .unwatch')`);
  } finally {
    await viewport(width);
  }
});

test('Meet at an article, speak to a hidden listener, then leave', async t => {
  const {cli, guild, root, clients: [a,b]} = await trial(t, [], ['firefox', 'firefox']);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  cli(['publish-article', '上游'], '第一只燕子', 'A');
  const waitFor = async (client, expression) => {
    try { await until(async () => (await client.evaluate(expression)).value); }
    catch { assert.fail(`Timed out: ${expression}`); }
  };
  for (const client of [a,b]) {
    await client.login(client === a ? 'A' : 'B');
    await client.click('#library');
    await client.click('#articles .bookActions button');
    await client.evaluate(`const send = window.fetch; window.fetch = async (url, options) => {
      const response = await send(url, options);
      if (url.endsWith('/hear') && JSON.parse(options.body).mode === 'close') window.left = response.ok;
      return response;
    }`);
    await client.click('#reader .nearby');
    await waitFor(client, `!!document.querySelector('dialog .present')?.textContent`);
    if (client === b) await b.check(`document.querySelector('dialog .present').textContent.includes('A')`);
    await client.click(client === a ? 'dialog[open] .trails button:nth-child(2)' : 'dialog[open] .trails button:last-child');
    await waitFor(client, `!!document.querySelector('dialog[open] form:not([hidden])')`);
  }
  await a.click('dialog[open] .trails button');
  await waitFor(a, `!document.querySelector('dialog .trails').inert`);
  await a.check(`!document.querySelector('dialog .present .tag')`);
  await a.evaluate(`document.querySelector('dialog textarea').value = '看到了吗'`);
  await a.click('dialog[open] form button');
  await waitFor(b, `document.querySelector('.voices').textContent.includes('看到了吗')`);
  await b.evaluate(`document.querySelector('dialog select').selectedIndex = 1; document.querySelector('dialog textarea').value = '是的'`);
  await b.click('dialog[open] form button');
  await waitFor(a, `document.querySelector('.voices').textContent.includes('是的')`);
  await waitFor(b, `!document.querySelector('dialog[open] form button').disabled`);
  await b.check(`document.querySelector('dialog[open] form small').textContent.includes('递达')`);
  await a.click('dialog[open] button');
  await waitFor(a, `window.left`);
  await b.click('dialog[open] .trails button');
  await waitFor(b, `!document.querySelector('.present .tag')`);
  await b.check(`document.querySelector('dialog[open] select').value && !document.querySelector('dialog[open] select').validity.valid`);
  await b.click('dialog[open] button');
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



test('An editor can carry a remote paragraph through a profile without interpreting literal brackets', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  const address = '⟬D:0000000000000001:0000000000000002:0000000000000003:7⟭';
  await click('#editBio');
  await evaluate(`q('bio').value = '⟬⟬D5⟭⟭ 与 ${address}'`);
  await click('#bioForm button');
  await click('#editBio');
  await check(`q('bio').value === '⟬⟬D5⟭⟭ 与 ${address}'`);
  await evaluate(`q('keyword').value = '${address}'`);
  await click('#findPeople button');
  await check(`q('people').querySelectorAll('.objectRef').length === 1`);
  await click('#people .objectRef');
  await check(`q('message').textContent.includes('未联网') && q('message').textContent.includes('${address}')`);
});

test('An empty question in an article leads back from a role to the matching records', async t => {
  const {cli, guild, login, click, check, skillClient} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const skill = skillClient('A');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const search = JSON.parse(skill(['list', 'articles', hall, '--keyword', '冬季观测', '--format', 'json']));
  assert.deepEqual(search.items, []);
  skill(['publish', 'article', hall, '线索'], `请读 ${search.answer_roles[0]}`);
  const book = cli(['publish-article', '冬季观测'], '三月的水位', 'A');
  await login('A');
  await click('#library');
  await click('#articles article:nth-of-type(2) .bookActions button');
  await click('#reader .objectRef');
  await check(`document.querySelector('.objectReader pre').textContent.includes('关键词：冬季观测')`);
  await check(`document.querySelector('.objectReader p').textContent.includes('${book.article_id}')`);
  await click('.objectReader pre .objectRef');
  await check(`document.querySelectorAll('.objectReader').length === 2 && document.querySelector('.objectReader:last-child p').textContent.includes('作者：')`);
});

test('A handwritten note opens only the named paragraph', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const first = cli(['publish-article', '排班表'], '不同的段落\n\n[阿澄] <img src=x>', 'A').article_id;
  const last = cli(['publish-article', '航海日志'], '一场海难', 'A').article_id;
  await login('A');
  await click('#library');
  await click('#newArticle');
  await evaluate(`q('articleTitle').value = '灯塔'; q('articleBody').value = '这一格仍然空着³。⟬D${last}⟭\\n\\n³ 见 ⟬D${first}:2⟭'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await evaluate(`q('articleKeyword').value = '⟬D${first}:2⟭'`);
  await click('#findArticles button');
  await click('#articles .bookActions button');
  await check(`q('reader').textContent.includes('灯塔') && q('reader').textContent.includes('第 2 段')`);
  await click('#reader .articleBody p:last-child .objectRef');
  await check(`document.querySelector('.objectReader pre').textContent === '[阿澄] <img src=x>' && !document.querySelector('dialog img')`);
  const address = (await evaluate(`document.querySelector('.objectReader small').textContent.split('：')[1]`)).value;
  assert.ok(address.endsWith(`:${first}:2⟭`));
  await click('.objectReader button');
  await click('#talk');
  await evaluate(`q('chatBody').value = '再看 ${address}。'`);
  await click('#sendMessage');
  await click('#messages .objectRef');
  await check(`document.querySelector('.objectReader pre').textContent === '[阿澄] <img src=x>'`);
});


test('A reader can follow a correction without unrelated works', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const log = cli(['publish-article', '交接册 <img>'], '前言\n\n乙栏是签名。', 'A').article_id;
  cli(['publish-article', '异读'], '乙栏是推测。', 'B');
  const revision = cli(['publish-article', '勘误', '--revision-of', log], '乙栏留白。', 'A').article_id;
  await login('B');
  await click('#library');
  await evaluate(`q('articleKeyword').value = '交接册'`);
  await click('#findArticles button');
  await click('#articles button');
  await click('#reader .backlinks');
  await check(`q('reader').querySelector('.later a').textContent === '勘误' && !q('reader').textContent.includes('异读')`);
  await click('#reader .later a');
  await check(`q('reader').textContent.includes('${revision}') && q('reader').querySelector('.source a').textContent.includes('交接册')`);
  cli(['withdraw-article', log], '', 'A');
  await click('#reader .source a');
  await check(`!q('reader').textContent.includes('签名')`);
});


test('An untitled work keeps its reference to the original paragraph across revisions', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const old = cli(['publish-article', '交接册'], '前言\n\n乙栏：[澄]', 'A').article_id;
  await login('A');
  await click('#library');
  await click('#newArticle');
  await evaluate(`q('articleBody').value = '⟬D${old}:2⟭ 不能证明谁在灯塔值夜 <img>'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('articles').textContent.includes('无题')`);
  cli(['publish-article', '交接册补订', '--revision-of', old], '前言\n\n新版留白', 'A');

  await login('B');
  await click('#library');
  await evaluate(`q('articleKeyword').value = '灯塔值夜'`);
  await click('#findArticles button');
  await check(`q('articles').textContent.includes('不能证明') && !q('articles').querySelector('img')`);
  await click('#articles .bookActions button');
  await click('#reader .objectRef');
  await check(`document.querySelector('.objectReader pre').textContent === '乙栏：[澄]'`);
  await click('.objectReader button');
  cli(['withdraw-article', old], '', 'A');
  await click('#reader .objectRef');
  await check(`!document.querySelector('.objectReader') && q('reader').textContent.includes('第 2 段') &&
    !q('reader').textContent.includes('新版留白') && q('message').textContent.includes('不可用')`);
});
