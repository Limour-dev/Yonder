import {$, text, money} from './ui.js';
import {api, full, member, run, socialButton, write} from './runtime.js';
import {view, renderAccount, invitation} from './account.js';
import {transfer} from './cards.js';
import {disclosure, related} from './related.js';
import {showUnread, chatLine} from './chat.js';
import {doorway} from './explore.js';
import {ask} from './questions.js';
import {nearby} from './presence.js';
import {revisionInbox} from './revisions.js';

import {clauseCard, compose, editIssue, offer, outcome, recordPromise, review} from './declarations.js';

const relations = {
  promises: {personal: 'issued'}, outstanding: {personal: 'issued', include_spaces: true, outstanding: true},
  beneficiary: {personal: 'beneficiary'}, review: {personal: 'review'}, publicPromises: {},
};
const titles = {issues: '告示板', closed: '已关闭事项', promises: '我的公开承诺', clauses: '格式条款',
  beneficiary: '给我的保障', review: '邀我确认', publicPromises: '公开承诺',
  outstanding: '我的未结束承诺（含当前空间）',
  invites: '邀请记录', history: '账本'};
export let listing;

export function renderLobby(snapshot) {
  renderAccount(snapshot, snapshot.wallet);
  const hall = $('square').querySelector('.hallHead');
  if (!hall.querySelector('.nearby')) hall.append(nearby({guild_id: snapshot.guild_id}, '公会大厅'));
  paint('issues', snapshot.issues);
  const {public: lines, unread} = snapshot.chat;
  showUnread(unread.dm + unread.group);
  revisionInbox(snapshot.chat.revision_unread);
  $('chatter').replaceChildren(...lines.map(item => chatLine(item)));
  if (!lines.length) $('chatter').append(text('p', '暂无公屏摘录。来打个招呼吧。'));
}

function promiseCard(p, back, linked) {
  const card = text('article', '', 'panel entry');
  if (p.space_id) card.append(text('strong', `空间 ${p.space_id} · 当前及以后加入的成员可见`));
  card.append(text('small', `${p.issuer} · ${outcome[p.outcome] ?? '未结束'} · ${p.promise_id}`), text('pre', p.statement));
  if (p.clause_revision_id) card.append(text('small', `签署所用条款版本 ${p.clause_revision_id}`));
  if (p.completion_id) card.append(text('small', `${p.completed_at} · 凭据 ${p.completion_id}`));
  const g = p.guarantee;
  if (g) card.append(text('p', `${money(g.amount_g)} → ${g.recipient_id} · ${g.deadline_at} 前须全部确认`),
    text('small', `确认人：${g.reviewer_ids.join('、')} · 已确认 ${g.confirmations.length} 人`));
  if (g) card.append(socialButton('核对工作与交付', () => review(p.promise_id, back)));
  else if (!p.space_id && p.issuer !== member && p.outcome !== 'withdrawn')
    card.append(socialButton('提供资金保障', () => offer(p, back, () => list('promises'))));
  if (p.issuer === member) {
    const {promise_id} = p;
    if (linked) card.append(socialButton('从事项摘下', () => write('detach-promise', {promise_id, issue_id: linked}, back)));
    else card.append(socialButton('展示在事项上', async () => {
      const issue_id = prompt(p.space_id ? '同一空间内的事项 ID' : '公开事项的完整 ID')?.trim();
      if (!issue_id) return;
      const issue = await full('issue', {issue_id});
      if (issue.space_id !== p.space_id) throw Error('只能展示在同一范围的事项上。');
      if (confirm(`在「${issue.title}」上展示这份承诺？不会改变签名。`))
        return write('attach-promise', {promise_id, issue_id}, () => showIssue(issue_id, p.space_id));
    }));
  }
  if (p.subject_issue_id) card.append(socialButton('查看原事项', () => showIssue(p.subject_issue_id, p.space_id)));
  if (p.outcome === 'fulfilled') card.append(disclosure('阅读交付', async panel => {
    const data = await full('promise', {promise_id: p.promise_id});
    panel.append(text('pre', data.delivery));
  }));
  if (g && (p.issuer === member || g.recipient_id === member) && p.completion_id)
    card.append(related('核对这次结算的个人流水', 'history', {event_id: p.completion_id}, transfer, '本人的账本没有这笔流水。'));
  if (!g && !p.outcome && p.issuer === member) {
    card.append(socialButton('声明履行', () => {
      const audience = p.space_id ? '空间当前及以后加入的成员可见' : '全公会可见';
      const body = prompt(`写下交付内容。${audience}，提交后不可修改，不代表已经验收。`);
      if (body?.trim()) return recordPromise('fulfil-promise', {promise_id: p.promise_id, body}, back);
    }), socialButton('撤回', () => {
      if (confirm('撤回自己的声明？已签署的原文仍然保留。'))
        return recordPromise('withdraw-promise', {promise_id: p.promise_id}, back);
    }));
  }
  card.append(doorway('探索承诺', 'V', p.promise_id));
  return card;
}

