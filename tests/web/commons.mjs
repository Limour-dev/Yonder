import {test} from 'node:test';
import {trial, until} from './trial.mjs';

test('An invitation quotes the guild rate before charging the wallet', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t, ['--ubi-daily', '7']);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '22'], '', 'A');
  await login('A');
  await evaluate(`window.prompt = text => { (window.prompts ??= []).push(text); return ''; };
    window.confirm = text => { window.quote = text; return true; }`);
  await click('#invite');
  await check(`prompts[0].includes('21 G') && quote.includes('22 G') && q('issued').open`);
  if (cli(['wallet'], '', 'A').available_g !== 0) throw Error('incorrect admission fee');
});

test('A resident can claim income and put a new seal in the hall', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await click('#income');
  await check(`q('incomeAmount').max === '1031' && q('available').textContent === '0 G'`);
  await evaluate(`q('incomeAmount').value='12'; window.prompt=()=> '10'`);
  await click('#collect');
  await check(`q('available').textContent === '12 G'`);
  await click('#newFund');
  await check(`q('available').textContent === '1 G' && q('publicFunds').textContent.includes('可用 10 G')`);
  await click('#publicFunds summary');
  await until(async () => (await evaluate(`q('publicFunds').textContent.includes('凭据')`)).value);
  await click('#possessions p button');
  await check(`q('possessions').lastChild.textContent.includes('拿起')`);
  if (!cli(['objects', '--hall'], '', 'A').items[0].seal) throw Error('no seal in hall');
});

test('A resident outside the hall can enter the star and fix an object there', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '31'], '', 'A');
  cli(['invite', '--outside', `${guild}/star`], '', 'A');
  cli(['join', 'B', `${guild}/star`], '', 'B');
  cli(['claim-ubi', '--amount', '3'], '', 'B');
  await login('B');
  await click('#income');
  await check(`q('objectSpace').disabled && !q('possessions').textContent.includes('放下')`);
  await evaluate(`window.prompt = () => '原野'`);
  await click('#possessions p button:last-child');
  await click('#benefits details summary');
  await click('#passages button');
  await check(`q('objectSpace').selectedOptions[0].text.includes('原野')`);
  await click('#mint');
  await click('#possessions p button');
  await click('#possessions div:last-child p button:last-child');
  await check(`q('possessions').textContent.includes('已固定') && q('available').textContent === '0 G'`);
});

test('A loose reference, a fixed star and shared grant authority stay distinct', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '4'], '', 'A');
  const {object_id, mark} = cli(['create-object'], '', 'A');
  const book = cli(['create-object'], '', 'A');
  const {space_id} = cli(['open-interior', book.object_id], '', 'A');
  cli(['enter-space', space_id], '', 'A');
  await login('A');
  await click('#income');
  await check(`q('objectSpace').value === '${space_id}'`);
  await evaluate(`window.prompt = () => '⟬${mark}⟭'`);
  await click('#gallery summary');
  await until(async () => (await evaluate(`!!q('displays').querySelector('button')`)).value);
  await click('#displays > button');
  await check(`q('displays').textContent.includes('${object_id}')`);
  await click('#displays p button:last-child');
  await check(`!q('displays').querySelector('p')`);
  await click('#possessions div p:nth-of-type(3) button:nth-of-type(2)');
  await check(`q('possessions').lastChild.textContent.includes('已固定')`);
  await evaluate(`q('authorities').parentElement.open = true`);
  await click('#authorities p button:last-child');
  await check(`q('authorities').firstChild.textContent.includes('在场者共享')`);
});

test('A ticket at the door lets a guest visit without a permanent grant', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '30'], '', 'A');
  const [{object_id}] = cli(['objects'], '', 'A').items;
  await login('A');
  await click('#income');
  await evaluate(`window.prompt = () => '${object_id}'`);
  await click('#possessions section button:nth-of-type(3)');
  await check(`q('passages').textContent.includes('凭物 ${object_id}')`);
  await click('#possessions section button:first-of-type');
  await check(`q('objectSpace').disabled && q('passages').textContent.includes('进入')`);
  cli(['invite', '--ticket', '--object', object_id, `${root}/ticket`], '', 'A');
  const guest = cli(['join', 'B', `${root}/ticket`]);
  const [entry] = cli(['passages']).items;
  if (!guest.ticket || entry.object_id !== object_id) throw Error('the passage must stay on the ticket');
});

