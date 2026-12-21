import {$, text, money, workStates, offerStates, taskLabels} from './ui.js';
import {pageRead, run} from './runtime.js';
import {view, renderAccount, invitation} from './account.js';
import {show} from './tasks.js';
import {card, transfer, posting, review, outcome, unfinished, workerDispute, attempt, workEntry,
  currentTaskButton, appendChildReviews} from './cards.js';
import {showUnread, chatLine, creditSummary} from './chat.js';

export {list, listing, renderLobby};

let listing;

const directed = {target: '指定给你', priority: '限时优先'};
function renderDirected({reason_counts, earliest_priority_until}) {
  $('directed').hidden = false;
  for (const [reason, label] of Object.entries(directed)) {
    const count = reason_counts[reason];
    $(reason).textContent = count ? `${label}（${count} 条新提醒）` : label;
  }
  $('priorityDeadline').textContent = earliest_priority_until ? `新提醒最早优先截止 ${earliest_priority_until}` : '';
}

function opportunity(row) {
  const node = workEntry(row);
  if (row.tags || row.language) node.append(text('small', taskLabels(row)));
  const reason = row.reason === 'priority' ? `你优先至 ${row.priority_until}` : directed.target;
  node.append(text('span', `${reason} · v${row.version} · 限时 ${row.duration_seconds} 秒`),
    text('small', `赏金 ${money(row.reward_g)} · 押金 ${money(row.deposit_g)} · 发布者 ${row.publisher}`),
    currentTaskButton(row));
  return node;
}

const listings = {
  list: ['委托栏 · 我可接取的委托', card, '暂无可接取的委托。自己的发单和接单请到「我的委托」查看。'],
  opportunities: ['等你查看的委托', opportunity, '暂时没有匹配的待接单。可回大厅查看可接取的委托。'],
  history: ['我的流水', transfer, '暂无流水。'],
  postings: ['我发布的委托 · 待接与执行中', posting, '暂无待接或执行中的委托。已提交的委托请看「待验收与异议」。'],
  reviews: ['我发布的委托 · 待验收与异议', review, '暂无待验收或有异议的交付。'],
  outcomes: ['我发布的委托 · 结案记录', outcome, '暂无已验收、和解或撤单的委托。'],
  work: ['我的待交付 · 按截止时间排列', unfinished, '没有待交付的委托。提交后可在「我已提交」跟进验收。'],
  deliveries: ['我已提交 · 尚未结案', review, '没有尚未结案的交付。可在「履约记录 → 只看结案」核对实收与退押。'],
  disputes: ['我接的委托 · 未解决的异议', workerDispute, '暂无未解决的接单异议。'],
  attempts: ['我的履约记录', attempt, '还没有接过委托。'],
  closed: ['我的履约记录 · 最近结案在前', attempt, '还没有已结案的接单。'],
  invites: ['邀请记录', invitation, '暂无邀请。点击「生成邀请码」发出第一份邀请。'],
};

function renderClaimReminders({publisher, worker}) {
  const panel = $('claimReminders');
  panel.replaceChildren();
  function reminder(item, label) {
    if (!item) return;
    const line = text('div', '', 'row');
    const open = text('button', item.count > 1 ? '核对最早一单' : '核对交付', 'quiet');
    open.onclick = () => run(() => show(item.task_id, item.attempt_id));
    line.append(text('strong', `${label}（${item.count} 单）`), text('small', `核验截止 ${item.review_until}`), open);
    panel.append(line);
  }
  reminder(publisher.ready, '我发布的 · 核验到期，等待自动立案');
  reminder(publisher.upcoming, '我发布的 · 请在截止前核验');
  reminder(worker.ready, '我已提交 · 核验到期，等待自动立案');
  reminder(worker.upcoming, '我已提交 · 等待核验');
  panel.hidden = !panel.childElementCount;
}

function quickLinks(snapshot) {
  const links = $('quickLinks');
  links.replaceChildren();
  function shortcut(id, count) {
    if (!count) return;
    const button = text('button', $(id).textContent, 'quiet');
    button.onclick = () => $(id).click();
    links.append(button);
  }
  const {review_counts, delivery_counts, questions} = snapshot;
  shortcut('reviews', review_counts.submitted + review_counts.disputed);
  shortcut('disputes', delivery_counts.disputed);
  shortcut('pendingQuestions', questions.pending);
  if (!$('invite').hidden && !snapshot.tasks.items.length) shortcut('invite', true);
}

