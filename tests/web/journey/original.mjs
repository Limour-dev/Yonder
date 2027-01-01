import {test} from 'node:test';
import {trial} from '../trial.mjs';

async function pens(ui) {
  const {evaluate, click} = ui;
  await evaluate(`window.page = () => [...document.querySelectorAll('dialog[open]')].at(-1);
    window.writes = []; window.track = fetch;
    window.fetch = async (url, init) => {
      if (/\\/(send|publish-article|make-promise)$/.test(url)) {
        const form = init.body instanceof FormData;
        const data = JSON.parse(form ? await init.body.get('metadata').text() : init.body);
        if (form) data.body = await init.body.get('original').text();
        writes.push({data, key: init.headers['Idempotency-Key']});
        const response = await track(url, init);
        if (window.drop) { window.drop = false; return new Response('{}', {status: 200}); }
        return response;
      }
      return track(url, init);
    }`);
  return async label => {
    await evaluate(`document.querySelector('[data-next]')?.removeAttribute('data-next');
      [...page().querySelectorAll('button')].find(b => b.textContent === '${label}').dataset.next = ''`);
    await click('[data-next]');
  };
}

test('Keeping a letter and ending a round require separate, personal decisions', async t => {
  const {cli, guild, root, login, click, evaluate, check} = await trial(t);
  const a = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['claim-ubi', '--amount', '60'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const b = cli(['join', 'B', `${root}/B.invite`]).member_id;
  cli(['claim-ubi', '--amount', '2']);
  cli(['accuse', a, '2']);
  await login('A');
  await click('#freedom');
  await check(`q('marketRows').textContent.includes('消除本轮')`);
  await click('#marketRows button');
  await check(`q('marketTitle').textContent.includes('没有生效')`);
  await click('#talk');
  await click('#newDm');
  await evaluate(`q('recipient').value = '${b}'; q('chatBody').value = '下次再见'`);
  await click('#sendMessage');
  await click('#messages .lifetime button');
  await check(`q('messages').textContent.includes('消逝')`);
  await evaluate(`window.confirm = () => false`);
  await click('#messages .lifetime button');
  await check(`q('messages').textContent.includes('让它永恒')`);
  await evaluate(`window.confirm = () => true`);
  await click('#messages .lifetime button');
  await check(`q('messages').textContent.includes('已永恒')`);
  await click('#editBio');
  await evaluate(`q('partnerId').value = '${b}'`);
  await click('#findMember button');
  const choose = async label => {
    await evaluate(`[...q('people').querySelectorAll('button')].find(el => el.textContent === '${label}').id = 'choice'`);
    await click('#choice');
    await evaluate(`q('choice')?.removeAttribute('id')`);
  };
  for (const verb of ['指控', '声援']) {
    await choose('指控与声援');
    await evaluate(`q('people').querySelector('input[type=number]').value = 2`);
    await choose(`核对${verb}`);
    await check(`q('people').textContent.includes('已${verb}')`);
  }
});

test('One long letter travels as an article and a signature, without its private envelope', async t => {
  const ui = await trial(t, [], ['firefox', 'firefox']);
  const {cli, guild, root, login, click, check, evaluate, clients: [, reader]} = ui;
  cli(['join', 'Author', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '60'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const bob = cli(['join', 'PrivatePeer', `${root}/B.invite`]).member_id;
  const [{object_id}] = cli(['objects'], '', 'A').items;
  await login('A');
  await click('#talk');
  await click('#newDm');
  await evaluate(`window.letter = '小麦听见了。'.repeat(12000) + '\\n\\n手稿还开着。';
    q('recipient').value = '${bob}'; q('chatBody').value = letter; q('encloseObjects').value = '${object_id}'`);
  await click('#sendMessage');
  await check(`q('messages').querySelector('.originalLink')`);
  const choose = await pens(ui);
  await click('#messages .originalLink');
  await check(`page()?.querySelector('.manuscript').textContent === letter`);
  await choose('发表');
  await evaluate(`page().querySelector('input').value = '雷声'`);
  await choose('核对文献');
  await check(`page().textContent.includes('不可收回') && !page().textContent.includes('${bob}')`);
  await choose('取消');
  await check('!writes.length');
  await choose('核对文献');
  await evaluate('window.drop = true');
  await choose('向全公会发表');
  await check(`writes.length === 1 && writes[0].data.original_id && Object.keys(writes[0].data).sort().join() === 'original_id,share_with_guild,title' && page().textContent.includes('原样重试')`);
  await choose('原样重试');
  await check(`JSON.stringify(writes[0]) === JSON.stringify(writes[1]) && page()?.querySelectorAll('.useHistory .byline').length === 2`);
  await click('dialog[open] .sheetHead button');
  await click('#library');
  await click('#articles .bookActions button');
  await click('#reader .originalLink');
  await check(`page()?.querySelector('.manuscript').textContent === letter && page().textContent.includes(writes[0].data.original_id)`);
  await choose('签作承诺');
  await check(`writes.length === 2 && page().textContent.includes('撤回仍保留')`);
  await choose('公开签署承诺');
  await check(`Object.keys(writes[2].data).join() === 'original_id' && page().querySelectorAll('.useHistory .byline').length === 3`);
  await reader.login('B');
  await reader.click('#talk');
  await reader.click('#inbox button');
  await reader.check(`!q('messages').querySelector('.originalLink') && q('messages').textContent.includes('${object_id}')`);
  await reader.click('#library');
  await reader.click('#articles .bookActions button');
  await reader.check(`q('reader').textContent.includes('手稿还开着') && !q('reader').querySelector('.originalLink') && !q('reader').textContent.includes('${object_id}')`);
});

test('A promise can describe a held object; an edit starts a new expression', async t => {
  const ui = await trial(t);
  const {cli, guild, login, click, check, evaluate} = ui;
  cli(['join', 'Author', `${guild}/root.invite`], '', 'A');
  const {promise_id} = cli(['make-promise', '听见了。'], '', 'A');
  await login('A');
  const choose = await pens(ui);
  await click('#promises');
  await click('#items .originalLink');
  await check(`page()?.querySelector('.manuscript').textContent === '听见了。'`);
  await choose('用作说明');
  await click('dialog[open] .stack:not(.useHistory) button');
  await check(`page().textContent.includes('替换当前说明') && !writes.length`);
  await choose('署名公开说明');
  await check(`writes[0].data.describe && writes[0].data.original_id === '${promise_id}' && page().querySelectorAll('.useHistory .byline').length === 2`);
  await choose('为谁写的？');
  await check(`page().querySelector('.objectRef')?.textContent.includes(writes[0].data.describe)`);
  await click('dialog[open] .sheetHead button');
  await click('#items .originalLink');
  await choose('改写成新作');
  await evaluate(`page().querySelector('textarea').value = '又下雨了。'`);
  await choose('用作说明');
  await choose('我的自述');
  await check(`page().textContent.includes('新作') && page().textContent.includes('又下雨了。')`);
  await choose('署名公开自述');
  await check(`writes[1]?.data.body === '又下雨了。' && !('original_id' in writes[1].data)`);
});

test('A private use chooses its own recipient; denied or stale reads cannot start a new act', async t => {
  const ui = await trial(t);
  const {cli, guild, root, login, click, check, evaluate} = ui;
  cli(['join', 'Receiver', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '60'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const recipient = cli(['join', 'Receiver', `${root}/B.invite`]).member_id;
  const {promise_id} = cli(['make-promise', '明天见。'], '', 'A');
  await login('A');
  const choose = await pens(ui);
  await click('#promises');
  await click('#items .originalLink');
  await check(`page()?.textContent.includes('${promise_id}')`);
  await choose('寄给一个人');
  await check(`page().querySelector('input').value === ''`);
  await evaluate(`page().querySelector('input').value = '${recipient}'`);
  await choose('核对私信');
  await check(`page().textContent.includes('${recipient}') && !writes.length`);
  await evaluate(`window.confirmLetter = page().lastChild; confirmLetter.addEventListener('click', () => confirmLetter.click(), {once:true})`);
  await choose('寄出私信');
  await check(`writes.length === 1 && writes[0].data.original_id === '${promise_id}' && writes[0].data.member_id === '${recipient}' &&
    Object.keys(writes[0].data).sort().join() === 'mail_epoch,member_id,original_id' && page().querySelectorAll('.useHistory .byline').length === 2`);
  await click('dialog[open] .sheetHead button');
  await evaluate(`window.normal = fetch; window.fetch = (url, init) => url.endsWith('/uses') ?
    new Response(JSON.stringify({error:'forbidden',outcome:'rejected'}),{status:403}) : normal(url,init)`);
  await click('#items .originalLink');
  await check(`!page() && writes.length === 1 && q('message').textContent.includes('权限')`);
  await evaluate(`window.fetch = async (url, init) => {
    if (!url.endsWith('/uses')) return normal(url,init);
    const data = await (await normal(url,init)).json(); data.guild_id = '7777777777777777';
    return new Response(JSON.stringify(data));
  }`);
  await click('#items .originalLink');
  await check(`!page() && q('message').textContent.includes('公会已变化')`);
  await evaluate(`window.fetch = normal`);
  await click('#items .originalLink');
  await choose('签作承诺');
  await evaluate(`window.fetch = (url, init) => url.endsWith('/uses') ?
    new Response(JSON.stringify({error:'forbidden',outcome:'rejected'}),{status:403}) : normal(url,init)`);
  await choose('公开签署承诺');
  await check(`writes.length === 1 && page().textContent.includes('权限')`);
  await choose('返回');
  await evaluate(`window.fetch = normal`);
  await choose('签作承诺');
  await evaluate(`window.oldDecision = page().lastChild; window.dispatchEvent(new Event('pagehide')); oldDecision.click()`);
  await check(`!page() && writes.length === 1`);
});
