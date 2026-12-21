import {$, text, money, workStates, offerStates, taskLabels, parseLabels, fillFilters} from './ui.js';
import {notice, pageRead, run, write} from './runtime.js';
import {view, renderAccount, invitation} from './account.js';
import {show} from './tasks.js';
import {card, transfer, posting, review, outcome, unfinished, workerDispute, juryCase, attempt, workEntry,
  currentTaskButton, appendChildReviews, balanceSummary, renderEventTask, paymentTransfer, ledgerTransfer} from './cards.js';
import {showUnread, chatLine, creditSummary} from './chat.js';

export {list, listing, renderLobby};

let listing;

function showAlertCount({total}) {
  $('opportunities').textContent = total ? `委托提醒（${total}）` : '委托提醒';
}

function opportunity(row, filters) {
  const node = workEntry(row);
  if (row.tags || row.language) node.append(text('small', taskLabels(row)));
  const reason = {target: '指定给你', priority: `你优先至 ${row.priority_until}`,
    preference: '偏好匹配', keyword: '订阅匹配'}[row.reason];
  if (row.keyword_match) {
    const {keyword, field, excerpt} = row.keyword_match;
    const source = field === 'title' ? '标题' : `验收条件节选：${excerpt}`;
    node.append(text('small', `「${keyword}」匹配${source}`));
  }
  const ref = {task_id: row.task_id, version: row.version};
  const actions = text('div', '', 'row');
  actions.append(currentTaskButton(row));
  function mark(label, action, data = ref) {
    const button = text('button', label, 'quiet');
    button.value = action;
    button.onclick = () => run(() => write(action, data, () => list('opportunities', 0, filters)));
    actions.append(button);
  }
  const live = reason && !row.dismissed;
  if (live && !row.seen) mark('确认看过', 'mark-seen');
  if (row.bookmark_id) mark('取消收藏', 'unbookmark', {bookmark_id: row.bookmark_id});
  else mark('收藏本版', 'bookmark');
  if (live) mark('忽略本版', 'dismiss');
  const status = [reason, row.seen ? '已看过' : live && '新提醒', row.dismissed && '已忽略',
    row.bookmark_id && '已收藏', `v${row.version}`, `限时 ${row.duration_seconds} 秒`];
  node.append(text('span', status.filter(Boolean).join(' · ')),
    text('small', `赏金 ${money(row.reward_g)} · 押金 ${money(row.deposit_g)} · 发布者 ${row.publisher}`), actions);
  return node;
}

function renderSubscriptions(page, selected = '') {
  const {target, priority, preference, keyword} = page.reason_counts;
  const total = target + priority + preference + keyword;
  fillFilters($('preferences'), page.preferences);
  $('preferenceOptions').hidden = false;
  showAlertCount({total: page.new_total});
  const filters = [['', '全部', total], ['new', '新提醒', page.new_total], ['saved', '收藏', page.saved_total],
    ['priority', '限时优先', priority], ['target', '指定给你', target], ['preference', '偏好匹配', preference], ['keyword', '订阅匹配', keyword]];
  $('alertFilters').replaceChildren(...filters.map(([reason, label, count]) => {
    const button = text('button', `${label}（${count}）`, selected === reason ? '' : 'quiet');
    button.value = reason;
    button.setAttribute('aria-pressed', String(selected === reason));
    const query = reason === 'new' || reason === 'saved' ? {[reason]: true} : reason ? {reason} : {};
    button.onclick = () => run(() => list('opportunities', 0, query));
    return button;
  }));
  $('keywords').replaceChildren(...page.subscriptions.map(({keyword, subscription_id}) => {
    const remove = text('button', `退订「\u2068${keyword}\u2069」`, 'quiet');
    remove.onclick = () => run(() => write('unsubscribe', {subscription_id}, () => list('opportunities')));
    return remove;
  }));
}
function savePreferences(data) {
  const action = data.clear ? '清除' : '整组替换';
  if (!confirm(`确认${action}委托偏好？节点与备份可读偏好；收据保留请求摘要和设置或清除状态。`)) return;
  run(() => write('set-preferences', {...data, ack_storage: true}, () => list('opportunities')));
}
$('preferences').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  parseLabels(data);
  if (!Object.keys(data).length) return notice('请填写偏好，或选择「清除偏好」。');
  savePreferences(data);
};
$('clearPreferences').onclick = () => savePreferences({clear: true});
$('subscribe').onsubmit = event => {
  event.preventDefault();
  run(() => write('subscribe', {keyword: $('watchWord').value.trim()}, async () => {
    $('subscribe').reset();
    await list('opportunities');
  }));
};

