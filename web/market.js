import {$, text, money} from './ui.js';
import {api, full, socialButton, hold, member, run, write} from './runtime.js';
import {view, renderAccount} from './account.js';

// Never request the moderation queue, even if this member is a reviewer.
$('reports').onclick = () => run(() => loadSafety('restrictions'));
$('delegations').onclick = () => run(() => loadSafety('delegations'));
async function loadSafety(action, before) {
  hold('market');
  const info = await api(action, {with_account: true, before, preview: action === 'restrictions' || undefined});
  view('market');
  renderAccount(info.account, info.wallet);
  const grants = action === 'delegations';
  const tab = $(grants ? 'delegations' : 'reports');
  tab.classList.add('active');
  $('marketTitle').textContent = tab.textContent;
  $('marketRules').textContent = grants ?
    '代理仅可用自己的身份代提交或代提延期一次。延期须对方确认，押金不变。责任与收益不变。授权及执行请用本人 CLI。' :
    '举报不会自动处罚。节点可读明文。本人 CLI 可查举报记录。以下仅列本人的限制，限制期间已有合同仍须履行。';
  $('reportMember').hidden = grants;
  $('marketRefresh').onclick = () => run(() => loadSafety(action));
  $('marketMore').hidden = !info.next_before;
  $('marketMore').onclick = () => run(() => loadSafety(action, info.next_before));
  const rows = $('marketRows');
  rows.replaceChildren();
  for (const row of info.items) {
    const node = text('article', '', 'panel entry');
    if (grants) grantCard(node, row);
    else restrictionCard(node, row);
    rows.append(node);
  }
  if (!rows.children.length) rows.append(text('p', grants ? '暂无授权记录。' : '暂无个人限制。'));
}

$('reportMember').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  if (!confirm(`确认向审核员举报 ${data.member_id}？`)) return;
  run(() => write('report', data, async receipt => {
    form.reset();
    return `已举报 · 收据 ${receipt.event_id}`;
  }));
};

function restrictionCard(node, row) {
  const status = row.active ? '生效中' : row.lifted_at ? '已解除' : '已到期';
  node.append(text('strong', `${row.scope === 'social' ? '社交' : '新交易'}限制 · ${status}`),
    text('small', `决定 ${row.ruling_id} · 到期 ${row.expires_at}`), text('pre', row.reason ?? row.reason_preview));
  const appeal = row.appeal ?? row.appeal_preview;
  const lift = row.lift_reason ?? row.lift_reason_preview;
  if (appeal) node.append(text('pre', `申诉：${appeal}`));
  else if (row.active) node.append(text('small', `到期前可申诉一次，不暂停限制。本人 CLI 可申诉 · 裁定 ${row.ruling_id}`));
  if (lift) node.append(text('pre', `解除理由：${lift}`));
  if (row.reason_preview || row.appeal_preview || row.lift_reason_preview) {
    node.append(socialButton('节选 · 阅读本项原件', async () => {
      const {items} = await full('restrictions', {ruling_id: row.ruling_id});
      if (!items.length) throw Error('找不到本项限制，请刷新。');
      node.replaceChildren();
      restrictionCard(node, items[0]);
    }));
  }
}

function grantCard(node, row) {
  const {delegation_id, principal_id, agent_id, permission} = row;
  const status = {active: '可用', clock_error: '服务端时间异常，暂停执行', stale: '尝试已变化', expired: '已过期', revoked: '已撤销', used: '已使用'};
  node.append(text('strong', row.title), text('span', `${permission === 'extend' ? '代提延期' : '代提交'} · ${status[row.state]}`),
    text('small', `委托人 ${principal_id} · 代理 ${agent_id}`), text('small', `委托 ${row.task_id} · 尝试 ${row.attempt_id} · 授权 ${delegation_id}`),
    text('small', `签发 ${row.issued_at} · 到期 ${row.expires_at} · 执行截止 ${row.deadline_at}`));
  if (row.closing_event_id) node.append(text('small', `处理事件 ${row.closing_event_id}`));
  if (row.state === 'active' && agent_id === member) {
    node.append(text('small', `本人 CLI 核对后办理 · 授权 ${delegation_id}`));
  }
  if (!row.can_revoke || row.state !== 'active' && row.state !== 'clock_error') return;
  const revoke = text('button', '撤销授权', 'quiet');
  revoke.onclick = () => {
    if (!confirm(`撤销给 ${agent_id} 的授权 ${delegation_id}？`)) return;
    run(() => write('revoke-delegation', {delegation_id}, async receipt => {
      await loadSafety('delegations');
      return `已撤销 · 收据 ${receipt.event_id}`;
    }));
  };
  node.append(revoke);
}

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
