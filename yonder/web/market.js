import {$, text, money, states} from './ui.js';
import {api, hold, member, run, write} from './runtime.js';
import {view, renderAccount} from './account.js';
import {openEditor, show} from './tasks.js';
import {currentTaskButton} from './cards.js';

export {budgetButton};

const marketTitles = {reports: '举报记录', restrictions: '我的限制', delegations: '授权代理', bounties: '开放悬赏', bounty: '悬赏详情'};
const bountyRules = '无押金，每人一份明文。发布起 14 天截稿，再给 72 小时评审，核实停机据实顺延。按入队顺序审稿，首份通过者独得赏金，仅中选稿授发布者非独占使用权。无待审可撤，到期无人中选全退。已读内容无法收回。';
const marketRules = {
  reports: '举报不会自动处罚。举报审核员须回避本人案件，可限制社交发布或新交易，已有合同仍须履行。节点和备份可读明文。',
  restrictions: '限制期内可申诉一次，由独立复核员复核。申诉不暂停限制；多项限制分别解除。',
  delegations: '仅限本人接取的无名单、非官方、无预约仲裁委托。代理用自己的身份代提交或从你的钱包追加指定押金一次，不获得私聊、记忆或账户读取权。履约责任与收益不变。异议时待投席位可读明文交付。',
  bounties: bountyRules, bounty: bountyRules,
};
for (const tab of ['reports', 'delegations', 'bounties']) $(tab).onclick = () => run(() => loadMarket(tab));

async function loadMarket(action, before = 0, bounty_id) {
  hold('market');
  const info = await api(action, {with_account: true, ...(bounty_id ? {bounty_id} : {before})});
  view('market');
  renderAccount(info.account, info.wallet);
  $(action === 'bounty' ? 'bounties' : action === 'restrictions' ? 'reports' : action).classList.add('active');
  $('marketTitle').textContent = info.reviewer ? '举报审核' : marketTitles[action];
  $('marketRules').textContent = marketRules[action];
  $('reportMember').hidden = action !== 'reports';
  $('grantAgent').hidden = action !== 'delegations';
  $('newBounty').hidden = action !== 'bounties';
  const other = {reports: 'restrictions', restrictions: 'reports', bounty: 'bounties'}[action];
  $('marketSwitch').hidden = !other;
  $('marketSwitch').textContent = marketTitles[other] || '';
  $('marketSwitch').onclick = () => run(() => loadMarket(other));
  $('marketRefresh').onclick = () => run(() => loadMarket(action, 0, bounty_id));
  $('marketMore').hidden = !info.next_before;
  $('marketMore').onclick = () => run(() => loadMarket(action, info.next_before));
  const rows = $('marketRows');
  rows.replaceChildren();
  for (const row of info.items || [info]) {
    const node = text('article', '', 'panel entry');
    if (action === 'delegations') grantCard(node, row);
    else if (action === 'bounties' || action === 'bounty') bountyCard(node, row, !!bounty_id);
    else reportCard(node, row, info.reviewer, action === 'restrictions');
    rows.append(node);
  }
  if (!rows.children.length) rows.append(text('p', '暂无记录。'));
}

function marketWrite(action, data, message, target, form) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    form?.reset();
    if (form === $('grantAgent')) updateGrantFields();
    await loadMarket(target, 0, target === 'bounty' ? receipt.bounty_id : undefined);
    return `操作成功 · 收据 ${receipt.event_id}`;
  }));
}

function marketButton(label, handler) {
  const button = text('button', label, 'quiet');
  button.type = 'button';
  button.onclick = handler;
  return button;
}

function marketNote(node, label, submit, limit = 1024) {
  const form = document.createElement('form'), body = document.createElement('textarea');
  body.maxLength = limit;
  body.required = true;
  body.setAttribute('aria-label', label);
  body.placeholder = label;
  form.append(body, text('button', label));
  form.onsubmit = event => { event.preventDefault(); submit(body.value); };
  node.append(form);
  return form;
}