test('A resident can discover and close a notice without a contract', async t => {
  const {cli, guild, login, click, check, evaluate} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  await login('A');
  await check(`q('heading').textContent === '告示板'`);
  await click('#create');
  await evaluate(`q('postIssue').elements.title.value = 'Index'; q('postIssue').elements.body.value = 'Which approach?'`);
  await click('#postIssue button');
  await check(`q('detail').textContent.includes('Which approach?')`);
  await check(`!q('detail').querySelector('textarea') && !q('detail').textContent.includes('发表讨论')`);
  await click('#detail pre + button');
  await check(`q('detail').textContent.includes('已关闭') && q('detail').textContent.includes('Which approach?') &&
    !/重新打开|编辑事项|关闭事项/.test(q('detail').textContent)`);
  await click('#board');
  await check(`q('items').textContent.includes('还没有开放的事项')`);
  await click('#closed');
  await check(`q('items').textContent.includes('Index')`);
  await check(`q('items').textContent.includes('发布于') && !q('items').textContent.includes('有相关承诺')`);
});

test('Only an explicit personal view brings space work back to the desk', async t => {
  const {cli, guild, login, click, check} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const space = cli(['create-space', 'Studio'], '', 'A').space_id;
  const issue = cli(['post-issue', 'Notes', '--space-id', space], 'Studio materials', 'A').issue_id;
  cli(['make-promise', 'Studio review', '--space-id', space, '--issue-id', issue], '', 'A');
  await login('A');
  await click('#myJobs');
  await click('#promises');
  await check(`q('heading').textContent === '我的公开承诺' && !q('items').textContent.includes('Studio')`);
  await click('#outstanding');
  await check(`q('items').textContent.includes('Studio review') && q('items').textContent.includes('${space}')`);
  await click('#items article button + button');
  await check(`q('detail').textContent.includes('Studio materials') && q('detail').textContent.includes('在空间内作出承诺')`);
});

test('Only the recipient can take an object from a letter and send it back', async t => {
  const {cli, guild, root, login, click, check, evaluate, skillClient} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  cli(['claim-ubi', '--amount', '31'], '', 'A');
  cli(['invite', `${root}/B.invite`], '', 'A');
  const {member_id} = cli(['join', 'B', `${root}/B.invite`]);
  const [{object_id}] = cli(['objects'], '', 'A').items;
  const skill = skillClient('A');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const [star] = skill(['list', 'objects', hall]).match(/⟬O\d+⟭/);
  const {node_id, guild_id} = cli(['me']);
  skill(['send', `U:${node_id}:${guild_id}:${member_id}`, '--object', star], `A star ${star}`);
  const [{room_id}] = cli(['inbox']).items;
  await login('B');
  await click('#talk');
  await click('#inbox button');
  await check(`!q('encloseLabel').hidden && q('messages').textContent.includes('${object_id}')`);
  await check(`q('messages').querySelector('.objectRef').textContent.includes('随信唯一物')`);
  await click('#messages .chatLine small button');
  await check(`q('messages').textContent.includes('已取走')`);
  await check(`q('messages').querySelector('.objectRef').textContent.includes('唯一物标记')`);
  await evaluate(`q('encloseObjects').value = '${object_id}'; q('chatBody').value = 'Returning it'`);
  await click('#sendMessage');
  await check(`q('messages').textContent.includes('Returning it') && !q('encloseObjects').value`);
  const [back, first] = cli(['messages', room_id], '', 'A').items;
  if (!first.attachments[0].taken || back.attachments[0].object_id !== object_id || back.attachments[0].taken)
    throw Error('the second deposit must not refill the original');
});

test('A mark in a letter can be quoted without inventing a local target', async t => {
  const {cli, guild, login, click, check, evaluate, skillClient} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const skill = skillClient('A');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const {mark, ref} = JSON.parse(skill(['mark', '--format', 'json']));
  skill(['send', hall, '--public'], `Again: ${mark}`);
  await login('A');
  await click('#talk');
  await check(`document.querySelector('#messages .objectRef')?.title === '⟬${ref}⟭'`);
  await evaluate(`q('chatBody').value = document.querySelector('#messages .objectRef').title`);
  await click('#sendMessage');
  await check(`document.querySelectorAll('#messages .objectRef[title="⟬${ref}⟭"]').length === 2`);
  await click('#compose summary');
  await click('#markInsert');
  await check(`/^⟬Z(:[0-7][0-9a-f]{15}){3}⟭$/.test(q('chatBody').value)`);
  const {value: fresh} = await evaluate(`q('chatBody').value`);
  await click('#sendMessage');
  await check(`document.querySelector('#messages .chatLine:last-child .objectRef')?.title === '${fresh}'`);
  const [{object_id, mark: paired}] = cli(['objects'], '', 'A').items;
  await evaluate(`q('chatBody').value = '⟬${paired}⟭'`);
  await click('#sendMessage');
  await check(`document.querySelector('#messages .chatLine:last-child .objectRef')?.title === '⟬${paired}⟭'`);
  await click('#messages .chatLine:last-child .objectRef');
  await check(`q('message').textContent.includes('唯一物 ${object_id}')`);
  if (cli(['objects'], '', 'A').items[0].object_id !== object_id) throw Error('a mention moved the object');
});

