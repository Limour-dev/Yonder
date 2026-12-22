import {$, text, money, change, states, workStates, offerStates, accessLabel, taskLabels} from './ui.js';
import {api, member, run} from './runtime.js';
import {show, childJobs} from './tasks.js';
import {list} from './listings.js';

export {card, transfer, posting, review, outcome, unfinished, workerDispute, attempt, workEntry,
  renderClosing, appendChildReviews, currentTaskButton, attemptCard, reviewTime};

function card(item) {
  const node = document.createElement('button');
  node.className = 'panel card';
  const title = text('strong', item.title);
  title.dir = 'auto';
  const label = accessLabel(item.eligible, item.priority_declined_at);
  node.append(text('span', (item.official ? '官方 · ' : '') + states[item.state], 'badge'), title,
    text('small', `限时 ${item.duration_seconds} 秒 · 押 ${money(item.deposit_g)}` +
      (label ? ` · ${label}` : '')),
    text('b', money(item.reward_g)));
  node.onclick = () => run(() => show(item.task_id));
  if (item.tags || item.language) node.append(text('small', taskLabels(item)));
  if (item.keyword_match?.excerpt) node.append(text('small', `验收条件节选：${item.keyword_match.excerpt}`));
  return node;
}

function workEntry(row) {
  const node = text('article', '', 'panel entry');
  const title = text('strong', row.title);
  title.dir = 'auto';
  if (row.official || row.budget_id) node.append(text('span', '官方委托', 'badge'));
  node.append(title);
  return node;
}

function currentTaskButton(row) {
  const open = text('button', '查看当前委托', 'quiet');
  open.onclick = () => run(() => show(row.task_id));
  return open;
}

function extensionNotice(node, row) {
  if (row.incoming_extension_seconds) node.append(text('strong', `对方提议延期 ${row.incoming_extension_seconds} 秒，尚未生效`));
}

function posting(row) {
  const node = workEntry(row);
  const limit = `限时 ${row.duration_seconds} 秒`;
  node.append(text('span', `${workStates[row.state]} · v${row.version} · 赏金 ${money(row.reward_g)}`),
    text('small', `委托 ${row.task_id} · ${new Date(row.created_at).toLocaleString()} 发布`));
  if (row.worker) {
    node.append(text('small', `接单者 ${row.worker} · 尝试 ${row.attempt_id}`),
      text('small', row.deadline_at ? `执行截止 ${row.deadline_at}` : limit));
  } else {
    const cancel = row.can_cancel ? '可在详情撤单' : '当前不可撤单';
    node.append(text('small', `${limit} · ${cancel}`));
  }
  extensionNotice(node, row);
  node.append(currentTaskButton(row));
  return node;
}

function reviewTime(row) {
  const start = `核验截止 ${row.review_until} · 查询时`;
  if (row.review_expired) return start + '已到期，等待自动立案，不自动付款。';
  const seconds = row.review_seconds_left;
  const hours = Math.floor(seconds / 3600), minutes = Math.floor(seconds / 60) % 60;
  const left = [hours && `${hours} 小时`, minutes && `${minutes} 分`, seconds % 60 && `${seconds % 60} 秒`]
    .filter(Boolean).join(' ') || '不足 1 秒';
  return start + `还剩 ${left}。有异议请在截止前提出；未验收到期自动立案，不自动付款。`;
}