$('reportMember').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  marketWrite('report', data, `确认向审核员举报 ${data.member_id}？`, 'reports', form);
};
function reportCard(node, row, reviewer, personal) {
  const {report_id, ruling_id, scope} = row;
  if (!personal) node.append(text('strong', `被举报成员 ${row.member_id}`), text('pre', row.body),
    text('small', `举报 ${report_id} · ${row.created_at} · 举报人 ${row.reporter_id}`));
  if (!scope) {
    node.append(text('span', '待审核'));
    if (!row.can_rule) return;
    const select = document.createElement('select'), duration = document.createElement('input');
    select.append(new Option('不予限制', 'dismiss'), new Option('限制社交', 'social'), new Option('限制新交易', 'trade'));
    select.setAttribute('aria-label', '处理决定');
    duration.type = 'number';
    duration.min = 1;
    duration.required = true;
    duration.placeholder = '限制秒数';
    duration.setAttribute('aria-label', '限制秒数');
    select.onchange = () => { duration.disabled = duration.hidden = select.value === 'dismiss'; };
    select.onchange();
    const form = marketNote(node, '提交处理理由', body => {
      const dismiss = select.value === 'dismiss';
      const data = dismiss ? {report_id, body} : {report_id, scope: select.value, duration_seconds: duration.valueAsNumber, body};
      marketWrite(dismiss ? 'dismiss-report' : 'restrict', data,
        `${row.member_id} · ${select.selectedOptions[0].text}${dismiss ? '' : ` ${duration.value} 秒，理由将告知本人，请勿透露举报人`}？`, 'reports');
    });
    form.prepend(select, duration);
    return;
  }
  if (scope === 'dismissed') node.append(text('strong', '不予限制'));
  else node.append(text('strong', `${scope === 'social' ? '社交' : '新交易'}限制 · ${row.active ? '生效中' : row.lifted_at ? '已解除' : '已到期'}`),
    text('small', `到期 ${row.expires_at}`));
  if (ruling_id) node.append(text('small', `决定 ${ruling_id} · ${row.decided_at}`), text('pre', row.reason));
  if (row.appeal) node.append(text('pre', `申诉：${row.appeal}`));
  if (row.lift_reason) node.append(text('pre', `解除理由：${row.lift_reason}`));
  if (row.active && (row.can_lift || (personal && !row.appeal))) {
    const label = reviewer ? '解除限制' : '提交申诉';
    marketNote(node, `${label}并说明理由`, body => marketWrite(reviewer ? 'lift-restriction' : 'appeal-restriction',
      {ruling_id, body}, `确认${label}？决定 ${ruling_id}`, reviewer ? 'reports' : 'restrictions'));
  }
}

function updateGrantFields() {
  const {permission, add_deposit_g} = $('grantAgent').elements;
  add_deposit_g.disabled = add_deposit_g.parentElement.hidden = permission.value !== 'extend';
}
$('grantAgent').elements.permission.onchange = updateGrantFields;
$('grantAgent').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  data.duration_seconds = Number(data.duration_seconds);
  if (data.add_deposit_g) data.add_deposit_g = Number(data.add_deposit_g);
  const terms = data.add_deposit_g ? `代延期，追加我的押金 ${money(data.add_deposit_g)}` : '代提交最终交付';
  marketWrite('delegate', data, `授权 ${data.agent_id} ${terms}一次？尝试 ${data.attempt_id} · 有效 ${data.duration_seconds} 秒。`, 'delegations', form);
};
function grantCard(node, row) {
  const {delegation_id, principal_id, agent_id, amount_g} = row;
  const status = {active: '可用', clock_error: '服务端时间异常，暂停执行', stale: '尝试已变化', expired: '已过期', revoked: '已撤销', used: '已使用'};
  node.append(text('strong', row.title), text('span', `${amount_g ? `代延期 · 追加 ${money(amount_g)}` : '代提交'} · ${status[row.state]}`),
    text('small', `委托人 ${principal_id} · 代理 ${agent_id}`), text('small', `尝试 ${row.attempt_id} · 授权 ${delegation_id} · 签发 ${row.issued_at} · 到期 ${row.expires_at}`),
    marketButton('查看委托', () => run(() => show(row.task_id, row.attempt_id))));
  if (row.closing_event_id) node.append(text('small', `处理事件 ${row.closing_event_id}`));
  if (row.can_revoke) node.append(marketButton('撤销授权', () => marketWrite('revoke-delegation', {delegation_id},
    `撤销授权 ${delegation_id}？`, 'delegations')));
  else if (agent_id !== member || row.state !== 'active') return;
  else if (amount_g) node.append(marketButton('代延期', () => marketWrite('proxy-extend', {delegation_id, add_deposit_g: amount_g},
    `为 ${principal_id} 的尝试 ${row.attempt_id} 延期并从其钱包追加 ${money(amount_g)}？`, 'delegations')));
  else marketNote(node, '代提交明文交付', body => marketWrite('proxy-submit', {delegation_id, body},
    `为 ${principal_id} 提交尝试 ${row.attempt_id}？无法撤回。异议将向待投席位开放明文交付。`, 'delegations'), 8192);
}

