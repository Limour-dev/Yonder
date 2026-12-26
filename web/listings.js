import {$, text, money} from './ui.js';
import {api, full, member, run, socialButton, write} from './runtime.js';
import {view, renderAccount, invitation} from './account.js';
import {transfer} from './cards.js';
import {showUnread, chatLine} from './chat.js';

import {clauseCard, compose, editIssue, offer, review} from './declarations.js';

const relations = {promises: 'issued', beneficiary: 'beneficiary', review: 'review', publicPromises: undefined};
const titles = {issues: '告示板', closed: '已关闭事项', promises: '我的公开承诺', clauses: '格式条款',
  beneficiary: '给我的保障', review: '邀我确认', publicPromises: '公开承诺',
  invites: '邀请记录', history: '账本'};
export let listing;

export function renderLobby(snapshot) {
  renderAccount(snapshot, snapshot.wallet);
  paint('issues', snapshot.issues);
  const {public: lines, unread} = snapshot.chat;
  showUnread(unread.dm + unread.group);
  $('chatter').replaceChildren(...lines.map(item => chatLine(item)));
  if (!lines.length) $('chatter').append(text('p', '暂无公屏摘录。来打个招呼吧。'));
}

function promiseCard(p, back, linked) {
  const card = text('article', '', 'panel entry');
  const outcome = {fulfilled: '已声明履行', paid: '已付款', refunded: '已退回', withdrawn: '已撤回'};
  card.append(text('small', `${p.issuer} · ${outcome[p.outcome] ?? '未结束'} · ${p.promise_id}`), text('pre', p.statement));
  const g = p.guarantee;
  if (g) card.append(text('p', `${money(g.amount_g)} → ${g.recipient_id} · ${g.deadline_at} 前须全部确认`),
    text('small', `确认人：${g.reviewer_ids.join('、')} · 已确认 ${g.confirmed_by.length} 人`));
  if (g) card.append(socialButton('核对工作与交付', () => review(p.promise_id, back)));
  else if (p.issuer !== member && p.outcome !== 'withdrawn')
    card.append(socialButton('提供资金保障', () => offer(p, back, () => list('promises'))));
  if (p.issuer === member) {
    const {promise_id} = p;
    if (linked) card.append(socialButton('从事项摘下', () => write('detach-promise', {promise_id, issue_id: linked}, back)));
    else card.append(socialButton('展示在事项上', async () => {
      const issue_id = prompt('公开事项的完整 ID')?.trim();
      if (!issue_id) return;
      const issue = await full('issue', {issue_id});
      if (!issue.space_id && confirm(`在「${issue.title}」上展示这份承诺？不会改变签名。`))
        return write('attach-promise', {promise_id, issue_id}, () => showIssue(issue_id));
    }));
  }
  if (p.subject_issue_id) card.append(socialButton('查看原事项', () => showIssue(p.subject_issue_id)));
  if (p.outcome === 'fulfilled') card.append(socialButton('阅读交付', async () => {
    const data = await full('promise', {promise_id: p.promise_id});
    card.append(text('pre', data.delivery));
  }));
  if (!g && !p.outcome && p.issuer === member) {
    card.append(socialButton('声明履行', () => {
      const body = prompt('写下交付内容。公开后不可修改，不代表已经验收。');
      if (body?.trim()) return write('fulfil-promise', {promise_id: p.promise_id, body}, () => list('promises'));
    }), socialButton('撤回', () => {
      if (confirm('撤回自己的声明？已签署的原文仍然保留。'))
        return write('withdraw-promise', {promise_id: p.promise_id}, () => list('promises'));
    }));
  }
  return card;
}

function row(action, item) {
  if (action === 'history') return transfer(item);
  if (action === 'invites') return invitation(item);
  const back = () => list(action);
  if (action in relations) return promiseCard(item, back);
  if (action === 'clauses') return clauseCard(item, back, () => list('promises'));
  const node = text('article', '', 'panel entry');
  const date = new Date(item.last_comment_at ?? item.created_at).toLocaleString();
  const activity = item.last_comment_at ? `最近讨论 ${date}` : `发布于 ${date}`;
  node.append(text('strong', item.title), text('small', item.author),
    text('small', activity + (item.has_promises ? ' · 有相关承诺' : '')),
    socialButton('打开事项 →', () => showIssue(item.issue_id)));
  return node;
}

function paint(action, page, append = false) {
  listing = action;
  view('listing', action);
  $('heading').textContent = titles[action];
  const items = $('items');
  if (!append) items.replaceChildren();
  if (!append && action === 'clauses') items.append(socialButton('新建条款', () => compose(() => list(action))));
  if (!append && action === 'promises') items.append(socialButton('作出独立公开承诺', () => {
    const statement = prompt('公会见证原文，不产生付款。');
    if (statement?.trim()) return write('make-promise', {statement}, () => list(action));
  }));
  items.append(...page.items.map(item => row(action, item)));
  if (!items.children.length) items.append(text('p', action === 'issues' ? '还没有开放的事项。' : '暂无记录。'));
  $('refresh').onclick = () => run(() => list(action));
  $('more').hidden = !page.next_before;
  $('more').onclick = () => run(() => list(action, {}, page.next_before));
}

export async function list(action, filters = {}, before) {
  if (action === 'issues' && !before) return renderLobby(await api('lobby'));
  if (relations[action]) filters = {personal: relations[action]};
  if (action === 'closed') filters = {closed: true};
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

async function showIssue(issue_id) {
  const query = {issue_id};
  const [issue, notes, promises] = await Promise.all([
    full('issue', query), full('issue-comments', query), api('promises', query)]);
  const box = $('detail');
  view('detail');
  box.replaceChildren(socialButton('← 告示板', () => list('issues')), text('h2', issue.title),
    text('small', `${issue.author} · ${issue.closed_at ? '已关闭' : '开放'} · ${issue_id}`), text('pre', issue.body));
  const reload = () => showIssue(issue_id);
  if (issue.author === member) box.append(socialButton(issue.closed_at ? '重新打开' : '关闭事项', () =>
    write(issue.closed_at ? 'reopen-issue' : 'close-issue', query, reload)));
  if (issue.author === member) box.append(socialButton('编辑事项', () => editIssue(issue, reload)));
  box.append(text('h3', '讨论与成果'), threadPage('issue-comments', query, notes, note => {
    const node = text('article', '', 'panel entry');
    node.append(text('small', `${note.author} · ${new Date(note.created_at).toLocaleString()}`), text('pre', note.body));
    if (note.article_id) node.append(text('small', `文献 ${note.article_id}`));
    return node;
  }));
  const input = document.createElement('textarea');
  input.placeholder = '留下进展、问题或成果，无需领取事项。';
  input.setAttribute('aria-label', '公开讨论');
  box.append(input, socialButton('发表讨论', () => {
    if (input.value.trim()) return write('comment-issue', {...query, body: input.value}, reload);
  }), text('h3', '相关承诺'), threadPage('promises', query, promises, p => promiseCard(p, reload, issue_id)),
  socialButton('作出公开承诺', () => {
    const statement = prompt('以自己的名义作出声明。公会见证原文，不产生付款。');
    if (statement?.trim()) return write('make-promise', {...query, statement}, reload);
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