function row(action, item) {
  if (action === 'history') return transfer(item);
  if (action === 'invites') return invitation(item);
  const back = () => list(action);
  if (action in relations) return promiseCard(item, back);
  if (action === 'clauses') return clauseCard(item, back, () => list('promises'));
  const node = text('article', '', 'panel entry');
  const activity = `发布于 ${new Date(item.created_at).toLocaleString()}`;
  node.append(text('strong', item.title), text('small', item.author),
    text('small', activity + (item.has_promises ? ' · 有相关承诺' : '')),
    socialButton('打开事项 →', () => showIssue(item.issue_id)));
  return node;
}

function paint(action, page, append = false) {
  listing = action;
  view('listing', action);
  $('heading').textContent = titles[action];
  const questions = {issues: ['issues', {}], closed: ['issues', {closed: true}], publicPromises: ['promises', {}], clauses: ['clauses', {}]};
  $('listQuestion').replaceChildren(...(questions[action] ? [ask(...questions[action])] : []));
  const items = $('items');
  if (!append) items.replaceChildren();
  if (!append && action === 'clauses') items.append(socialButton('新建条款', () => compose(() => list(action))));
  if (!append && action === 'promises') items.append(socialButton('作出独立公开承诺', () => {
    const statement = prompt('公会见证原文，不产生付款。');
    if (statement?.trim()) return recordPromise('make-promise', {statement}, () => list(action));
  }));
  items.append(...page.items.map(item => row(action, item)));
  if (!items.children.length) items.append(text('p', action === 'issues' ? '还没有开放的事项。' : '暂无记录。'));

  $('refresh').onclick = () => run(() => list(action));
  $('more').hidden = !page.next_before;
  $('more').onclick = () => run(() => list(action, page.next_before));
}

export async function list(action, before) {
  if (action === 'issues' && !before) return renderLobby(await api('lobby'));
  const filters = action === 'closed' ? {closed: true} : relations[action];
  const operation = action in relations ? 'promises' : action === 'closed' ? 'issues' : action;
  const page = await api(operation, {...filters, before});
  paint(action, page, !!before);
}

function threadPage(action, query, result, render) {
  const section = text('div', '', 'stack');
  function append(page) {
    section.append(...page.items.map(render));
    if (page.next_before) {
      const more = socialButton('加载更多', async () => {
        const next = await full(action, {...query, before: page.next_before});
        more.remove();
        append(next);
      });
      section.append(more);
    }
  }
  append(result);
  return section;
}

async function showIssue(issue_id, space_id) {
  const query = {issue_id};
  const scope = space_id ? {issue_id, space_id} : query;
  const [issue, promises] = await Promise.all([full('issue', query), api('promises', scope)]);
  const box = $('detail');
  view('detail');
  box.replaceChildren(socialButton('← 告示板', () => list('issues')), text('h2', issue.title),
    text('small', `${issue.author} · ${issue.closed_at ? '已关闭' : '开放'} · ${issue_id}`), text('pre', issue.body));
  if (space_id) box.append(text('strong', `空间 ${space_id} · 当前及以后加入的成员可见`));
  const reload = () => showIssue(issue_id, space_id);
  if (issue.author === member) box.append(socialButton(issue.closed_at ? '重新打开' : '关闭事项', () =>
    write(issue.closed_at ? 'reopen-issue' : 'close-issue', query, reload)));
  if (issue.author === member) box.append(socialButton('编辑事项', () => editIssue(issue, reload)));
  const trails = text('div', '', 'trails');
  trails.append(doorway('探索事项', 'I', issue_id), nearby({issue_id}, issue.title));
  box.append(trails);
  box.append(text('h3', '相关承诺'), threadPage('promises', scope, promises, p => promiseCard(p, reload, issue_id)),
  socialButton(space_id ? '在空间内作出承诺' : '作出公开承诺', () => {
    const statement = prompt('以自己的名义作出声明。公会见证原文，不产生付款。');
    if (statement?.trim()) return recordPromise('make-promise', {...scope, statement}, reload);
  }));
}

for (const id of Object.keys(titles)) {
  const tab = {issues: 'board', history: 'ledger'}[id] ?? id;
  $(tab).onclick = () => run(() => list(id));
}
$('create').onclick = () => run(() => view('editor'));
$('postIssue').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  run(() => write('post-issue', data, receipt => {
    $('postIssue').reset();
    return showIssue(receipt.issue_id);
  }));
};