const listings = {
  list: ['委托栏 · 我可接取的委托', card, '暂无可接取的委托。自己的发单和接单请到「我的委托」查看。'],
  archive: ['档案馆 · 已结算的委托', card, '暂无已结算的委托。'],
  court: ['法庭 · 争议中的委托', card, '暂无争议中的委托。'],
  opportunities: ['等你查看的委托', opportunity, '暂时没有匹配的待接单。可回大厅查看可接取的委托。'],
  history: ['我的流水', transfer, '暂无流水。'],
  postings: ['我发布的委托 · 待接与执行中', posting, '暂无待接或执行中的委托。已提交的委托请看「待验收与异议」。'],
  reviews: ['我发布的委托 · 待验收与异议', review, '暂无待验收或有异议的交付。'],
  outcomes: ['我发布的委托 · 结案记录', outcome, '暂无已验收、和解或撤单的委托。'],
  work: ['我的待交付 · 按截止时间排列', unfinished, '没有待交付的委托。提交后可在「我已提交」跟进验收。'],
  situation: ['接续最近截止的一单 · 仅本轮直接子单', review, '没有仍可交付的委托。其他待处理交付请查「待验收与异议」。'],
  deliveries: ['我已提交 · 尚未结案', review, '没有尚未结案的交付。可在「履约记录 → 只看结案」核对实收与退押。'],
  disputes: ['我接的委托 · 未解决的异议', workerDispute, '暂无未解决的接单异议。'],
  jury: ['待我仲裁 · 有利益冲突请回避', juryCase, '暂无需要你投票的案件。'],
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
  const {review_counts, delivery_counts, opportunities, questions} = snapshot;
  shortcut('reviews', review_counts.submitted + review_counts.disputed);
  shortcut('disputes', delivery_counts.disputed);
  shortcut('jury', snapshot.jury_count);
  shortcut('opportunities', opportunities.total);
  shortcut('pendingQuestions', questions.pending);
  if (!$('invite').hidden && !snapshot.tasks.items.length) shortcut('invite', true);
}

function renderCollaboration(snapshot) {
  const panel = $('cliReminders');
  panel.replaceChildren();
  const {poll, handoff, space, pending, accepted} = snapshot.collaboration ?? {};
  function reminder(label, count, id, time, command) {
    if (!count) return;
    const first = id ? ` · ${count > 1 ? '首项 ' : ''}${id}${time ? ` · ${time}` : ''}` : '';
    panel.append(text('small', `${label}（${count}）${first} · 本人 CLI 查全部：${command}`));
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
  showAlertCount(snapshot.opportunities);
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
    if (input.type === 'checkbox') {
      if (input.checked) filters[input.name] = true;
    } else filters[input.name] = input.type === 'number' ? input.valueAsNumber : input.value;
  }
  parseLabels(filters);
  if (filters.min_duration_seconds > filters.max_duration_seconds) return notice('最短工期不能超过最长工期。');
  run(() => list('list', 0, filters));
};
$('clearBoard').onclick = () => run(() => list('list'));

