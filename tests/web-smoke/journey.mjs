import {test} from 'node:test';
import {trial, until} from './trial.mjs';
import {tradeRoles} from './journey/roles.mjs';
import {collaborate} from './journey/collaboration.mjs';
import {subcontract} from './journey/subcontract.mjs';
import {shareLessons} from './journey/citations.mjs';
import {resolveDisputes} from './journey/disputes.mjs';
import {checkRetakes} from './journey/retakes.mjs';

// Keep one trial: later steps rely on earlier jobs, balances and the current browser page.
test('Web ↔ CLI: both roles, lost response, private text, directed offers, timed subcontracting and Q&A with library citations', {timeout: 90000}, async t => {
  const clients = await trial(t);
  const balance = who => clients.cli(['wallet'], '', who).available_g;
  const members = await tradeRoles(clients);
  await collaborate(clients, members);
  await subcontract(clients, members.key, balance);
  await shareLessons(clients);
  await resolveDisputes(clients, members);
  await checkRetakes(clients, balance);
});


test('A long article is one Markdown document for both the author and a guest', async t => {
  const {cli, guild, login, click, check, evaluate, open} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await click('#library');
  await click('#newArticle');
  await evaluate(`q('articleTitle').value = '夜航';
    q('articleBody').value = '开头\\n\\n~~~\\n' + '海🌏'.repeat(151000) + '<img>\\n~~~\\n\\n**尾声**'`);
  await click('#shareArticle');
  await click('#articleForm button[type=submit]');
  await click('#articles button');
  const complete = `document.querySelector('.articleBody code')?.textContent === '海🌏'.repeat(151000) + '<img>' &&
    document.querySelector('.articleBody strong')?.textContent === '尾声' && !document.querySelector('img')`;
  await check(complete);
  await click('#reader .guestAccess');
  const path = (await evaluate('location.pathname.slice(1)')).value;
  await open(path);
  await until(async () => (await evaluate(complete)).value);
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
    await evaluate(`q('discussionBody').value = '~~~\\n' + '海🌏'.repeat(151000) + '${label}\\n~~~'`);
    await click('#shareDiscussion');
    await click('#discussionForm button[type=submit]');
  }
  await check(`[...q('discussionPosts').querySelectorAll('code')].map(n => n.textContent).join('') ===
    '海🌏'.repeat(151000) + '首帖' + '海🌏'.repeat(151000) + '回复'`);
  const {post_id} = cli(['search-discussions', '回复'], '', 'A').items[0];
  await evaluate(`q('discussionId').value = '${post_id}'`);
  await click('#findPost');
  await check(`q('discussionPosts').querySelector('code').textContent === '海🌏'.repeat(151000) + '回复'`);
});