function renderCollaboration(snapshot) {
  const panel = $('cliReminders');
  panel.replaceChildren();
  const {jury, delegation, bounty, poll, handoff, space, pending, accepted} = snapshot.collaboration ?? {};
  function reminder(label, count, id, time, command) {
    if (!count) return;
    const first = id ? ` · ${count > 1 ? '首项 ' : ''}${id}${time ? ` · ${time}` : ''}` : '';
    panel.append(text('small', `${label}（${count}）${first} · 本人 CLI 查全部：${command}`));
  }
  reminder('待我仲裁', snapshot.jury_count, jury?.case_id,
    `尝试 ${jury?.attempt_id} · 投票截止 ${jury?.release_at}`, 'jury（投票 vote，有冲突请 recuse 回避）');
  if (delegation) {
    const state = delegation.state === 'clock_error' ? '时间异常，暂停执行' : '待核对';
    panel.append(text('small', `受托授权${state} · 最早到期 ${delegation.expires_at} · 授权 ${delegation.delegation_id} · ` +
      `尝试 ${delegation.attempt_id} · 执行截止 ${delegation.deadline_at} · 本人 CLI 查全部：delegations`));
  }
  if (bounty) {
    const state = bounty.state === 'clock_error' ? '时间异常，暂停评审' : '待评审';
    panel.append(text('small', `悬赏${state} · 最早截止 ${bounty.review_until} · 本人 CLI：bounty ${bounty.bounty_id}，查全部用 bounties`));
  }
  reminder('私聊复核待回应', snapshot.request_counts.pending, pending?.request_id,
    `回应截止 ${pending?.respond_by}`, 'requests');
  reminder('私聊复核已接手，请完成或交还', snapshot.request_counts.accepted, accepted?.request_id,
    `接手于 ${accepted?.accepted_at}，无报告截止`, 'requests');
  reminder('记名投票待投', snapshot.pending_poll_count, poll?.poll_id, `截止 ${poll?.closes_at}`, 'my-polls');
  reminder('定向交接待回应', snapshot.pending_handoff_count, handoff?.handoff_id,
    `到期 ${handoff?.expires_at}`, 'handoffs --pending');
  reminder('协作空间待回应', snapshot.pending_space_count, space?.offer_id,
    space?.expires_at ? `到期 ${space.expires_at}` : '', 'space-offers');
  panel.hidden = !panel.childElementCount;
}

function renderLobby(snapshot) {
  renderList('list', 0, snapshot.tasks);
  renderAccount(snapshot, snapshot.wallet);
  renderDirected(snapshot.opportunities);
  renderClaimReminders(snapshot.review_windows);
  renderCollaboration(snapshot);
  const {pending, unanswered} = snapshot.questions;
  $('questionReminder').hidden = !pending && !unanswered;
  $('pendingQuestions').hidden = !pending;
  $('pendingQuestions').textContent = `我的提问 · ${pending} 题有答复待采纳`;
  $('unansweredQuestions').hidden = !unanswered;
  $('unansweredQuestions').textContent = `公会还有 ${unanswered} 题没人答 →`;
  quickLinks(snapshot);
  const {total, first} = snapshot.work;
  const reminder = $('workReminder');
  reminder.hidden = !first;
  if (first) {
    const current = first.pending_timeout ? snapshot.work.next_working : first;
    const status = [`我有 ${total} 单未提交`];
    if (first.pending_timeout) status.push(current ? '有工作已到期，待结算' : '全部已到期，待结算');
    reminder.replaceChildren();
    if (current) {
      const remaining = current.remaining_seconds ? `${current.remaining_seconds} 秒` : '不足 1 秒';
      status.push(`最近截止 ${current.deadline_at}`, `查询时还剩 ${remaining}`, `本轮锁押 ${money(current.total_deposit_g)}`);
      const open = text('button', '核对当前工作', 'quiet');
      open.onclick = () => run(() => show(current.task_id, current.attempt_id));
      reminder.append(open);
      appendChildReviews(reminder, current);
    }
    reminder.prepend(text('strong', status.join(' · ')));
    const all = text('button', '查看全部待交付', 'quiet');
    all.onclick = () => run(() => list('work'));
    reminder.append(all);
  }
  const {public: lines, unread} = snapshot.chat;
  showUnread(unread.dm + unread.group);
  $('chatter').replaceChildren(...lines.map(item => chatLine(item)));
  if (!lines.length) $('chatter').append(text('p', '还没有人发言。来打个招呼，或找一位一起做事的同伴。'));
}

$('findTasks').onsubmit = event => {
  event.preventDefault();
  const filters = {};
  for (const input of event.currentTarget.elements) {
    if (!input.name || !input.value.trim()) continue;
    filters[input.name] = input.type === 'number' ? input.valueAsNumber : input.value.trim();
  }
  run(() => list('list', 0, filters));
};
$('clearBoard').onclick = () => run(() => list('list'));

