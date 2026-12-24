import {$, text, money, change, states, workStates, offerStates, accessLabel, taskLabels} from './ui.js';
import {api, full, member, run, socialButton} from './runtime.js';
import {show, childJobs, list, showProfile} from './navigation.js';
import {disclosure, related} from './related.js';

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
  const deposit = mine ? '仍锁定押金' : '押金';
  const stage = `${new Date(row.submitted_at).toLocaleString()} 提交`;
  node.append(text('span', `${status} · ${stage}`),
    text('small', `约定赏金 ${money(row.reward_g)} · ${deposit} ${money(row.deposit_g)}`),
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
    text('small', `赏金 ${money(row.reward_g)} · 押金 ${money(row.deposit_g)} · 发布者 ${row.publisher}`),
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
  if (row.attempt_id) node.append(roundLink(row.attempt_id));
  return node;
}

function publisherAmounts(node, row) {
  node.append(text('strong', `${row.budget_id ? '预算' : row.sponsored_g ? '初赏' : '本人'}实付 ${money(row.publisher_spent_g)} · 出资 ${money(row.publisher_funding_g)} · 退款 ${money(row.publisher_refund_g)}`));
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

export function statementCard(bill, before) {
  const {pool, children, attempt_id, task_id} = bill;
  const panel = text('section', '', 'panel statement');
  const line = (label, amount, tag = 'div') => {
    const row = text(tag, '', 'statementLine');
    row.append(text('span', label), text('b', amount));
    panel.append(row);
  };
  panel.append(text('h3', `本轮结算单 · ${children ? '承接人' : '委托人'}`));
  if (children) {
    line('承接实际收入', change(bill.worker_reward_g));
    line('直接子单已结算净支出', change(-BigInt(children.total_spent_g)));
    line('押金锁定', change(-BigInt(bill.deposit_locked_g)));
    line('押金退回（不计收入）', change(bill.deposit_returned_g));
  }
  if (!children || bill.funding_g) {
    line('本人赏金出资', change(-BigInt(bill.funding_g)));
    line('退回本人钱包', change(bill.refund_g));
    line('其中已结算净支出', money(bill.spent_g));
  }
  line('已结算净收益', change(BigInt(bill.settled_net_g)), 'strong');
  line('本人尚在托管', money(bill.escrow_g));
  if (bill.reward_escrow_g) line('其中 · 本人赏金', money(bill.reward_escrow_g));
  if (children) {
    if (bill.deposit_escrow_g) line('其中 · 本轮押金', money(bill.deposit_escrow_g));
    line('其中 · 未结算的直接子单', money(children.unclosed.publisher_funding_g));
  }
  line('本轮钱包变化', change(BigInt(bill.wallet_delta_g)), 'strong');
  if (pool.status === 'carried') panel.append(text('small', '赏金已随委托结转，不重复计入本轮。'));
  const details = document.createElement('details');
  details.open = Boolean(before);
  const source = pool.budget_id ? `公共预算 ${pool.budget_id}` : '委托人';
  const target = {publisher: '委托人钱包', budget: '原预算', fund: '公共基金'}[pool.initial_refund_to];
  details.append(text('summary', '核对出资、流水与收据'),
    text('div', `${source}初赏 ${money(pool.initial_funding_g)} · 退回${target || ''} ${money(pool.initial_refund_g)} · 实付 ${money(pool.initial_spent_g)}`));
  if (pool.sponsored_g) details.append(text('div', `追加合计 ${money(pool.sponsored_g)} · 原路退回 ${money(pool.sponsor_refund_g)} · 实付 ${money(pool.sponsor_spent_g)}`),
    text('small', `其中本人追加 ${money(pool.own_sponsored_g)} · 退回 ${money(pool.own_sponsor_refund_g)}`));
  details.append(text('div', `承接人实收 ${money(bill.worker_reward_g)}`),
    text('small', `接单事件 ${bill.take_event_id}`));
  if (pool.funding_event_id) details.append(text('small', `出资事件 ${pool.funding_event_id}`));
  if (bill.closing_event_id) details.append(text('small', `结案事件 ${bill.closing_event_id}`));
  if (pool.budget_id) details.append(text('small', `公款不走本人钱包，可用 budget ${pool.budget_id} 核对。`));
  details.append(related('委托本人流水（含出资及历轮）', 'history', {task_id}, transfer, '无本人流水。'));
  if (children && children.total_funded_g !== '0') {
    details.append(text('strong', `直接子单累计出资 ${money(BigInt(children.total_funded_g))} · 退款 ${money(BigInt(children.total_refunded_g))}`));
    for (const item of children.items) {
      details.append(text('div', `${item.title} · ${states[item.state]}`),
        text('div', `出资 ${money(item.funding_g)} · 退款 ${money(item.refund_g)} · 实付 ${money(item.spent_g)} · 托管 ${money(item.escrow_g)}`),
        text('small', `出资事件 ${item.funding_event_id}` + (item.closing_event_id ? ` · 结案事件 ${item.closing_event_id}` : '')),
        related(`子单流水 · ${item.task_id}`, 'history', {task_id: item.task_id}, transfer, '无本人流水。'));
    }
    // Replace the totals together with their page; children may settle between reads.
    const refresh = async cursor => {
      const {statement} = await api('attempt', {attempt_id, preview: true, before: cursor});
      panel.replaceWith(statementCard(statement, cursor));
    };
    if (children.next_before) details.append(socialButton('下一页子单', () => refresh(children.next_before)));
    if (before) details.append(socialButton('回到首页', () => refresh()));
  }
  panel.append(details, related('本轮本人流水', 'history', {attempt_id}, transfer, '本轮接单和结案没有本人流水。'));
  return panel;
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
  return attemptCard(row, ['abandoned', 'timed_out'].includes(row.state) ? null : currentTaskButton(row));
}

function attemptCard(row, currentLink) {
  const node = workEntry(row);
  const when = time => new Date(time).toLocaleString();
  node.append(text('span', `${workStates[row.state]} · v${row.version} · 接单 ${when(row.taken_at)}`),
    text('small', `约定赏金 ${money(row.reward_g)} · 押金 ${money(row.deposit_g)}`));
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
  node.append(roundLink(row.attempt_id, row.state === 'abandoned' ? `回看失败经验 · 委托 ${row.task_id}` : '回看本轮'));
  if (row.has_children) {
    const parent_attempt_id = row.attempt_id;
    const links = text('div', '', 'row');
    for (const [action, label] of [['postings', '未交付'], ['reviews', '待验收与异议'], ['outcomes', '结案']]) {
      const button = text('button', `本轮子单 · ${label}`, 'quiet');
      button.dataset.children = action;
      button.onclick = () => run(() => list(action, {parent_attempt_id}));
      links.append(button);
    }
    node.append(links, text('small', `本轮结算单含分包总支出 · 父尝试 ${parent_attempt_id}`));
  }
  if (row.statement) node.append(statementCard(row.statement));
  return node;
}

export function sharedRound(row) {
  const node = workEntry(row);
  node.append(text('span', `${workStates[row.state]} · v${row.version} · ${new Date(row.taken_at).toLocaleString()} 接单`),
    text('small', `发布者 ${row.publisher} · 接单者 ${row.worker}`),
    text('small', `委托 ${row.task_id} · 尝试 ${row.attempt_id}`),
    text('strong', `接单者实收赏金 ${money(row.worker_reward_g)}`), roundLink(row.attempt_id));
  return node;
}

function labeledMessage(item) {
  const line = text('div', '', 'chatLine');
  const body = text('pre', item.body ?? item.body_preview);
  line.append(text('small', `${item.sender} · ${item.sent_at} · 消息 ${item.message_id}`), body);
  if (item.body_preview !== undefined) {
    const open = socialButton('节选 · 阅读全文', async () => {
      body.textContent = (await full('message', {message_id: item.message_id})).body;
      open.remove();
    });
    line.append(open);
  }
  return line;
}

export function roundLink(attempt_id, label = '回看本轮与结算单') {
  return disclosure(label, async panel => {
    const row = await full('attempt', {attempt_id, include_evidence: true});
    const peer = row.publisher === member ? row.worker : row.publisher;
    panel.append(text('strong', `${row.title} · v${row.version} · ${workStates[row.state]}`),
      text('small', `委托 ${row.task_id} · 尝试 ${attempt_id} · 接单事件 ${row.take_event_id}`),
      text('small', `发布者 ${row.publisher} · 接单者 ${row.worker} · ${new Date(row.taken_at).toLocaleString()} 接单`),
      socialButton(`与 ${peer} 的往来`, () => showProfile(peer, peer, null, true)),
      text('span', `约定赏金 ${money(row.reward_g)} · 押金 ${money(row.deposit_g)}`),
      text('small', '当时的验收条件'), text('pre', row.criteria));
    panel.append(text('small', `执行 ${row.terms.duration_seconds} 秒 · 核验 ${row.terms.review_seconds} 秒 · ` +
      (row.terms.subcontract ? '可独立分包' : '不允许分包')));
    if (row.submitted_at) panel.append(text('small', `交付时间 ${new Date(row.submitted_at).toLocaleString()}`));
    const terms = document.createElement('details');
    terms.append(text('summary', '本版合同条款'), text('pre', JSON.stringify(row.terms, null, 2)));
    panel.append(terms);
    for (const [record, name] of [[row.submission, '交付'], [row.failure, '失败笔记']]) {
      if (record) panel.append(text('small', `${name} · 事件 ${record.event_id}`), text('pre', record.body));
    }
    if (row.closing_event_id) panel.append(text('small', `结案事件 ${row.closing_event_id}`));
    if (row.closing && row.publisher === member) publisherAmounts(panel, row.closing);
    if (row.worker === member) panel.append(text('span', `实收赏金 ${money(row.worker_reward_g)} · 退押 ${money(row.deposit_returned_g)}`));
    if (row.license) {
      const scope = row.license.scope === 'whole_delivery' ? '整份交付' : row.license.license_items.join('、');
      panel.append(text('small', `实付后非独占使用权 · ${row.license.beneficiary_id}`), text('pre', scope));
    }
    panel.append(statementCard(row.statement),
      related('本轮标注的私信', 'messages', {attempt_id, preview: true}, labeledMessage, '没有本轮标注的私信。'));
    if (row.terms.subcontract) panel.append(related('可见直接子单', 'list', {parent_attempt_id: attempt_id}, card, '暂无可见直接子单。'));
    if (row.parent_attempt_id && row.publisher === member) panel.append(roundLink(row.parent_attempt_id, '回看原父单'));
    if (!['abandoned', 'timed_out'].includes(row.state)) {
      panel.append(socialButton('打开本轮委托与核验记录', () => show(row.task_id, attempt_id)));
    }
  });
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
      const {items, event_totals} = await api('history', {event_id});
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
  if (row.counterparty_id && row.event_task?.attempt_id) node.append(roundLink(row.event_task.attempt_id));
  return node;
}

const kinds = {grant: '初始金', fund: '托管赏金', lock: '锁定押金',
  ubi: '领取基本保障', sponsor: '追加赏金', sponsor_refund: '退回追加赏金',
  bounty_fund: '托管开放悬赏', bounty_pay: '开放悬赏付款', bounty_refund: '开放悬赏退款'};
