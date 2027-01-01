// Exercise the shipped modules and DOM without a guild, API fixtures or credentials.
import assert from 'node:assert/strict';
import {test} from 'node:test';
import {staticPage, until} from './trial.mjs';

test('Visitors can unfold the letter, cross the crystal and return without a guild request', async t => {
  const {evaluate, viewport} = await staticPage(t);
  for (const width of [1280, 390]) {
    await viewport(width);
    const result = await evaluate(`(async () => {
      const q = id => document.getElementById(id);
      const spot = q('portal').getBoundingClientRect();
      if (!q('gate').hidden || spot.right > innerWidth || spot.left < 0) return false;
      q('post').click();
      const letter = document.querySelector('dialog[open].paper');
      letter.querySelector(':scope > button').click();
      q('portal').click();
      return q('mailLabel').textContent === '已读的信';
    })()`);
    assert.equal(result.value,true);
    await until(async () => (await evaluate(`document.querySelector('#stage.inside #relics button') !== null`)).value);
    await evaluate(`document.getElementById('return').click()`);
    await until(async () => (await evaluate(`!document.querySelector('#stage.inside') && !document.getElementById('stage').getAnimations().length`)).value);
  }
  assert.equal((await evaluate(`performance.getEntriesByType('resource').filter(e=>e.initiatorType==='fetch').length`)).value,0);
});
test('The hall, correspondence and promise controls fit both widths', async t => {
  const {evaluate, viewport} = await staticPage(t);
  const check = async expression => assert.equal((await evaluate(expression)).value, true, expression);
  await evaluate(`window.q = id => document.getElementById(id)`);
  await check(`typeof q('login').onsubmit === 'function' && typeof q('join').onsubmit === 'function'`);
  await check(`[...document.querySelectorAll('[aria-controls]')].every(el => q(el.getAttribute('aria-controls')))`);
  await check(`[...document.querySelectorAll('nav button:not([aria-controls]), #jobLinks button, #surroundings, #openChat')].every(el => typeof el.onclick === 'function')`);
  await evaluate(`(async () => {
    const {view} = await import('./account.js');
    const {chatLine} = await import('./chat.js');
    const {articleBody} = await import('./reader.js');
    q('gate').hidden = true;
    q('guild').hidden = false;
    q('name').textContent = '很长很长的昵称';
    window.show = view;
    for (const sender of ['1111111111111111', '1111111111111112']) {
      const line = chatLine({sender, name: '春天', sent_at: new Date().toISOString(), body: '读到这里。'});
      q('chatter').append(line);
    }
    q('articles').append(articleBody('# 风从海上来\\n\\n**第一行** <img src=x>'));
  })()`);
  await check(`q('articles').textContent.includes('第一行') && !q('articles').querySelector('img')`);
  await check(`Array.from(q('chatter').children).every((line, index) => line.textContent.includes('春天') && line.textContent.includes('111111111111111' + (index + 1)) && line.textContent.includes('读到这里。'))`);
  await check(`(q('recipient').value = '春天', !q('recipient').checkValidity())`);
  await check(`(q('recipient').value = '1111111111111112', q('recipient').checkValidity())`);
  for (const width of [1280, 360]) {
    await viewport(width);
    await evaluate(`show('square'); q('myJobs').click()`);
    await check(`q('square').checkVisibility() && !q('listing').checkVisibility() && q('review').checkVisibility()`);
    await check(`document.documentElement.scrollWidth <= innerWidth`);
    await evaluate(`q('myJobs').click(); show('books')`);
    await check(`!q('square').checkVisibility() && q('articles').checkVisibility() && document.documentElement.scrollWidth <= innerWidth`);
    await evaluate(`show('community')`);
    await check(`q('findMember').checkVisibility() && document.documentElement.scrollWidth <= innerWidth`);
  }
  await evaluate(`(async () => {
    const {offer} = await import('./declarations.js');
    offer({promise_id: '2222222222222222', issuer: '1111111111111112', statement: '带回一封信'}, () => show('square'));
  })()`);
  await check(`q('detail').checkVisibility() && q('detail').textContent.includes('1111111111111112') && q('detail').querySelector('textarea').checkVisibility()`);
  await check(`document.documentElement.scrollWidth <= innerWidth`);
});

test('A missing guest article never triggers a member read', async t => {
  const {evaluate, navigate} = await staticPage(t);
  const url = (await evaluate(`(sessionStorage.setItem('guild-api', location.origin), new URL('guest.html?article=1111111111111111', location.href).href)`)).value;
  await navigate(url);
  await until(async () => (await evaluate(`document.title.includes('文献不可用')`)).value);
  const requests = await evaluate(`performance.getEntriesByType('resource').filter(e => e.initiatorType === 'fetch').map(e => new URL(e.name).pathname).join()`);
  const guest = await evaluate(`import('./api-generated.js').then(m => m.PATHS['guest-article'])`);
  assert.equal(requests.value, guest.value);
});
