import {$, text, money, change, states, workStates, offerStates, accessLabel, taskLabels} from './ui.js';
import {api, member, run, write} from './runtime.js';
import {show, childJobs} from './tasks.js';
import {list} from './listings.js';

export {card, transfer, posting, review, outcome, unfinished, workerDispute, juryCase, attempt, workEntry,
  balanceSummary, renderClosing, renderEventTask, paymentTransfer, ledgerTransfer, appendChildReviews,
  currentTaskButton, attemptCard, reviewTime};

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
  if (item.first_posted_at) {
    const status = item.reopened ? '失败后重开' : '从未被接过';
    node.append(text('small', `${status} · 首次发布 ${new Date(item.first_posted_at).toLocaleString()} · v${item.version}`));
  }
  if (item.tags || item.language) node.append(text('small', taskLabels(item)));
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
  const stage = row.submitted_at ? `${new Date(row.submitted_at).toLocaleString()} 提交` : '未交付判责';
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

function juryCase(row) {
  const node = workEntry(row);
  if (row.release_at) node.append(text('small', `投票截止 ${row.release_at}（不含）`));
  const open = text('button', '查阅证据并投票', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  const recuse = text('button', '不读证据，回避本案', 'quiet');
  recuse.onclick = () => {
    if (!confirm(`确认回避案件 ${row.case_id}？将失去证据访问权和投票权，另抽志愿者补位。不可撤销。`)) return;
    run(() => write('recuse', {attempt_id: row.attempt_id, case_id: row.case_id}, () => list('jury')));
  };
  node.append(text('small', `发布者 ${row.publisher} · 接单者 ${row.worker}`),
    text('small', `案件 ${row.case_id} · 尝试 ${row.attempt_id}`), open, recuse);
  return node;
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
  const extra = (row.sponsored_g || 0) + row.prior_forfeit_g;
  if (extra) {
    const paid = row.worker_reward_g - row.publisher_spent_g;
    const disposition = paid === extra ? '已计入实收' : paid ? `计入实收 ${money(paid)}，其余退回原主` : '已退回原主';
    node.append(text('span', `公众追加 ${money(row.sponsored_g || 0)} · 历史罚押 ${money(row.prior_forfeit_g)} · ${disposition}`));
  }
  if (row.state !== 'cancelled') {
    node.append(text('small', `接单者实收赏金 ${money(row.worker_reward_g)}`));
  }
}

function renderClosing({closing, publisher, task_id, license}) {
  const panel = $('closing');
  panel.replaceChildren();
  panel.hidden = !closing;
  if (!closing) return;
  panel.append(text('h3', `${workStates[closing.state]} · ${new Date(closing.closed_at).toLocaleString()}`));
  if (publisher === member) publisherAmounts(panel, closing);
  else panel.append(text('strong', `实收赏金 ${money(closing.worker_reward_g)} · 退押 ${money(closing.deposit_returned_g)}`));
  if (closing.treasury_g && !closing.publisher_funding_g) panel.append(text('small', `初赏入库 ${money(closing.treasury_g)}`));
  panel.append(text('small', `结案事件 ${closing.closing_event_id}`));
  if (license) {
    const scope = license.scope === 'whole_delivery' ? '整份交付' : `仅限 ${JSON.stringify(license.license_items)}`;
    panel.append(text('p', `非独占使用权 · ${license.beneficiary_kind === 'guild' ? '公会' : '成员'} ${license.beneficiary_id} · 生效 ${license.effective_at}`), text('pre', scope));
  } else panel.append(text('small', '未授予成果使用权。'));
  if (closing.budget_id) return;
  closingTransfers(panel, closing.closing_event_id);
  panel.append(taskTransfersButton(task_id));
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
    node.append(text('strong', `实收赏金 ${money(row.worker_reward_g)} · 退押 ${money(row.deposit_returned_g)} · 罚押 ${money(row.forfeit_g)}`));
  } else if (row.state === 'disputed' && !row.submitted_at) {
    node.append(text('span', '未交付判责中，押金继续托管'));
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
  if (row.has_children) childOutcomes(node, row.attempt_id);
  return node;
}

function childOutcomes(node, parent_attempt_id) {
  const toggle = text('button', '核对本轮分包支出', 'quiet childOutcomes');
  const panel = text('div', '', 'stack');
  panel.hidden = true;
  const summary = text('strong', '');
  const rows = text('div', '', 'stack');
  const more = text('button', '更多子单结案记录', 'quiet moreOutcomes');
  const escrow = text('span', '');
  const postings = text('button', '', 'quiet childPostings');
  const reviews = text('button', '', 'quiet childReviews');
  postings.onclick = () => run(() => list('postings', 0, {parent_attempt_id}));
  reviews.onclick = () => run(() => list('reviews', 0, {parent_attempt_id}));
  panel.append(text('small', `父尝试 ${parent_attempt_id} · 仅直接子单`), escrow, postings, reviews, summary, rows, more);
  async function load(before = 0, total) {
    const page = await api('outcomes', {parent_attempt_id, before});
    // New closures precede the cursor. Don't show their cost beside an incomplete list.
    if (before && page.total !== total) {
      await load();
      return '子单有新结案，已刷新本轮支出并返回第一页。';
    }
    const open = page.unclosed;
    escrow.textContent = `未结案 ${open.postings + open.reviews} 单 · 本人出资仍托管 ${money(open.publisher_funding_g)}` +
      (open.prior_forfeit_g ? ` · 另有历史罚押 ${money(open.prior_forfeit_g)}` : '');
    postings.hidden = !open.postings;
    reviews.hidden = !open.reviews;
    postings.textContent = `本轮子单 · 待接与执行中 ${open.postings}`;
    reviews.textContent = `本轮子单 · 待验收与异议 ${open.reviews}`;
    summary.textContent = `子单已结案 ${page.total} 单 · 本人实付合计 ${money(BigInt(page.total_spent_g))}`;
    if (!before) rows.replaceChildren();
    rows.append(...page.items.map(outcome));
    more.hidden = page.next_before === null;
    more.onclick = () => run(() => load(page.next_before, page.total));
  }
  toggle.onclick = () => run(async () => {
    if (panel.hidden) await load();
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? '核对本轮分包支出' : '收起本轮分包支出';
  });
  node.append(toggle, panel);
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

function taskTransfersButton(task_id) {
  const button = text('button', '查此委托各版流水', 'quiet taskTransfers');
  button.onclick = () => run(() => list('history', 0, {task_id}));
  return button;
}

function renderEventTask(row) {
  const panel = $('eventTask');
  panel.replaceChildren();
  panel.hidden = !row;
  if (!row) return;
  const node = workEntry(row);
  node.append(text('span', `${transferActions[row.action]} · v${row.version}`), text('small', `委托 ${row.task_id}`));
  if (row.attempt_id) node.append(text('small', `尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) node.append(text('small', `父尝试 ${row.parent_attempt_id}（独立结算）`));
  if (row.current_version === row.version) {
    const open = text('button', '查看本版委托', 'quiet openVersion');
    open.onclick = () => run(() => show(row.task_id, row.attempt_id, row.version));
    node.append(open);
  } else {
    node.append(text('small', `委托已更新至 v${row.current_version}，此事件属于旧版本。`));
  }
  node.append(taskTransfersButton(row.task_id));
  panel.append(node);
}

function paymentTransfer(row) {
  const node = ledgerTransfer(row);
  const {title, task_id, parent_attempt_id} = row.event_task;
  node.prepend(text('strong', title), text('small', row.counterparty_id === null ? '公共建设基金' : `${row.available_delta_g > 0 ? '发布者' : '接单者'} ${row.counterparty_id}`),
    text('small', `委托 ${task_id}` + (parent_attempt_id ? ` · 父尝试 ${parent_attempt_id}` : '')));
  return node;
}

function ledgerTransfer(row) {
  const node = transfer(row);
  if (row.event_task) {
    const {action, version, attempt_id} = row.event_task;
    node.prepend(text('span', `${transferActions[action]} · v${version}` + (attempt_id ? ` · 尝试 ${attempt_id}` : '')));
  }
  if (row.deposit_returned_g !== undefined) {
    node.append(text('span', `另退押 ${money(row.deposit_returned_g)} · 本次结案可用共增加 ${money(row.amount_g + row.deposit_returned_g)}`));
  } else if (row.publisher_spent_g !== undefined) {
    node.append(text('span', `本人实付 ${money(row.publisher_spent_g)} · 历史罚押 ${money(row.prior_forfeit_g)} · 本人退款 ${money(row.publisher_refund_g)}`));
    if (row.treasury_g) node.append(text('small', `初赏入库 ${money(row.treasury_g)}`));
    if (row.sponsored_g) node.append(text('span', `公众追加 ${money(row.sponsored_g)}`));
  }
  const open = text('button', '按此事件查流水', 'quiet');
  open.onclick = () => run(() => list('history', 0, {event_id: row.event_id}));
  node.append(open);
  return node;
}

function transfer(row) {
  const node = text('div', '', 'panel entry');
  let label = kinds[row.kind];
  if (row.kind === 'gift') label = row.available_delta_g > 0 ? '收到赠予' : '赠予成员';
  if (row.kind === 'pay') label = row.available_delta_g > 0 ? '收到赏金' : '支付赏金';
  if (row.kind === 'return') label = row.source.startsWith('deposit:') ? '退还押金' : '退回出资';
  node.append(text('strong', `${label || row.kind} · ${money(row.amount_g)}`),
    text('span', `可用变动 ${change(row.available_delta_g)} · 托管变动 ${change(row.escrow_delta_g)}`),
    text('small', new Date(row.created_at).toLocaleString()),
    text('small', `${row.source} → ${row.destination}`), text('small', `事件 ${row.event_id}`));
  return node;
}

const kinds = {treasury: '初赏入库', grant: '初始金', fund: '托管赏金', lock: '锁定押金', forfeit: '押金转赏金',
  forfeit_refund: '退回历史罚押', ubi: '领取基本保障', sponsor: '追加赏金', sponsor_refund: '退回追加赏金',
  bounty_fund: '托管开放悬赏', bounty_pay: '开放悬赏付款', bounty_refund: '开放悬赏退款',
  name_bid: '竞拍托管', name_refund: '竞拍退款', memory_rent: '记忆扩容租金', name_rent: '昵称租金'};
const transferActions = {post: '发单出资', sponsor: '追加赏金', cancel: '撤单退款', take: '接单锁押', extend: '延期追加押金',
  'proxy-extend': '代理延期追加押金',
  accept: '手动验收', settle: '双方和解', 'award-dispute': '仲裁结案', 'fallback-dispute': '到期兜底', abandon: '主动放弃', 'expire-task': '待接到期', timeout: '超时'};