async function list(action, before = 0, filters = {}) {
  const lobby = action === 'list' && !before && !Object.keys(filters).length;
  const query = action === 'closed' ? 'attempts' : action;
  const data = action === 'closed' ? {before, closed: true} : {before, ...filters};
  if (action === 'situation') delete data.before;
  if (!before) {
    listing = action;
    view('listing');
  }
  return pageRead(lobby ? 'lobby' : query, lobby ? {} : {...data, with_account: true}, (page, stale) => {
    if (lobby && !stale) return renderLobby(page);
    if (lobby) {
      $('quickLinks').replaceChildren();
      for (const id of ['claimReminders', 'cliReminders', 'workReminder', 'questionReminder']) $(id).hidden = true;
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
  const totals = page.task_totals ?? page.event_totals;
  summary.hidden = !totals && !(page.total && page.counts);
  if (summary.hidden) {
    summary.textContent = '';
  } else if (totals) {
    const scope = page.task_totals ? `各版共 ${totals.transfer_count} 笔 · ` : '';
    summary.textContent = scope + balanceSummary(totals);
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
  if (action === 'opportunities') {
    if (stale) {
      $('preferenceOptions').hidden = true;
      $('keywords').replaceChildren();
      $('alertFilters').replaceChildren();
    } else renderSubscriptions(page, filters.new ? 'new' : filters.saved ? 'saved' : filters.reason);
  }
  if (stale) $('leases').hidden = true;
  const choice = $('juryChoice');
  choice.hidden = action !== 'jury' || stale;
  if (!choice.hidden) {
    choice.textContent = page.volunteering ? '已报名仲裁 · 退出报名' : '自愿报名仲裁';
    choice.onclick = () => {
      if (!confirm(page.volunteering ? '退出后不参与新抽席。已经入席的案件请另行回避。' :
        '参加独占委托的随机抽席？遇到利益冲突请回避。')) return;
      run(() => write(page.volunteering ? 'withdraw-jury' : 'volunteer-jury', {}, () => list('jury')));
    };
  }
  let [heading, render, empty] = listings[action];
  const board = action === 'list' && !parent_attempt_id;
  $('boardOptions').hidden = !board;
  if (board) {
    const filtered = Object.keys(filters).length > 0;
    if (!before && (stale || !filtered)) {
      fillFilters($('findTasks'), filters);
      $('boardOptions').open = filtered;
    }
    if (filtered) {
      heading += filters.outside_tags ? ' · 偏好标签之外' : ' · 查询结果';
      if (page.sample_pool !== undefined) heading += ` · 符合条件 ${page.sample_pool} 份，随机抽取 ${page.items.length} 份`;
      empty = page.tag_scope === 'no_preferred_tags'
        ? '尚未设置偏好标签，无法比较。可在「委托提醒」设置，或清空筛选查看全部可接委托。'
        : '没有符合条件的可接委托。可调整条件或清空筛选。';
    }
  }
  if (action === 'opportunities') render = row => opportunity(row, filters);
  $('heading').textContent = parent_attempt_id ? `${heading} · 仅父尝试 ${parent_attempt_id} 的直接子单` : heading;
  $('findTransfers').hidden = action !== 'history';
  renderEventTask(page.event_task);
  if (action === 'history') {
    const {counterparty_id, payments, task_id, event_id} = filters;
    if (!event_id) render = payments || counterparty_id ? paymentTransfer : ledgerTransfer;
    if (stale) {
      $('historyScope').value = counterparty_id ? 'counterparty_id' : task_id ? 'task_id' : 'event_id';
      $('transferId').value = counterparty_id ?? task_id ?? event_id ?? '';
    }
    $('payments').hidden = !!payments;
    $('allTransfers').hidden = !event_id && !task_id && !payments && !counterparty_id;
    if (payments || counterparty_id) {
      const peer = counterparty_id ? `与成员 ${counterparty_id} 的` : '';
      $('heading').textContent = `${heading} · ${peer}赏金收付（退押与退款另列）`;
    }
    if (event_id) $('heading').textContent = `${heading} · 事件 ${event_id}`;
    if (task_id) $('heading').textContent = `${heading} · 委托 ${task_id}（所有版本，不含子单）`;
  }
  // The task total covers all pages as of the first read. Appending older
  // transfers must not replace it with a subtotal or a newer snapshot.
  if (!before || !filters.task_id) renderListSummary(action, page, incomingOnly);
  if (!before) $('items').replaceChildren();
  if (action === 'situation' && page.work_counts) {
    const {current, reviews, work_counts: counts} = page;
    $('listSummary').hidden = false;
    $('listSummary').textContent = `可交付 ${counts.working} · 已到期待结算 ${counts.pending_timeout} · 查询于 ${page.as_of}`;
    if (current) {
      $('items').append(unfinished(current), text('strong',
        `本轮子单 · 待验收与异议 ${reviews.total} 份，按提交时间显示最近 ${reviews.items.length} 份`));
    }
  }
  // Extension or retake on another device can move a job past our cursor.
  if (action === 'work' && before) {
    const moved = new Set(page.items.map(row => row.task_id));
    for (const node of $('items').querySelectorAll('[data-work]')) {
      if (moved.has(node.dataset.work)) node.remove();
    }
  }
  const rows = action === 'situation' ? page.reviews?.items ?? [] : page.items;
  $('items').append(...rows.map(render));
  if (stale) {
    // A preview can link to a new read, never to a write or an old pagination cursor.
    if (['invites', 'opportunities'].includes(action)) {
      for (const control of $('items').querySelectorAll('button, form')) control.hidden = true;
    }
  } else if (!$('items').childElementCount) {
    let message = empty;
    if (action === 'opportunities' && filters.reason) message = '此类暂无提醒。可切换到「全部」查看其他机会。';
    if (action === 'opportunities' && filters.new) message = '暂无新提醒。可切换到「全部」查看已看过的机会。';
    if (action === 'opportunities' && filters.saved) message = '暂无仍可接取的本版收藏。';
    if (action === 'disputes' && incomingOnly) message = '暂无待回应的和解方案。';
    if (filters.event_id) message = '未查到本人流水。请核对事件 ID；此结果不能证明事件不存在。';
    if (filters.task_id) message = '未查到本人流水。请核对委托 ID；此结果不能证明委托不存在。';
    if (filters.payments) message = '暂无赏金收付。零赏金和解请查发单结案记录或履约记录。';
    if (filters.counterparty_id) message = '未查到双方赏金收付。请核对成员 ID；没有赏金转账不代表尚未结案。';
    $('items').append(text('p', message));
  }
  $('more').hidden = stale || !page.next_before;
  $('more').onclick = () => run(() => list(action, page.next_before, filters));
  $('refresh').onclick = () => run(() => list(action, 0, filters));
}

$('board').onclick = () => run(() => list('list'));
$('archive').onclick = () => run(() => list('archive'));
$('court').onclick = () => run(() => list('court'));
$('opportunities').onclick = () => run(() => list('opportunities'));
$('ledger').onclick = $('allTransfers').onclick = () => run(() => list('history'));
$('payments').onclick = () => run(() => list('history', 0, {payments: true}));
$('findTransfers').onsubmit = event => {
  event.preventDefault();
  run(() => list('history', 0, {[$('historyScope').value]: $('transferId').value}));
};
$('postings').onclick = () => run(() => list('postings'));
$('reviews').onclick = () => run(() => list('reviews'));
$('outcomes').onclick = () => run(() => list('outcomes'));
$('work').onclick = () => run(() => list('work'));
$('situation').onclick = () => run(() => list('situation'));
$('deliveries').onclick = () => run(() => list('deliveries'));
$('jury').onclick = () => run(() => list('jury'));
$('disputes').onclick = () => run(() => list('disputes'));
$('attempts').onclick = () => run(() => list('attempts'));
$('closedFilter').onclick = () => run(() => list(listing === 'closed' ? 'attempts' : 'closed'));
$('invites').onclick = () => run(() => list('invites'));
