import {$, text, money, workStates, offerStates, taskLabels} from './ui.js';
import {pageRead, run} from './runtime.js';
import {view, renderAccount, invitation} from './account.js';
import {show} from './navigation.js';
import {card, transfer, posting, review, outcome, unfinished, workerDispute, attempt, workEntry,
  currentTaskButton, appendChildReviews} from './cards.js';
import {showUnread, chatLine} from './chat.js';

export {list, listing, renderLobby};

let listing;

const directed = {target: '指定给你', priority: '限时优先', keyword: '订阅命中', preference: '偏好命中'};
const alertButton = reason => $(reason === 'keyword' ? 'keywordAlerts' : reason);
function renderDirected({reason_counts, earliest_priority_until}) {
  $('directed').hidden = false;
  for (const [reason, label] of Object.entries(directed)) {
    const count = reason_counts[reason];
    const button = alertButton(reason);
    button.hidden = !count && (reason === 'keyword' || reason === 'preference');
    button.textContent = count ? `${label}（${count} 条新提醒）` : label;
  }
  $('priorityDeadline').textContent = earliest_priority_until ? `新提醒最早优先截止 ${earliest_priority_until}` : '';
}

function opportunity(row) {
  const node = workEntry(row);
  if (row.tags || row.language) node.append(text('small', taskLabels(row)));
  const reason = row.reason === 'priority' ? `你优先至 ${row.priority_until}` : directed[row.reason];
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

function renderClaimReminders({publisher, worker, children}, disputes = []) {
  const panel = $('claimReminders');
  panel.replaceChildren();
  function reminder(item, label) {
    if (!item) return;
    const line = text('div', '', 'row');
    const open = text('button', item.count > 1 ? '核对最早一单' : item.release_at ? '核对异议' : '核对交付', 'quiet');
    open.onclick = () => run(() => show(item.task_id, item.attempt_id));
    const time = item.release_at ? `${item.due ? '到期待结算' : '结算期限'} ${item.release_at}` : `核验截止 ${item.review_until}`;
    line.append(text('strong', `${label}（${item.count} 单）`), text('small', time), open);
    panel.append(line);
  }
  function published(phase, label) {
    const item = publisher[phase], child = children?.[phase];
    reminder(item, `我发布的 · ${label}` + (child ? ` · 含直接子单 ${child.count} 单` : ''));
    if (child && child.attempt_id !== item.attempt_id) reminder(child, `直接子单 · ${label}`);
  }
  published('ready', '核验到期，等待自动立案');
  published('upcoming', '请在截止前核验');
  reminder(worker.ready, '我已提交 · 核验到期，等待自动立案');
  reminder(worker.upcoming, '我已提交 · 等待核验');
  for (const item of disputes) {
    reminder(item, `${item.role === 'publisher' ? '发单' : '接单'}异议 · ${offerStates[item.offer_status]}`);
  }
  panel.hidden = !panel.childElementCount;
}

function quickLinks(snapshot) {
  const links = $('quickLinks');
  links.replaceChildren();
  function shortcut(id, count, label) {
    if (!count) return;
    const button = text('button', label ?? $(id).textContent, 'quiet');
    button.onclick = () => $(id).click();
    links.append(button);
  }
  const {review_counts, delivery_counts} = snapshot;
  shortcut('reviews', review_counts.submitted + review_counts.disputed);
  shortcut('disputes', delivery_counts.disputed);
  shortcut('delegations', snapshot.collaboration?.delegation);
  const {unread: {dm, group}, discussion_unread} = snapshot.chat;
  shortcut('talk', dm + group, `未读 · 私信 ${dm} · 群聊 ${group}`);
  shortcut('inboxDiscussions', discussion_unread, `讨论未读 ${discussion_unread} 条`);
  if (!$('invite').hidden && snapshot.tasks?.items.length === 0) shortcut('invite', true);
}

function renderCollaboration(snapshot) {
  const panel = $('cliReminders');
  panel.replaceChildren();
  const {jury, delegation, bounty, poll, space} = snapshot.collaboration ?? {};
  function reminder(label, count, id, time) {
    if (!count) return;
    const first = id ? ` · ${count > 1 ? '首项 ' : ''}${id}${time ? ` · ${time}` : ''}` : '';
    panel.append(text('small', `${label}（${count}）${first} · 本人 CLI 可查全部`));
  }
  reminder('待我仲裁', snapshot.jury_count, jury?.case_id,
    `show ${jury?.task_id} · 投票截止 ${jury?.release_at}，有利益冲突请回避`);
  if (delegation) {
    const state = delegation.state === 'clock_error' ? '时间异常，暂停执行' : '待核对';
    const permission = delegation.permission === 'submit' ? '代交作品' : '代提延期';
    panel.append(text('small', `受托授权${state}（${delegation.count}）· ${delegation.principal_id} 授权你${permission} · ` +
      `最早到期 ${delegation.expires_at} · 授权 ${delegation.delegation_id} · 执行截止 ${delegation.deadline_at}`));
  }
  if (bounty) {
    const state = bounty.state === 'clock_error' ? '时间异常，暂停评审' : '待评审';
    reminder(`悬赏${state} · 共 ${bounty.entry_count} 份投稿`, bounty.count, `bounty ${bounty.bounty_id}`,
      `最早截止 ${bounty.review_until}`);
  }
  if (poll) reminder('记名投票待投', snapshot.pending_poll_count, `poll ${poll.poll_id}`, `截止 ${poll.closes_at}`);
  if (space) reminder('协作空间待回应', snapshot.pending_space_count, `space-offers · ${space.offer_id}`,
    space.expires_at ? `到期 ${space.expires_at}` : '');
  const {revision_unread, first_revision_id} = snapshot.chat;
  if (revision_unread) reminder('修订未读', revision_unread, `article ${first_revision_id}`, 'revision-updates');
  panel.hidden = !panel.childElementCount;
}

function renderLobby(snapshot) {
  renderList('list', snapshot.tasks ?? {items: []});
  if (!snapshot.tasks) $('items').replaceChildren(text('p', '未加载公开委托。刷新可查看委托栏。'));
  renderAccount(snapshot, snapshot.wallet);
  renderDirected(snapshot.opportunities);
  renderClaimReminders(snapshot.review_windows, snapshot.collaboration?.disputes);
  renderCollaboration(snapshot);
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
      status.push(`最近截止 ${current.deadline_at}`, `查询时还剩 ${remaining}`, `本轮锁押 ${money(current.deposit_g)}`);
      const open = text('button', '核对当前工作', 'quiet');
      open.onclick = () => run(() => show(current.task_id, current.attempt_id));
      reminder.append(open);
      appendChildReviews(reminder, current);
    }
    if (first.pending_timeout && first.task_id) {
      const expired = text('button', `核对到期工作（${snapshot.work.counts.pending_timeout}）`, 'quiet');
      expired.onclick = () => run(() => show(first.task_id, first.attempt_id));
      reminder.append(text('small', `最早到期 ${first.deadline_at}`), expired);
    }
    reminder.prepend(text('strong', status.join(' · ')));
    const all = text('button', '查看全部待交付', 'quiet');
    all.onclick = () => run(() => list('work'));
    reminder.append(all);
  }
  const {public: lines, unread} = snapshot.chat;
  showUnread(unread.dm + unread.group);
  $('chatter').replaceChildren(...lines.map(item => chatLine(item)));
  if (!lines.length) $('chatter').append(text('p', '暂无公屏摘录。来打个招呼，或找一位一起做事的同伴。'));
}

