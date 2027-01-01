import {$, text, money} from './ui.js';
import {api, full, member, run, socialButton} from './runtime.js';
import {view, renderAccount, invitation} from './account.js';
import {transfer} from './cards.js';
import {disclosure, related} from './related.js';
import {showUnread, chatLine} from './chat.js';
import {doorway} from './explore.js';
import {ask} from './questions.js';
import {newPromise, offerOriginal} from './reuse.js';
import {revisionInbox} from './revisions.js';
import {offer, outcome, recordPromise, review, versions} from './declarations.js';

const promiseFilters = {
  promises: {personal: 'issued'}, outstanding: {personal: 'issued', outstanding: true},
  beneficiary: {personal: 'beneficiary'}, review: {personal: 'review'}, publicPromises: {},
};
const titles = {promises: '我的承诺', beneficiary: '给我的保障', review: '邀我确认', publicPromises: '公开承诺',
  outstanding: '我的未结束承诺（含已离开的空间）', invites: '邀请记录', history: '账本'};
export let listing;

export function renderLobby(snapshot) {
  renderAccount(snapshot, snapshot.wallet);
  view('square');
  const {public: lines, unread} = snapshot.chat;
  showUnread(unread.dm + unread.group);
  revisionInbox(snapshot.chat.revision_unread);
  $('chatter').replaceChildren(...lines.map(item => chatLine(item)));
  if (!lines.length) $('chatter').append(text('p', '暂无公开来信摘录。公会也可以不设公屏。'));
}

export async function openHall() {
  renderLobby(await api('lobby'));
}
$('hall').onclick = () => run(openHall);

function promiseCard(p, back) {
  const card = text('article', '', 'panel entry');
  if (p.space_id) card.append(text('strong', `空间 ${p.space_id} · 当前及以后加入的成员可见`));
  card.append(text('small', `${p.issuer} · ${outcome[p.outcome] ?? '未结束'} · ${p.promise_id}`), text('pre', p.statement));
  if (p.completion_id) card.append(text('small', `${p.completed_at} · 凭据 ${p.completion_id}`));
  const g = p.guarantee;
  if (g) card.append(text('p', `${money(g.amount_g)} → ${g.recipient_id} · ${g.deadline_at} 前同一版须 ${g.required} 人确认`),
    text('small', `确认人：${g.reviewer_ids.join('、')} · ${g.confirmations.length} 次确认`),
    socialButton('核对工作与交付', () => review(p.promise_id, back, p.delivery_id)));
  else if (p.issuer !== member && p.outcome !== 'withdrawn')
    card.append(socialButton('提供资金保障', () => offer(p, back, () => list('promises'))));
  if (!g) card.append(disclosure('阅读交付', async panel => {
    const body = text('pre', '尚未交付');
    const select = async delivery_id => {
      const data = await full('promise', {promise_id: p.promise_id, delivery_id});
      if (data.delivery_id) body.replaceChildren(text('small', data.delivery_id), text('pre', data.delivery));
    };
    panel.append(body);
    await select();
    await versions(panel, p.promise_id, select);
  }));
  if (g && (p.issuer === member || g.recipient_id === member) && p.completion_id)
    card.append(related('核对这次结算的个人流水', 'history', {event_id: p.completion_id}, transfer, '本人的账本没有这笔流水。'));
  if (!g && p.outcome !== 'withdrawn' && p.issuer === member) {
    const submit = partial => {
      const audience = p.space_id ? '空间成员及约定当事人可见' : '全公会可见';
      const body = prompt(`写下交付内容。${audience}，提交后不可修改，不代表已经验收。`);
      if (body?.trim()) return recordPromise('fulfil-promise', {promise_id: p.promise_id, body, ...(partial && {partial})}, back);
    };
    card.append(socialButton(p.outcome ? '补交' : '分次交付', () => submit(true)));
    if (!p.outcome) card.append(socialButton('声明履行', () => submit(false)), socialButton('撤回', () => {
      if (confirm('撤回自己的承诺？无交付的担保将原路退回；已有交付仍可确认。'))
        return recordPromise('withdraw-promise', {promise_id: p.promise_id}, back);
    }));
  }
  card.append(doorway('探索承诺', 'V', p.promise_id));
  offerOriginal(card, 'signature', p);
  return card;
}

export async function list(action, before, space_id) {
  const filters = space_id ? {space_id} : promiseFilters[action];
  const page = filters ? await full('promises', {...filters, before}) : await api(action, {before});
  listing = action;
  view('listing', action);
  $('heading').textContent = space_id ? `空间承诺 · ${space_id}` : titles[action];
  const items = $('items');
  const reload = () => list(action, undefined, space_id);
  if (!before) {
    items.replaceChildren();
    if (action === 'publicPromises') items.append(ask('promises', {}));
    if (action === 'promises') items.append(socialButton(space_id ? '在此签署承诺' : '作出独立公开承诺', () => newPromise(space_id ? {space_id} : {}, reload)));
  }
  const render = action === 'history' ? transfer : action === 'invites' ? invitation : promiseCard;
  items.append(...page.items.map(item => render(item, reload)));
  if (!items.children.length) items.append(text('p', '暂无记录。'));
  $('refresh').onclick = () => run(reload);
  $('more').hidden = !page.next_before;
  $('more').onclick = () => run(() => list(action, page.next_before, space_id));
}

for (const id of Object.keys(titles)) {
  const tab = id === 'history' ? 'ledger' : id;
  $(tab).onclick = () => run(() => list(id));
}