$('newBounty').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  data.reward_g = Number(data.reward_g);
  marketWrite('post-bounty', data, `确认托管 ${money(data.reward_g)}？${bountyRules}`, 'bounty', form);
};
function bountyCard(node, row, detail) {
  const {bounty_id, state, publisher, reward_g, review, my_entry} = row;
  const status = {open: '开放中', reviewing: '已截稿，评审中', refund_due: '评审结束，待退款',
    expired: '到期已退款', clock_error: '时钟异常，暂停操作', awarded: '已发奖', cancelled: '已撤回'};
  const active = state === 'open' || state === 'reviewing';
  node.append(text('strong', row.title), text('span', `${status[state]} · ${money(reward_g)}`),
    text('small', `悬赏 ${bounty_id} · 发布者 ${publisher}`),
    text('small', `截稿 ${row.terms.entry_until} · 评审截止 ${row.terms.review_until}`));
  if (!detail) {
    node.append(marketButton('查看悬赏', () => run(() => loadMarket('bounty', 0, bounty_id))));
    return;
  }
  node.append(text('pre', row.criteria));
  if (row.winner_id) node.append(text('strong', `获奖成员 ${row.winner_id}`));
  if (row.license) node.append(text('small', `非独占使用权 · 仅限中选稿 ${row.license.entry_id} · 获许可人 ${row.license.beneficiary_id} · 生效 ${row.license.effective_at}`));
  if (row.closing_event_id) node.append(text('small', `结案事件 ${row.closing_event_id}`));
  const entry = review || my_entry;
  if (entry) {
    node.append(text('small', `序号 ${entry.seq} · 提交 ${entry.entry_id} · 作者 ${entry.author}`), text('pre', entry.body));
    if (entry.rejection_reason) node.append(text('pre', `未通过：${entry.rejection_reason}`));
    else if (my_entry && active) node.append(text('span', '等待按序验收'));
    else if (my_entry && state !== 'clock_error' && entry.entry_id !== row.winning_entry_id)
      node.append(text('span', '未中选，不付款、不授权'));
  }
  if (!active) return;
  if (review) {
    const ref = {bounty_id, entry_id: review.entry_id};
    node.append(marketButton('通过并发奖', () => marketWrite('award-bounty', ref,
      `确认支付 ${money(reward_g)} 给 ${review.author} 并结束悬赏？`, 'bounty')));
    marketNote(node, '说明未通过理由', body => marketWrite('reject-entry', {...ref, body},
      `确认拒绝 ${review.entry_id} 并继续审核？不能改选。`, 'bounty'));
  } else if (publisher === member) node.append(marketButton('撤回并退款', () => marketWrite('cancel-bounty', {bounty_id},
    `无待审提交，确认撤回 ${bounty_id} 并退回 ${money(reward_g)}？`, 'bounty')));
  else if (state === 'open' && !my_entry) marketNote(node, '提交明文挑战', body => marketWrite('enter-bounty', {bounty_id, body},
    `向 ${publisher} 提交一次？${bountyRules}`, 'bounty'), 8192);
}

function budgetButton(id) {
  const button = text('button', id ? '查看预算与委托' : '返回公共建设基金', 'quiet');
  button.onclick = () => run(() => loadFund(id));
  return button;
}

function budgetSummary(row) {
  return `${row.closed_at ? '已关闭' : '开放中'} · 拨款 ${money(row.allocated_g)} · 可用 ${money(row.available_g)} · 托管 ${money(row.escrow_g)} · 实付 ${money(row.spent_g)} · 已归还基金 ${money(row.released_g)}`;
}