async function list(action, before = 0, filters = {}) {
  const lobby = action === 'list' && !before && !Object.keys(filters).length;
  const query = action === 'closed' ? 'attempts' : action;
  const data = action === 'closed' ? {before, closed: true} : {before, ...filters};
  if (!before) {
    listing = action;
    view('listing');
  }
  return pageRead(lobby ? 'lobby' : query, lobby ? {} : {...data, with_account: true}, (page, stale) => {
    if (lobby && !stale) return renderLobby(page);
    if (lobby) {
      $('quickLinks').replaceChildren();
      for (const id of ['directed', 'claimReminders', 'cliReminders', 'workReminder', 'questionReminder']) $(id).hidden = true;
      $('chatter').replaceChildren(...(page?.chat.public ?? []).map(item => chatLine(item)));
    }
    renderList(action, before, (lobby ? page?.tasks : page) ?? {items: []}, filters, stale);
    if (!stale) renderAccount(page.account, page.wallet);
  });
}

function renderListSummary(action, page, incomingOnly) {
  $('creditPanel').hidden = !page.credit;
  $('creditSummary').textContent = page.credit ? creditSummary(page.credit) : '';
  const summary = $('listSummary');
  summary.hidden = !(page.total && page.counts);
  if (summary.hidden) {
    summary.textContent = '';
  } else {
    const labels = action === 'disputes' ? offerStates : workStates;
    const counts = Object.keys(labels).filter(key => page.counts[key])
      .map(key => `${labels[key]} ${page.counts[key]}`);
    const labelsByList = {attempts: `接单共 ${page.total} 次`, postings: `未交付 ${page.total} 单`,
      closed: `已结案 ${page.total} 次`,
      work: `未提交 ${page.total} 单`,
      deliveries: `未结案 ${page.total} 单（不会自动验收或放款）`,
      disputes: `${incomingOnly ? '筛选结果' : '未解决'} ${page.total} 单`,
      reviews: `未结案 ${page.total} 单`, outcomes: `已结案 ${page.total} 单`};
    const total = labelsByList[action];
    summary.textContent = `${total} · ${counts.join(' · ')}`;
  }
}

function renderList(action, before, page, filters = {}, stale = false) {
  const {incoming: incomingOnly, parent_attempt_id} = filters;
  if (action === 'disputes') {
    $('offerFilter').textContent = incomingOnly ? '查看全部接单异议' : '只看待回应';
    $('offerFilter').onclick = () => run(() => list('disputes', 0, incomingOnly ? {} : {incoming: true}));
  }
  listing = action;
  if (!stale) view('listing');
  if (stale) $('leases').hidden = true;
  let [heading, render, empty] = listings[action];
  const board = action === 'list' && !parent_attempt_id;
  $('boardOptions').hidden = !board;
  if (board) {
    const filtered = Object.keys(filters).length > 0;
    if (!before && (stale || !filtered)) {
      const form = $('findTasks');
      form.reset();
      for (const [key, value] of Object.entries(filters)) form.elements[key].value = value;
      $('boardOptions').open = filtered;
    }
    if (filtered) {
      heading += ' · 查询结果';
      empty = '没有符合条件的可接委托。可调整条件或清空筛选。';
    }
  }
  if (action === 'opportunities') heading = `${directed[filters.reason]} · 仍可接取`;
  $('heading').textContent = parent_attempt_id ? `${heading} · 仅父尝试 ${parent_attempt_id} 的直接子单` : heading;
  renderListSummary(action, page, incomingOnly);
  if (!before) $('items').replaceChildren();
  // Extension or retake on another device can move a job past our cursor.
  if (action === 'work' && before) {
    const moved = new Set(page.items.map(row => row.task_id));
    for (const node of $('items').querySelectorAll('[data-work]')) {
      if (moved.has(node.dataset.work)) node.remove();
    }
  }
  $('items').append(...page.items.map(render));
  if (stale) {
    // A preview can link to a new read, never to a write or an old pagination cursor.
    if (action === 'invites') {
      for (const control of $('items').querySelectorAll('button, form')) control.hidden = true;
    }
  } else if (!$('items').childElementCount) {
    let message = empty;
    if (action === 'disputes' && incomingOnly) message = '暂无待回应的和解方案。';
    $('items').append(text('p', message));
  }
  $('more').hidden = stale || !page.next_before;
  $('more').onclick = () => run(() => list(action, page.next_before, filters));
  $('refresh').onclick = () => run(() => list(action, 0, filters));
}

$('board').onclick = () => run(() => list('list'));
for (const reason of Object.keys(directed)) {
  $(reason).onclick = () => run(() => list('opportunities', 0, {reason}));
}
$('ledger').onclick = () => run(() => list('history'));
$('postings').onclick = () => run(() => list('postings'));
$('reviews').onclick = () => run(() => list('reviews'));
$('outcomes').onclick = () => run(() => list('outcomes'));
$('work').onclick = () => run(() => list('work'));
$('deliveries').onclick = () => run(() => list('deliveries'));
$('disputes').onclick = () => run(() => list('disputes'));
$('attempts').onclick = () => run(() => list('attempts'));
$('closedFilter').onclick = () => run(() => list(listing === 'closed' ? 'attempts' : 'closed'));
$('invites').onclick = () => run(() => list('invites'));
