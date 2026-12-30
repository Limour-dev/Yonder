import {$, text, money} from './ui.js';
import {api, full, socialButton, hold, member, run, write} from './runtime.js';
import {view, renderAccount} from './account.js';

// Never request the moderation queue, even if this member is a reviewer.
$('reports').onclick = () => run(() => loadSafety('restrictions'));
async function loadSafety(action, before) {
  hold('market');
  const info = await api(action, {with_account: true, before, preview: action === 'restrictions' || undefined});
  view('market');
  renderAccount(info.account, info.wallet);
  const tab = $('reports');
  tab.classList.add('active');
  $('marketTitle').textContent = tab.textContent;
  $('marketRules').textContent = '举报不会自动处罚。节点可读明文。以下仅列本人的限制。';
  $('marketRefresh').onclick = () => run(() => loadSafety(action));
  $('marketMore').hidden = !info.next_before;
  $('marketMore').onclick = () => run(() => loadSafety(action, info.next_before));
  const rows = $('marketRows');
  rows.replaceChildren();
  for (const row of info.items) {
    const node = text('article', '', 'panel entry');
    restrictionCard(node, row);
    rows.append(node);
  }
  if (!rows.children.length) rows.append(text('p', '暂无个人限制。'));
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


async function loadIncome() {
  hold('benefits');
  const info = await api('ubi', {with_account: true});
  view('benefits');
  renderAccount(info.account, info.wallet);
  const {pending_g, stopped_by: reasons} = info;
  $('incomePolicy').textContent = `每 24 小时 ${money(info.daily_g)} · 未领上限 ${money(info.unclaimed_cap_g)}`;
  $('incomeStatus').textContent = `可领 ${money(pending_g)} · ${reasons.length ? '未领已满' : '累计中'} · ${new Date(info.as_of).toLocaleString()}`;
  $('incomeAmount').max = pending_g;
  $('incomeAmount').value = pending_g || '';
  $('collect').disabled = $('incomeAmount').disabled = !pending_g;
  await loadObjects();
  const funds = $('publicFunds');
  funds.replaceChildren();
  await appendPage(funds, 'fund', {}, ({seal_id, available_g, escrow_g}) => {
    const entry = document.createElement('details');
    entry.append(text('summary', `公印 ${seal_id} · 可用 ${money(available_g)} · 保管 ${money(escrow_g)}`));
    entry.ontoggle = () => {
      if (!entry.open || entry.childElementCount > 1) return;
      run(() => appendPage(entry, 'fund-history', {seal_id}, row =>
        text('p', `${row.kind} · ${money(row.amount_g)} · ${row.source} → ${row.destination} · 凭据 ${row.event_id}`)));
    };
    return entry;
  });
}
$('income').onclick = $('refreshIncome').onclick = () => run(loadIncome);
function moveFunds(action, data, message) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    $('collect').disabled = true;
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

function objectWrite(action, data, message) {
  if (confirm(message)) run(() => write(action, data, async receipt => {
    await loadIncome();
    return `唯一物 ${receipt.object_id} · 收据 ${receipt.event_id}`;
  }));
}

$('mint').onclick = () => objectWrite('create-object', {}, '从钱包消耗 1 G 创造唯一物？');
$('newFund').onclick = () => {
  const amount_g = Number(prompt('从钱包划入公开账户多少整 G？'));
  if (Number.isSafeInteger(amount_g) && amount_g > 0)
    objectWrite('create-fund', {amount_g}, `划出 ${money(amount_g)}，另消耗 1 G 创造公印？收支公开。`);
};

async function appendPage(group, action, data, render) {
  const {items, next_before} = await api(action, data);
  for (const item of items) group.append(render(item));
  if (next_before) {
    const more = text('button', '继续查看');
    more.onclick = () => run(async () => {
      await appendPage(group, action, {...data, before: next_before}, render);
      more.remove();
    });
    group.append(more);
  }
}

async function loadObjects() {
  const box = $('possessions');
  box.replaceChildren();
  for (const hall of [false, true]) {
    const group = document.createElement('div');
    group.textContent = hall ? '大厅里' : '身上';
    box.append(group);
    await appendPage(group, 'objects', hall ? {hall} : {}, ({object_id, seal, mark}) => {
      const label = `${seal ? '公印' : '唯一物'} ${object_id}`;
      const line = text('p', `${label}　标记 ⟬${mark}⟭`);
      const action = text('button', hall ? '拿起' : '放在大厅');
      action.onclick = () => objectWrite(hall ? 'take-object' : 'place-object', {object_id},
        hall ? `拿起${label}？` : `放下${label}，允许任何人拿走并行使其权利？`);
      line.append(action);
      if (!hall) {
        const give = text('button', '交付');
        give.onclick = () => {
          const member_id = prompt('接收人的完整成员 ID');
          if (member_id) objectWrite('give-object', {object_id, member_id}, `把${label}及全部支配权交给 ${member_id}？不可撤回。`);
        };
        line.append(give);
      }
      return line;
    });
  }
}