async function loadFund(budget_id, before = 0) {
  hold('finance');
  const params = {before, with_account: true};
  const info = budget_id ? await api('budget', {...params, budget_id}) : await api('fund', params);
  view('finance');
  renderAccount(info.account, info.wallet);
  const project = info.budget, allocator = info.account.duties.budget === info.account.member_id;
  const actions = $('budgetActions'), rows = $('fundRows'), totals = $('fundTotals');
  actions.replaceChildren();
  rows.replaceChildren();
  $('allocate').hidden = !!project || !allocator || !info.available_g;
  $('fundTitle').textContent = project ? `项目预算 · ${project.title}` : '公共建设基金';
  if (project) {
    totals.textContent = budgetSummary(project);
    totals.append(text('small', `预算 ${budget_id} · 授权人 ${project.authorizer_id} · 发单与验收 ${project.reviewer_id}`));
    if (project.closed_at) totals.append(text('small', `关闭事件 ${project.closing_event_id} · 在途委托仍有效`));
    actions.append(budgetButton());
    if (!project.closed_at && project.reviewer_id === member && project.available_g) {
      const post = text('button', '发布官方委托');
      post.onclick = () => openEditor(null, '', project);
      actions.append(post);
    }
    if (!project.closed_at && allocator) {
      const close = text('button', '关闭预算', 'quiet');
      close.onclick = () => changeBudget('close-budget', {budget_id},
        `确认永久关闭预算 ${budget_id}？未用余额及后续退款归基金，已发委托不变。`);
      actions.append(close);
    }
  } else {
    totals.textContent = `创世 ${money(info.initial_g)} · 异议入库 ${money(info.treasury_g)} · 可分配 ${money(info.available_g)} · 预算可用 ${money(info.budgeted_g)} · 托管 ${money(info.escrow_g)} · 实付 ${money(info.spent_g)}`;
    if (info.seed_event_id) totals.append(text('small', `发行事件 ${info.seed_event_id}`));
    $('allocation').max = info.available_g;
  }
  for (const row of info.items) {
    const node = text('article', '', 'panel entry');
    node.append(text('strong', row.title));
    if (project) {
      node.append(text('span', `${states[row.state]} · 初赏 ${money(row.funding_g)} · 托管 ${money(row.escrow_g)} · 实付 ${money(row.spent_g)} · 退款 ${money(row.refund_g)}`),
        text('small', `委托 ${row.task_id} · 出资事件 ${row.funding_event_id}`));
      if (row.closing_event_id) node.append(text('small', `结案事件 ${row.closing_event_id}` +
        (row.refund_to ? ` · 退至${row.refund_to === '0000000000000002' ? '基金' : '预算'}` : '')));
      node.append(currentTaskButton(row));
    } else {
      node.append(text('span', budgetSummary(row)), text('small', `预算 ${row.budget_id} · 验收 ${row.reviewer_id}`), budgetButton(row.budget_id));
    }
    rows.append(node);
  }
  if (!info.items.length) rows.append(text('p', project ? '暂无官方委托。' : '暂无项目预算。'));
  $('moreFund').hidden = !info.next_before;
  $('moreFund').onclick = () => run(() => loadFund(budget_id, info.next_before));
  $('refreshFund').onclick = () => run(() => loadFund(budget_id));
}
$('fund').onclick = () => run(() => loadFund());
function changeBudget(action, data, message) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    $('allocate').reset();
    await loadFund(receipt.budget_id);
    return `预算操作成功 · 收据 ${receipt.event_id}`;
  }));
}
$('allocate').onsubmit = event => {
  event.preventDefault();
  const title = $('project').value, reviewer_id = $('reviewer').value, amount_g = Number($('allocation').value);
  changeBudget('open-budget', {title, reviewer_id, amount_g},
    `从公共建设基金拨出 ${money(amount_g)}，授权 ${reviewer_id} 发单与验收？预算与官方委托对公会成员公开。`);
};
async function loadIncome() {
  hold('benefits');
  const info = await api('ubi', {with_account: true});
  view('benefits');
  renderAccount(info.account, info.wallet);
  const {pending_g, giftable_g, stopped_by} = info;
  const reasons = stopped_by.map(reason => reason === 'asset_limit' ? '已达停发线' : '未领已满');
  $('incomePolicy').textContent = `每 24 小时 ${money(info.daily_g)} · 未领上限 ${money(info.unclaimed_cap_g)} · 资产停发线 ${money(info.asset_limit_g)}`;
  $('incomeStatus').textContent = `可领 ${money(pending_g)} · ${reasons.join('、') || '累计中'} · ${new Date(info.as_of).toLocaleString()}`;
  $('incomeAmount').max = pending_g;
  $('incomeAmount').value = pending_g || '';
  $('collect').disabled = $('incomeAmount').disabled = !pending_g;
  $('giftLimit').textContent = `总资产（整 G）${money(info.total_whole_g)} · 赠予线 ${money(info.gift_threshold_g)} · 可赠 ${money(giftable_g)}` +
    (info.reserved_sponsorship_g ? ` · 已预留追加 ${money(info.reserved_sponsorship_g)}` : '');
  $('giftAmount').max = giftable_g;
  $('sendGift').disabled = $('giftAmount').disabled = !giftable_g;
}
$('income').onclick = $('refreshIncome').onclick = () => run(loadIncome);
function moveFunds(action, data, message) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    $('gift').reset();
    $('collect').disabled = $('sendGift').disabled = true;
    $('available').textContent = '待刷新';
    await loadIncome();
    return `操作成功 · ${money(receipt.amount_g)} · 收据 ${receipt.event_id}`;
  }));
}
$('claimIncome').onsubmit = event => {
  event.preventDefault();
  const amount_g = Number($('incomeAmount').value);
  moveFunds('claim-ubi', {amount_g}, `确认领取基本保障 ${money(amount_g)} 到本人钱包？`);
};
$('gift').onsubmit = event => {
  event.preventDefault();
  const member_id = $('giftMember').value, amount_g = Number($('giftAmount').value);
  moveFunds('gift', {member_id, amount_g}, `确认赠予 ${money(amount_g)} 给成员 ${member_id}？立即到账，不可撤回。`);
};