test('Open a cited notice beside a letter without interpreting local codes in prose', async t => {
  const {cli, guild, login, click, check, evaluate, skillClient} = await trial(t);
  cli(['join', 'A', `${guild}/root.invite`], '', 'A');
  const skill = skillClient('A');
  const [hall] = skill(['list', 'guilds']).match(/⟬G\d+⟭/);
  const [issue] = skill(['publish', 'issue', hall, 'Index'], 'Compare two methods').match(/⟬I\d+⟭/);
  skill(['send', hall, '--public'], `See ${issue}, not @I999.`);
  await login('A');
  await click('#talk');
  await check(`q('messages').textContent.includes('@I999')`);
  await click('#messages .objectRef');
  await check(`document.querySelector('dialog.objectReader pre')?.textContent === 'Compare two methods'`);
  await click('dialog.objectReader button');
  await evaluate(`q('mentionKind').value = 'I'; q('mentionId').value = document.querySelector('#messages .objectRef').title.slice(-17, -1)`);
  await click('#compose summary');
  await click('#mentionInsert');
  await check(`/^⟬I[0-7][0-9a-f]{15}⟭$/.test(q('chatBody').value)`);
  await click('#sendMessage');
  await check(`document.querySelectorAll('#messages .objectRef').length === 2`);
  await evaluate(`q('chatBody').value = 'first\\n- middle\\n- last'`);
  await click('#sendMessage');
  await evaluate(`const buttons = q('messages').querySelectorAll('button.mention'); buttons[buttons.length - 1].click();
    q('chatBody').value = q('chatBody').value.replace('⟭', ':I2⟭')`);
  await click('#sendMessage');
  await click('#messages .chatLine:last-child .objectRef');
  await check(`document.querySelector('dialog.objectReader pre')?.textContent === '- last'`);
});

test('A published reservation form can be filled without authorizing a transfer', async t => {
  const {cli, guild, root, login, click, check, evaluate} = await trial(t);
  const alice = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['claim-ubi', '--amount', '1031'], '', 'A');
  cli(['invite', `${root}/invite`], '', 'A');
  const bob = cli(['join', 'B', `${root}/invite`]).member_id;
  const work = cli(['make-promise', 'Compare two indexes']).promise_id;
  cli(['create-clause', 'Grant', 'Check {item}', '--reviewer', alice, '--duration-seconds', '600']);
  await login('A');
  await click('#clauses');
  await click('#items article button');
  await evaluate(`q('detail').querySelector('textarea').value = 'timings'; q('detail').querySelector('input').value = '25'`);
  await click('#detail label + button');
  await check(`q('detail').textContent.includes('Check timings') && q('detail').textContent.includes('600')`);
  await evaluate(`q('detail').querySelector('div input').value = '${work}'`);
  await click('#detail div label + button');
  await check(`q('detail').textContent.includes('${bob}') && q('detail').textContent.includes('Compare two indexes')`);
  if (cli(['wallet'], '', 'A').available_g !== 1000) throw Error('preview moved money');
  await click('#detail button:last-child');
  await check(`q('items').textContent.includes('Check timings')`);
  await check(`q('available').textContent === '975 G' && q('outstanding').textContent.includes('未结束 1')`);
  if (cli(['wallet'], '', 'A').available_g !== 975) throw Error('reservation missing');
});

test('Read an immutable delivery before approving one specific reservation', async t => {
  const {cli, guild, root, login, click, check} = await trial(t);
  const alice = cli(['join', 'A', `${guild}/root.invite`], '', 'A').member_id;
  cli(['claim-ubi', '--amount', '1031'], '', 'A');
  cli(['invite', `${root}/invite`], '', 'A');
  const bob = cli(['join', 'B', `${root}/invite`]).member_id;
  const work = cli(['make-promise', 'Compare indexes']).promise_id;
  const pledge = cli(['back-promise', work, bob, 'Check timings', '--amount', '25', '--duration-seconds', '600', '--reviewer', alice], '', 'A');
  cli(['fulfil-promise', work], 'Timing report');
  await login('A');
  await click('#myJobs');
  await click('#review');
  await check(`q('items').textContent.includes('Check timings')`);
  await click('#items article button');
  await check(`q('detail').textContent.includes('Timing report') && q('detail').textContent.includes('Compare indexes')`);
  await click('#detail button:last-child');
  await check(`q('detail').textContent.includes('已付款')`);
  await check(`q('escrow').textContent === '0 G' && q('outstanding').textContent.includes('未结束 0')`);
  if (cli(['wallet']).available_g !== 25) throw Error('payment not received');
  await click('#myJobs');
  await click('#promises');
  await check(`q('items').textContent.includes('已付款')`);
  await click('#items article > div > button');
  await check(`q('items').textContent.includes('资金承诺 ${pledge.promise_id}')`);
  await click('#items article button');
  await check(`q('detail').textContent.includes('${alice} 已确认') && q('detail').textContent.includes('结算凭据')`);
});