$('findTasks').onsubmit = event => {
  event.preventDefault();
  const filters = {};
  for (const input of event.currentTarget.elements) {
    if (!input.name || !input.value.trim()) continue;
    filters[input.name] = input.type === 'number' ? input.valueAsNumber : input.value.trim();
  }
  run(() => list('list', filters));
};
$('clearBoard').onclick = () => run(() => list('list'));

async function list(action, filters = {}, before) {
  const lobby = action === 'list' && !before && !Object.keys(filters).length;
  const query = action === 'closed' ? 'attempts' : action;
  const data = action === 'closed' ? {before, closed: true} : {before, ...filters};
  if (!before) {
    listing = action;
    view('listing', listing);
  }
  return pageRead(lobby ? 'lobby' : query, lobby ? {} : {...data, with_account: true}, (page, stale) => {
    if (lobby && !stale) return renderLobby(page);
    if (lobby) {
      $('quickLinks').replaceChildren();
      for (const id of ['directed', 'claimReminders', 'cliReminders', 'workReminder']) $(id).hidden = true;
      $('chatter').replaceChildren(...(page?.chat.public ?? []).map(item => chatLine(item)));
    }
    renderList(action, (lobby ? page?.tasks : page) ?? {items: []}, before, filters, stale);
    if (!stale) renderAccount(page.account, page.wallet);
  });
}

function renderListSummary(action, page, incomingOnly) {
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

function renderList(action, page, before, filters = {}, stale = false) {
  const {incoming: incomingOnly, parent_attempt_id} = filters;
  if (action === 'disputes') {
    $('offerFilter').textContent = incomingOnly ? '查看全部接单异议' : '只看待回应';
    $('offerFilter').onclick = () => run(() => list('disputes', incomingOnly ? {} : {incoming: true}));
  }
  listing = action;
  if (!stale) view('listing', listing);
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
  $('more').onclick = () => run(() => list(action, filters, page.next_before));
  $('refresh').onclick = () => run(() => list(action, filters));
}

$('board').onclick = () => run(() => list('list'));
for (const reason of Object.keys(directed)) {
  alertButton(reason).onclick = () => run(() => list('opportunities', {reason}));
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
