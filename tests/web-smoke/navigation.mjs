import {test} from 'node:test';
import {trial, until} from './trial.mjs';

test('Read session: one round trip, signed recovery, no write retry', async t => {
  const {login, click, check, evaluate, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await evaluate(`const send = window.fetch, calls = []; let discard = true;
    window.fetch = async (url, init) => {
      const scheme = init.headers.Authorization?.split(' ')[0] || '-';
      calls.push(url + ':' + scheme);
      if (scheme === 'Bearer' && discard) {
        discard = false;
        await send('/v1/end-session', {...init, body:'{}'});
      }
      if (url === '/v1/invite') return new Response(JSON.stringify({error:'unauthorized'}), {status:401});
      return send(url, init);
    }`);
  await click('#ledger');
  await check(`calls.splice(0).join(',') === '/v1/history:Bearer,/v1/challenge:-,/v1/history:Yonder1' && q('notice').hidden`);
  await click('#board');
  await check(`calls.splice(0).join(',') === '/v1/lobby:Bearer' && q('notice').hidden`);
  await click('#invite');
  await check(`calls.join(',') === '/v1/challenge:-,/v1/invite:Yonder1' && q('message').textContent.includes('失效')`);
});

test('Navigation: preview, refresh, replace late reads and wait for a real receipt', async t => {
  const {login, click, check, evaluate, root, guild, cli} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['invite', `${root}/invite`], '', 'A');
  cli(['join', 'B', `${root}/invite`]);
  const post = key => cli(['post', key, '--criteria', '核对', '--reward', '100', '--deposit', '10', '--key', key], '', 'A');
  post('first');
  await login('B');
  await click('#ledger');
  post('second');
  // Buffer a complete response so aborting the network alone cannot prevent a late paint.
  await evaluate(`const real = window.fetch, main = document.querySelector('main');
    let release, buffered, signal, calls;
    function pause(path) {
      calls = 0;
      const gate = new Promise(resolve => { release = resolve; });
      buffered = new Promise(ready => {
        window.fetch = async (url, init) => {
          if (url !== '/v1/' + path) return real(url, init);
          calls++;
          signal = init.signal;
          const response = await real(url, init);
          const data = await response.json();
          ready();
          await gate;
          return {ok: response.ok, status: response.status, json: async () => data};
        };
      });
    }
    pause('lobby'); q('board').click();`);
  await check(`!main.inert && !q('square').hidden && q('items').textContent.includes('first') &&
    !q('items').textContent.includes('second') && q('pageStatus').textContent.includes('上次') && !q('pageStatus').hidden`);
  await evaluate(`buffered.then(() => release())`);
  await until(async () => (await evaluate(`!main.hasAttribute('aria-busy')`)).value);
  await check(`q('items').textContent.includes('second') && q('pageStatus').hidden && q('available').textContent === '1,000 G'`);
  await evaluate(`pause('history'); q('ledger').click(); buffered`);
  await check(`q('items').childElementCount > 0 && q('available').textContent === '1,000 G' && !main.inert`);
  await click('#library');
  await check(`signal.aborted && !q('books').hidden`);
  await evaluate(`release(); new Promise(resolve => setTimeout(resolve, 0))`);
  await check(`!q('books').hidden && q('listing').hidden && q('notice').hidden`);
  await evaluate(`pause('lobby'); q('board').click(); buffered`);
  await click('#create');
  await evaluate(`release(); new Promise(resolve => setTimeout(resolve, 0))`);
  await check(`signal.aborted && !q('editor').hidden`);
  await evaluate(`const form = q('post'), fields = form.elements;
    fields.title.value = 'third'; fields.criteria.value = '核对'; fields.reward_g.value = 100; fields.deposit_g.value = 10;
    pause('post'); form.requestSubmit(); buffered`);
  await evaluate(`q('board').click(); form.requestSubmit()`);
  await check(`main.inert && !signal.aborted && calls === 1 && !q('editor').hidden && q('available').textContent === '1,000 G'`);
  await evaluate(`release(); pause('show'); buffered`);
  await check(`!main.inert && !q('detailPreview').hidden && q('message').textContent.includes('收据') && q('available').textContent === '待刷新'`);
  await evaluate(`release()`);
  await until(async () => (await evaluate(`!main.hasAttribute('aria-busy')`)).value);
  await check(`!main.inert && q('message').textContent.includes('收据') && q('available').textContent === '900 G'`);
  await evaluate(`pause('lobby'); q('board').click(); buffered`);
  await check(`!q('items').childElementCount && !q('pageStatus').textContent.includes('上次')`);
  await evaluate(`release()`);
  await until(async () => (await evaluate(`!main.hasAttribute('aria-busy')`)).value);
  await check(`q('items').textContent.includes('second') && !q('items').textContent.includes('third')`);
  await evaluate(`window.fetch = () => Promise.reject(Error('offline'))`);
  await click('#board');
  await check(`!main.inert && q('items').textContent.includes('second') && q('pageStatus').textContent.includes('未能更新')`);
  await evaluate(`window.fetch = (...args) => args[0] === '/v1/challenge' ? real(...args) : Promise.resolve(new Response(JSON.stringify({error:'unauthorized'}), {status:401}))`);
  await click('#board');
  await check(`q('listing').hidden && q('pageStatus').hidden && q('message').textContent.includes('失效')`);
  await evaluate(`pause('lobby'); q('board').click(); buffered`);
  await check(`!q('items').childElementCount`);
  await evaluate(`release()`);
});
