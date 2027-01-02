import assert from 'node:assert/strict';
import {test} from 'node:test';
import {trial, until} from './trial.mjs';
import {collaborate} from './journey/collaboration.mjs';
import './journey/original.mjs';

test('Signing a public original freezes the exact words, not a payment', async t => collaborate(await trial(t)));

test('A shared S stays an address; knocking does not post inside', async t => {
  const {cli, guild, root, login, click, evaluate, check} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const {space_id} = cli(['create-space', 'Garden'], '', 'A');
  await login('B');
  await click('#talk');
  await evaluate(`q('chatBody').value = '⟬S${space_id}⟭'`);
  await click('#sendMessage');
  await click('#messages .objectRef[title^="⟬S"]');
  await check(`document.querySelector('dialog[open]').textContent.includes('署名敲门')`);
  await evaluate(`document.querySelector('dialog[open] textarea').value = 'May I?'`);
  await click('dialog[open] button:last-child');
  await check(`q('message').textContent.includes('敲门信已留下')`);
  assert.equal(cli(['messages', '--space', space_id, '--knock'], '', 'A').items[0].body, 'May I?');
  assert.equal(cli(['messages', '--space', space_id], '', 'A').items.length, 0);
});

test('A search goes by letter, changes with its reader, and can be published separately', async t => {
  const {cli, guild, root, clients} = await trial(t, [], ['firefox', 'firefox']);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const bob = cli(['join', 'B', `${root}/B.invite`]).member_id;
  const original = cli(['publish-article', '北岸'], '燕子回来了', 'A').article_id;
  const [a, b] = clients;
  await a.login('A');
  await a.click('#library');
  await a.evaluate(`q('articleKeyword').value='燕子';q('libraryScope').value='mine'`);
  await a.click('#findArticles button');
  await a.click('#articleQuestion button');
  await a.check(`document.querySelector('.answers')?.textContent.includes('${original}')`);
  await a.click('.roles + div button');
  await a.evaluate(`document.querySelector('.questionMail input').value='${bob}'; document.querySelector('.questionMail textarea').value='你那一岸呢？'`);
  await a.click('.roles button:nth-child(2)');
  await a.check(`document.querySelector('.questionMail textarea').value === '你那一岸呢？'`);
  await a.click('.questionMail button:last-child');
  await a.check(`q('message').textContent.includes('已寄给')`);
  const later = cli(['publish-article', '南岸'], '三只燕子').article_id;
  await b.login('B');
  await b.click('#talk');
  await b.click('#inbox button');
  await b.click('#messages .objectRef');
  await b.check(`document.querySelector('.answers')?.textContent.includes('${later}') && !document.querySelector('.answers').textContent.includes('${original}') && document.querySelector('.publishQuestion')`);
  await a.click('.publishQuestion');
  await a.check(`document.querySelector('dialog[open]:last-child .roles + div .objectRef')`);
  await a.click('dialog[open] .sheetHead button');
  await a.click('#newArticle');
  await a.evaluate(`q('articleTitle').value='两岸'; q('articleBody').value='⟬D${original}⟭ 和 ⟬D${later}⟭'`);
  await a.click('#shareArticle');
  await a.click('#articleForm button[type=submit]');
  const both = (await a.evaluate(`q('articles').firstChild.dataset.article`)).value;
  await a.click('#articles article:nth-child(2) .bookActions button');
  await a.click('#reader .mentions');
  await a.click('dialog[open] .ask');
  await a.click('dialog[open]:last-child .questionTerms + button');
  await a.click('dialog[open]:last-child form + .stack button:nth-child(2)');
  await a.check(`document.querySelectorAll('dialog[open]:last-child .questionTerms .objectRef').length === 2`);
  await a.check(`document.querySelector('dialog[open]:last-child .answers').textContent.includes('${both}')`);
  // Forward the intersection, not a cached page of the first reader's results.
  cli(['invite', `${root}/C.invite`], '', 'A');
  const carol = cli(['join', 'C', `${root}/C.invite`], '', 'C').member_id;
  const top = 'dialog[open]:last-child';
  async function forward(ui, member) {
    await ui.click(`${top} .roles + div button`);
    await ui.evaluate(`document.querySelector('${top} .questionMail input').value='${member}'`);
    await ui.click(`${top} .questionMail button:last-child`);
    await ui.check(`q('message').textContent.includes('已寄给')`);
  }
  await forward(a, bob);
  for (const who of ['B', 'C']) {
    await b.login(who);
    await b.click('#talk');
    await b.click('#inbox button');
    await b.click('#messages .chatLine:last-child .objectRef');
    await b.check(`document.querySelector('.answers')?.textContent.includes('${both}')`);
    await b.check(`document.querySelectorAll('.questionTerms .objectRef').length === 2`);
    if (who === 'B') await forward(b, carol);
  }
  await a.click('dialog[open]:last-child .publishQuestion');
  await a.check(`!!document.querySelector('dialog[open]:last-child .roles + div .objectRef')`);
  await a.click('dialog[open]:last-child .bringBack');
  await a.check(`!q('articleForm').hidden && /^⟬Q[0-7][0-9a-f]{15}⟭$/.test(q('articleBody').value) && !q('shareArticle').checked`);
});