function review(row) {
  const node = workEntry(row);
  let status = states[row.state];
  if (row.state === 'disputed' && row.submitted_at) {
    status += !row.latest_offer_actor ? ' · 暂无和解方案' :
      row.latest_offer_actor === member ? ' · 已提案，等待对方确认' : ' · 对方已提案，请核对';
  }
  const mine = row.worker === member;
  const party = mine ? `发布者 ${row.publisher}` : `接单者 ${row.worker}`;
  const deposit = mine ? '仍锁定押金' : '累计押金';
  const stage = `${new Date(row.submitted_at).toLocaleString()} 提交`;
  node.append(text('span', `${status} · ${stage}`),
    text('small', `约定赏金 ${money(row.reward_g)} · ${deposit} ${money(row.total_deposit_g)}`),
    text('small', `${party} · v${row.version} · 尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) node.append(text('small', `子单 · 父尝试 ${row.parent_attempt_id}（独立结算）`));
  node.append(text('small', '限时委托，执行已停表。请在详情核对条款和交付。'));
  if (row.review_until) node.append(text('small', reviewTime(row)));
  if (mine && row.state === 'submitted') {
    node.append(text('small', '结算前可在详情提出异议。'));
  }
  const open = text('button', mine && row.state === 'disputed' ? '核对交付与异议' : '核对委托与交付', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(open);
  return node;
}

function unfinished(row) {
  const node = workEntry(row);
  node.dataset.work = row.task_id;
  const limit = `执行截止 ${row.deadline_at}`;
  const open = text('button', '核对当前工作', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(text('span', `${workStates[row.state]} · ${limit}`),
    text('small', `赏金 ${money(row.reward_g)} · 累计押金 ${money(row.total_deposit_g)} · 发布者 ${row.publisher}`),
    text('small', `委托 ${row.task_id} · v${row.version} · 尝试 ${row.attempt_id}`));
  extensionNotice(node, row);
  if (row.parent_attempt_id) node.append(text('small', `子单 · 父尝试 ${row.parent_attempt_id}（独立结算）`));
  const actions = text('div', '', 'row');
  actions.append(open);
  appendChildReviews(actions, row);
  node.append(actions);
  return node;
}

function appendChildReviews(actions, row) {
  if (!row.child_reviews) return;
  const children = text('button', `查看子单 · 待验收与异议 ${row.child_reviews}`, 'quiet');
  children.onclick = () => run(async () => {
    await show(row.task_id, row.attempt_id);
    await childJobs(row.attempt_id, 'reviews');
  });
  actions.append(children);
}

function workerDispute(row) {
  const node = workEntry(row);
  const open = text('button', '核对交付与异议', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(text('span', offerStates[row.offer_status]),
    text('small', `${new Date(row.disputed_at).toLocaleString()} 提出异议 · 发布者 ${row.publisher}`),
    text('small', `委托 ${row.task_id} · v${row.version} · 尝试 ${row.attempt_id}`), open);
  return node;
}

function outcome(row) {
  const node = workEntry(row);
  node.append(text('span', `${workStates[row.state]} · v${row.version} · ${new Date(row.closed_at).toLocaleString()} 结案`));
  publisherAmounts(node, row);
  const details = document.createElement('details');
  details.append(text('summary', '核对编号与流水'), text('div', `委托 ${row.task_id}`));
  if (row.parent_attempt_id) details.append(text('div', `父尝试 ${row.parent_attempt_id}（独立结算）`));
  if (row.worker) details.append(text('div', `接单者 ${row.worker} · 尝试 ${row.attempt_id}`));
  details.append(text('div', `出资事件 ${row.funding_event_id}`), text('div', `结案事件 ${row.closing_event_id}`));
  node.append(details, currentTaskButton(row));
  if (!row.budget_id) closingTransfers(node, row.closing_event_id);
  return node;
}

function publisherAmounts(node, row) {
  node.append(text('strong', `${row.budget_id ? '预算' : '本人'}实付 ${money(row.publisher_spent_g)} · 出资 ${money(row.publisher_funding_g)} · 退款 ${money(row.publisher_refund_g)}`));
  const extra = row.sponsored_g || 0;
  if (extra) {
    const paid = row.worker_reward_g - row.publisher_spent_g;
    const disposition = paid === extra ? '已计入实收' : paid ? `计入实收 ${money(paid)}，其余退回原主` : '已退回原主';
    node.append(text('span', `公众追加 ${money(row.sponsored_g || 0)} · ${disposition}`));
  }
  if (row.state !== 'cancelled') {
    node.append(text('small', `接单者实收赏金 ${money(row.worker_reward_g)}`));
  }
}

function renderClosing({closing, publisher, license}) {
  const panel = $('closing');
  panel.replaceChildren();
  panel.hidden = !closing;
  if (!closing) return;
  panel.append(text('h3', `${workStates[closing.state]} · ${new Date(closing.closed_at).toLocaleString()}`));
  if (publisher === member) publisherAmounts(panel, closing);
  else panel.append(text('strong', `实收赏金 ${money(closing.worker_reward_g)} · 退押 ${money(closing.deposit_returned_g)}`));
  if (closing.initial_refund_g) {
    const target = {publisher: '发布者钱包', budget: '原预算', fund: '公共建设基金'}[closing.initial_refund_to];
    panel.append(text('small', `初赏 ${money(closing.initial_refund_g)} 已退回${target}`));
  }
  panel.append(text('small', `结案事件 ${closing.closing_event_id}`));
  if (license) {
    const scope = license.scope === 'whole_delivery' ? '整份交付' : `仅限 ${JSON.stringify(license.license_items)}`;
    panel.append(text('p', `非独占使用权 · ${license.beneficiary_kind === 'guild' ? '公会' : '成员'} ${license.beneficiary_id} · 生效 ${license.effective_at}`), text('pre', scope));
  } else panel.append(text('small', '未授予成果使用权。'));
  if (closing.budget_id) return;
  closingTransfers(panel, closing.closing_event_id);
}

function attempt(row) {
  return attemptCard(row, currentTaskButton(row));
}

function attemptCard(row, currentLink) {
  const node = workEntry(row);
  const when = time => new Date(time).toLocaleString();
  node.append(text('span', `${workStates[row.state]} · v${row.version} · 接单 ${when(row.taken_at)}`),
    text('small', `约定赏金 ${money(row.reward_g)} · 累计押金 ${money(row.total_deposit_g)}`));
  if (row.closed_at) {
    node.append(text('span', `结案 ${when(row.closed_at)}`));
    node.append(text('strong', `实收赏金 ${money(row.worker_reward_g)} · 退押 ${money(row.deposit_returned_g)}`));
  } else if (row.deadline_at && !row.submitted_at) {
    node.append(text('small', `执行截止 ${row.deadline_at}`));
  }
  const details = document.createElement('details');
  details.append(text('summary', '核对时间与编号'), text('div', `委托 ${row.task_id} · 尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) details.append(text('div', `父尝试 ${row.parent_attempt_id}（独立结算）`));
  if (row.submitted_at) details.append(text('div', `提交 ${when(row.submitted_at)}`));
  if (row.closed_at) details.append(text('div', `结案事件 ${row.closing_event_id}`));
  node.append(details);
  if (currentLink) node.append(currentLink);
  if (row.closed_at) closingTransfers(node, row.closing_event_id);
  if (row.state === 'abandoned') node.append(text('small', `本人 CLI 查失败经验：failures ${row.task_id}`));
  if (row.has_children) {
    const parent_attempt_id = row.attempt_id;
    const links = text('div', '', 'row');
    for (const [action, label] of [['postings', '未交付'], ['reviews', '待验收与异议'], ['outcomes', '结案']]) {
      const button = text('button', `本轮子单 · ${label}`, 'quiet');
      button.dataset.children = action;
      button.onclick = () => run(() => list(action, 0, {parent_attempt_id}));
      links.append(button);
    }
    node.append(links, text('small', `本人 CLI 查分包总支出：outcomes --parent-attempt-id ${parent_attempt_id}`));
  }
  return node;
}

function balanceSummary(totals) {
  return `我的账户变动：可用 ${change(totals.available_delta_g)} · 托管 ${change(totals.escrow_delta_g)} · 合计 ${change(totals.net_delta_g)}`;
}

function closingTransfers(node, event_id) {
  const toggle = text('button', '核对本次结案流水', 'quiet');
  const rows = text('div', '', 'stack');
  rows.hidden = true;
  toggle.onclick = () => run(async () => {
    if (rows.hidden) {
      // A single closing event has at most one page of transfers; history filters by account owner.
      const {items, event_totals} = await api('history', {event_id, before: 0});
      rows.replaceChildren(...items.map(transfer));
      if (event_totals) rows.prepend(text('p', balanceSummary(event_totals)));
      if (!items.length) rows.append(text('p', '未查到本人流水，请核对结案事件。'));
    }
    rows.hidden = !rows.hidden;
    toggle.textContent = rows.hidden ? '核对本次结案流水' : '收起结案流水';
  });
  node.append(toggle, rows);
}

function transfer(row) {
  const node = text('div', '', 'panel entry');
  let label = kinds[row.kind];
  if (row.kind === 'gift') label = row.available_delta_g > 0 ? '收到赠予' : '赠予成员';
  if (row.kind === 'pay') label = row.available_delta_g > 0 ? '收到赏金' : '支付赏金';
  if (row.kind === 'return') label = row.source_kind === 'deposit' ? '退还押金' : '退回出资';
  node.append(text('strong', `${label || row.kind} · ${money(row.amount_g)}`),
    text('span', `可用变动 ${change(row.available_delta_g)} · 托管变动 ${change(row.escrow_delta_g)}`),
    text('small', new Date(row.created_at).toLocaleString()),
    text('small', `${row.source_kind} ${row.source} → ${row.destination_kind} ${row.destination}`), text('small', `事件 ${row.event_id}`));
  return node;
}

const kinds = {grant: '初始金', fund: '托管赏金', lock: '锁定押金',
  ubi: '领取基本保障', sponsor: '追加赏金', sponsor_refund: '退回追加赏金',
  bounty_fund: '托管开放悬赏', bounty_pay: '开放悬赏付款', bounty_refund: '开放悬赏退款'};