test('An immutable draft branches, cites one paragraph, and leads to a published work', async t => {
  const {cli, guild, login, click, evaluate, check, viewport} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '2'], '', 'A');
  await login('A');
  await click('#library');
  await click('#newDraft');
  await evaluate(`window.prompt=()=> null`);
  await click('#createSpace');
  await check(`!q('draftSpace').value`);
  await evaluate(`window.prompt=()=> '';q('draftBody').value = '旧稿\\n\\n上游的燕子'`);
  await click('#createSpace');
  await check(`q('draftSpace').value && q('draftSpace').selectedOptions[0].text === q('draftSpace').value`);
  await click('#guildDraft');
  await click('#confirmDraft');
  await click('#draftForm button[type=submit]');
  await check(`document.querySelector('dialog[open] pre')?.textContent.includes('旧稿')`);
  await click('dialog[open] pre + div button');
  await check(`q('draftParent').textContent.includes('手稿') && !q('confirmDraft').checked && !q('guildDraft').checked`);
  await evaluate(`q('draftBody').value='另一版'`);
  await click('#pickCitation');
  await check(`!!document.querySelector('dialog[open] .entry .draftLink')`);
  await click('dialog[open] .entry .draftLink');
  await click('dialog[open]:last-child .passages summary');
  await until(async () => (await evaluate(`!!document.querySelector('.passageIndex button:nth-child(2)')`)).value);
  await click('.passageIndex button:nth-child(2)');
  await check(`document.querySelector('dialog[open]:last-child pre')?.textContent === '上游的燕子'`);
  await click('dialog[open]:last-child pre + div button:nth-child(2)');
  await check(`q('draftCitations').textContent.includes('第 2 段') && q('draftBody').value==='另一版'`);
  await click('#guildDraft');
  await click('#confirmDraft');
  await click('#draftForm button[type=submit]');
  await check(`document.querySelector('.lineage')?.textContent.includes('第 2 段')`);
  await click('dialog[open] .compare');
  await check(`document.querySelector('.pair')?.textContent.includes('另一版') && document.querySelector('.pair').textContent.includes('旧稿')`);
  const width = (await evaluate('innerWidth')).value;
  try {
    await viewport(360);
    await check(`document.querySelector('.comparison').scrollWidth <= document.querySelector('.comparison').clientWidth`);
  } finally { await viewport(width); }
  await click('.comparison .sheetHead button');
  await click('dialog[open] pre + div > button:last-child');
  await check(`!q('articleBody').value && q('articleSources').textContent.includes('手稿')`);
  await evaluate(`q('articleBody').value = '新的观察'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await check(`q('articleForm').hidden`);
  await click('#articles .bookActions button');
  await check(`q('reader').querySelector('.draftLink')`);
  await click('#newDraft');
  await evaluate(`q('draftBody').value = '接着写：'`);
  await click('#confirmDraft');
  await click('#reader .draftLink');
  await click('dialog[open] .byline .objectRef');
  await click('dialog[open]:last-child .bringBack');
  await check(`q('draftBody').value.startsWith('接着写：⟬U') && !q('confirmDraft').checked && q('articleForm').hidden`);
});

test('A private author can grant continuation without publishing or granting access to the branch', async t => {
  const {cli, guild, root, clients} = await trial(t, [], ['firefox', 'firefox']);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const bob = cli(['join', 'B', `${root}/B.invite`]).member_id;
  const [a, b] = clients;
  await a.login('A');
  await a.click('#library');
  await a.click('#newDraft');
  await a.evaluate(`window.prompt=()=> '河岸';q('draftBody').value = '只给一人'`);
  await a.click('#confirmDraft');
  await a.click('#draftForm button[type=submit]');
  await a.check(`document.querySelector('dialog[open] pre')?.textContent.includes('只给一人')`);
  await b.login('B');
  await b.click('#library');
  await b.click('#drafts');
  await b.check(`!document.querySelector('.draftLink')`);
  await a.click('dialog[open] pre + div button:nth-child(3)');
  await a.evaluate(`document.querySelector('dialog[open]:last-child input[required]').value='${bob}'`);
  await a.click('dialog[open]:last-child input[value=read]');
  await a.click('dialog[open]:last-child input[value=continue]');
  await a.click('dialog[open]:last-child input + div button:last-child');
  await a.check(`document.querySelector('dialog[open]:last-child .stack').textContent.includes('${bob}')`);
  await b.click('dialog[open] form + button');
  await b.check(`document.querySelector('dialog[open] .draftLink')`);
  await b.click('dialog[open] .draftLink');
  await b.click('dialog[open]:last-child pre + div button');
  await b.check(`!q('draftForm').hidden && !!q('draftParent').textContent`);
  await b.evaluate(`window.prompt=()=> '分支';q('draftBody').value='独立的续稿'`);
  await b.click('#createSpace');
  await b.click('#confirmDraft');
  await b.click('#draftForm button[type=submit]');
  await b.check(`document.querySelector('dialog[open] .lineage')?.textContent.includes('续自')`);
  await a.click('dialog[open]:last-child .sheetHead button');
  await a.click('dialog[open] .lineage .stack button');
  await a.check(`document.querySelector('dialog[open] .lineage').textContent.includes('暂无可见续稿')`);
});

test('From a passage to its mentions and back to an unfinished reply, then read a correction', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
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
  await check(`document.querySelector('dialog[open] .entry small .objectRef[title^="⟬D"]')?.textContent.includes('${id}')`);
  await click('dialog[open] .entry .objectRef');
  await check(`document.querySelector('dialog[open]:last-child .articleBody').textContent.includes('第二只燕子')`);
  await check(`document.querySelector('dialog[open]:last-child > .doorway')?.textContent === '修订自 · 上游'`);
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

test('Only the current object follows public online status, including nested references', async t => {
  const {cli, skillClient, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'Reader', `${guild}/root.invite`]);
  const skill = skillClient('B');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const [article] = skill(['publish', 'article', hall, '航线'], '春天').match(/⟬D\d+⟭/);
  skill(['publish', 'article', hall, '迁徙'], `见 ${article}`);
  await click('#loginOnline');
  await login('B');
  await evaluate(`const original = window.fetch, places = new Map();
    window.fetch = async (url, init) => {
      const response = await original(url, init);
      if (response.ok && (url.endsWith('/presence') || url.endsWith('/hear'))) {
        const {route, place, mode} = JSON.parse(init.body);
        if (route && place && !place.guild_id) places.set(route, place.article_id);
        if (mode === 'close') places.delete(route);
      }
      return response;
    }`);
  const at = place => until(async () => (await evaluate(`[...places.values()].join() === '${place}'`)).value);
  await click('#library');
  await click('#articles .bookActions button');
  const outer = (await evaluate(`q('articles').firstChild.dataset.article`)).value;
  const inner = (await evaluate(`q('articles').lastChild.dataset.article`)).value;
  await click('#reader .nearby');
  await until(async () => (await evaluate(`!!document.querySelector('dialog .present').textContent`)).value);
  await check(`!places.size && document.querySelector('dialog[open] form').hidden`);
  await click('dialog[open] .sheetHead button');
  await click('#online');
  await until(async () => (await evaluate(`!document.querySelector('dialog[open] .trails').inert`)).value);
  await click('dialog[open] .trails button:nth-child(2)');
  await at(outer);
  await click('dialog[open] .sheetHead button');
  await click('#reader .articleBody .objectRef');
  await at(inner);
  await click('dialog[open] .sheetHead button');
  await at(outer);
  await click('#online');
  await until(async () => (await evaluate(`!document.querySelector('dialog[open] .trails').inert`)).value);
  await click('dialog[open] .trails button:nth-child(3)');
  await at('');
  await until(async () => (await evaluate(`q('online').textContent === '隐身'`)).value);
});

test('Readers meet before opening the roster, keep listening until navigation and can hide', async t => {
  const {cli, guild, root, clients: [a,b]} = await trial(t, [], ['firefox', 'firefox']);
  const alice = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['claim-ubi', '--amount', '62'], '', 'A');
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
    await client.evaluate(`const send = window.fetch; window.fetch = async (url, options) => {
      const response = await send(url, options);
      if (url.endsWith('/hear') && JSON.parse(options.body).mode === 'close') window.left = response.ok;
      return response;
    }`);
    await client.click('#articles .bookActions button');
  }
  await b.click('#reader .nearby');
  await waitFor(b, `!document.querySelector('dialog .trails').inert && document.querySelector('dialog .present .tag')?.textContent === 'A · ${alice}'`);
  await b.click('dialog[open] .trails button:last-child');
  await waitFor(b, `document.querySelector('dialog .trails button:nth-child(3)').hidden`);
  await a.click('#reader .nearby');
  await waitFor(a, `!document.querySelector('dialog .trails').inert`);
  await a.check(`!document.querySelector('dialog .present .tag')`);
  await a.evaluate(`document.querySelector('dialog textarea').value = '看到了吗'`);
  await a.click('dialog[open] form button');
  await waitFor(b, `document.querySelector('.voices').textContent.includes('看到了吗')`);
  await a.click('dialog[open] button');
  await b.evaluate(`document.querySelector('dialog select').selectedIndex = 1; document.querySelector('dialog textarea').value = '是的'`);
  await b.click('dialog[open] form button');
  await waitFor(a, `document.querySelector('.interruption:popover-open')?.textContent.includes('是的')`);
  await a.click('#reader .nearby');
  await waitFor(a, `document.querySelector('.voices').textContent.includes('是的')`);
  await waitFor(b, `!document.querySelector('dialog[open] form button').disabled`);
  await b.check(`document.querySelector('dialog[open] form small').textContent.includes('接受插话')`);
  await a.click('dialog[open] button');
  await a.click('#library');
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
  await open(path);
  await until(async () => (await evaluate(complete)).value);
  await open('guest.html?q=夜航');
  await until(async () => (await evaluate(`document.querySelector('#results a')?.pathname + document.querySelector('#results a')?.search === '/tools/yonder/${path}'`)).value);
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

test('A private union carries both methods through the reader, not their old answers', async t => {
  const {cli, guild, root, skillClient, login, click, check} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`], '', 'B');
  const skill = skillClient('A');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const bob = JSON.parse(skill(['list', 'people', hall, '--keyword', 'B', '--format', 'json'])).items[0].member_id;
  const members = ['上游', '下游'].map(k => JSON.parse(skill(['list', 'articles', hall, '--keyword', k, '--format', 'json'])).question_id);
  const union = JSON.parse(skill(['union', ...members, '--save-only', '--format', 'json']));
  skill(['send', bob], union.question_id);
  const book = cli(['publish-article', '从上游到下游'], '河岸', 'A');
  await login('B');
  await click('#talk');
  await click('#inbox button');
  await click('#messages .objectRef');
  await check(`document.querySelector('.questionTerms')?.textContent.includes('任一题找到') && document.querySelectorAll('.questionTerms pre').length === 3`);
  await check(`document.querySelector('.answers').textContent.includes('${book.article_id}') && document.querySelectorAll('.answers .entry').length === 1`);
  await click('.questionTerms > button');
  await check(`document.querySelector('.questionTerms .ydrSource')?.textContent.includes('return q')`);
  await click('.publishQuestion');
  await check(`document.querySelectorAll('.questionTerms pre').length === 1 && document.querySelector('.roles + div .objectRef')`);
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


test('A reader can follow a correction back to the source and cite both works', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  cli(['join', 'B', `${root}/B.invite`]);
  const log = cli(['publish-article', '交接册 <img>'], '前言\n\n乙栏是签名。', 'A').article_id;
  const revision = cli(['publish-article', '勘误', '--revision-of', log], '乙栏留白。', 'A').article_id;
  await login('B');
  await click('#library');
  await evaluate(`q('articleKeyword').value = '勘误'`);
  await click('#findArticles button');
  await click('#articles .bookActions button');
  await check(`q('reader').textContent.includes('${revision}') && q('reader').querySelector('.source a').textContent.includes('交接册')`);
  await click('#reader .bookActions button');
  await check(`q('articleBody').value === '⟬D${revision}⟭' && !q('shareArticle').checked`);
  await click('#shareArticle');
  await click('#reader .source a');
  await check(`q('reader').textContent.includes('${log}') && q('reader').textContent.includes('乙栏是签名。')`);
  await click('#reader .bookActions button');
  await check(`q('articleBody').value === '⟬D${revision}⟭⟬D${log}⟭' && !q('shareArticle').checked`);
});


test('An untitled work keeps its reference to the original paragraph across revisions', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '62'], '', 'A');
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
});
