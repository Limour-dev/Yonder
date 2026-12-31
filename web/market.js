import {$, text, money, editable} from './ui.js';
import {api, full, proseInput, socialButton, hold, run, write} from './runtime.js';
import {view, renderAccount} from './account.js';
import {doorway} from './explore.js';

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
  $('marketRules').textContent = '新公会没有默认审核员，举报不会自动处罚。节点可读明文。以下仅列本人的限制。';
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
  if (!confirm(`确认提交对 ${data.member_id} 的举报？没有审核员时只留卷宗，无人裁定。`)) return;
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


async function loadIncome(preferred) {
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
  await loadObjects(preferred);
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
    await loadIncome(action === 'enter-space' ? data.space_id : undefined);
    if (action === 'take-reference') return `已取下 ${editable(receipt.reference)} · 收据 ${receipt.event_id}`;
    const label = receipt.object_id ? `唯一物 ${receipt.object_id}` : `空间 ${receipt.space_id}`;
    return `${label} · 收据 ${receipt.event_id}`;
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

async function loadObjects(preferred) {
  const select = $('objectSpace'), passages = $('passages');
  const previous = preferred || select.value;
  select.replaceChildren();
  passages.replaceChildren();
  let before;
  do {
    const page = await api('spaces', {before});
    for (const place of page.items) {
      if (place.maintainer_id == null) select.add(new Option(`${place.title || '无名空间'} · ${place.space_id}`, place.space_id));
    }
    before = page.next_before;
  } while (before);
  const inside = new Set(Array.from(select.options, option => option.value));
  if (inside.has(previous)) select.value = previous;
  select.disabled = !inside.size;
  if (!inside.size) select.add(new Option('尚未进入任何地方', ''));
  select.onchange = () => run(showObjects);
  await appendPage(passages, 'passages', {}, ({space_id, title, object_id, acquire}) => {
    const via = object_id ? `凭物 ${object_id}` : '本人';
    const label = `${title || '无名空间'} · ${space_id}`;
    const line = text('p', `${label} · ${via}${acquire ? '（使用后取得个人资格）' : ''}`);
    if (!inside.has(space_id)) {
      const enter = text('button', '进入');
      enter.onclick = () => objectWrite('enter-space', {space_id, object_id: object_id || undefined},
        `进入 ${label}？在场者可看到你的成员编号。${acquire ? '这次邀请会被使用。' : ''}`);
      line.append(enter);
    }
    return line;
  });
  if (!passages.childElementCount) passages.append(text('p', '还没有进入资格。可以给随身物开辟空间。'));
  const authorities = $('authorities');
  authorities.replaceChildren();
  await appendPage(authorities, 'authorities', {}, ({space_id, title, object_id, shared}) => {
    const via = shared ? '在场者共享' : object_id ? `凭物 ${object_id}` : '本人';
    const line = text('p', `${title || '无名空间'} · ${space_id} · ${via}`);
    grantControls(line, space_id);
    if (!shared) transferControls(line, space_id);
    return line;
  });
  if (!authorities.childElementCount) authorities.append(text('p', '目前没有能为之邀请别人的空间。'));
  await showObjects();
}

function grantControls(node, space_id) {
  for (const [title, field, acquire] of [
    ['邀请居民', 'member_id'], ['制作钥匙', 'object_id'], ['制作一次性邀请', 'object_id', true]
  ]) {
    const control = text('button', title);
    control.onclick = () => {
      const person = field === 'member_id';
      const id = prompt(person ? '授予永久进入资格的成员完整 ID' : '要赋予资格的随身物完整 ID');
      if (!id) return;
      const effect = person ? '本人随时可以进入' : acquire ? '使用一次后，持有人取得永久资格' : '持有人可反复凭物进入';
      objectWrite('grant-entry', {space_id, [field]: id, acquire}, `赋予 ${id} 进入 ${space_id} 的资格？${effect}。`);
    };
    node.append(control);
  }
}

function transferControls(node, space_id) {
  for (const [label, field] of [['移交给居民', 'member_id'], ['移到随身物', 'object_id'], ['留给空间', 'shared']]) {
    const button = text('button', label);
    button.onclick = () => {
      const shared = field === 'shared';
      const target = shared || prompt(field === 'member_id' ? '居民完整 ID' : '随身物完整 ID');
      if (!target) return;
      const effect = shared ? '永久交给空间，今后所有在场者都能邀请别人，不能收回' : `移交给 ${target}，原凭据将失效`;
      objectWrite('transfer-grant', {space_id, [field]: target}, `将 ${space_id} 的邀请能力${effect}？进入资格不变。`);
    };
    node.append(button);
  }
}

async function showDisplays(space_id, place) {
  const box = $('displays');
  box.replaceChildren();
  const add = text('button', '展示引用');
  add.onclick = () => {
    const value = prompt('粘贴一个完整引用，如带 ⟬ ⟭ 的标记或文献地址');
    if (!value || !confirm(`在 ${place} 展示 ${value}？现在及以后在场者都可以看到或取下。不会交付实物。`)) return;
    run(() => write('place-reference', {space_id, reference: proseInput(value.trim())}, async () => {
      await showDisplays(space_id, place);
      return '已展示引用。';
    }));
  };
  box.append(add);
  await appendPage(box, 'displays', {space_id}, ({reference, member_id}) => {
    const line = text('p', `${reference} · 由 ${member_id} 放在这里`);
    const take = text('button', '取下');
    take.onclick = () => objectWrite('take-reference', {space_id, reference}, `只撤下 ${place} 的这处展示？原件不变。`);
    line.append(take);
    return line;
  });
}

function descriptionControls(object_id, label, held) {
  const panel = text('details', '');
  panel.append(text('summary', '说明'), doorway('读说明、故事与迁移', 'z', object_id));
  if (!held) return panel;
  const draft = text('textarea', '');
  draft.placeholder = '写一份新说明';
  draft.setAttribute('aria-label', `${label}的新说明`);
  const publish = socialButton('署名公开', () => {
    if (!draft.value.trim()) throw Error('请先写下说明。');
    const body = proseInput(draft.value);
    if (confirm(`用这段话替换${label}的公开说明？`)) return write('send', {describe: object_id, body}, () => {
      draft.value = '';
      return '说明已公开。';
    });
  });
  const withdraw = text('button', '撤下说明');
  withdraw.onclick = () => objectWrite('hide-profile', {object_id}, `撤下${label}当前的公开说明？`);
  panel.append(text('small', '当前说明全会可读，接手的人可以改写或撤下。旧稿保留，仅作者能查。'), draft, publish, withdraw);
  return panel;
}

async function showObjects() {
  const box = $('possessions'), select = $('objectSpace');
  const space_id = select.value, place = select.selectedOptions[0].text;
  box.replaceChildren();
  const gallery = $('gallery');
  gallery.hidden = !space_id;
  $('displays').replaceChildren();
  gallery.ontoggle = () => {
    if (gallery.open && space_id) run(() => showDisplays(space_id, place));
  };
  if (gallery.open && space_id) await showDisplays(space_id, place);
  if (space_id) {
    const space = await api('space', {space_id});
    const exterior = text('section', `外面是唯一物 ${space.object_id} · 标记 ⟬${space.mark}⟭`);
    const leave = text('button', '离开');
    leave.onclick = () => objectWrite('leave-space', {space_id, version: space.version},
      `离开 ${place}？将无法回看本次停留的讨论，再次进入仍需资格。`);
    exterior.append(leave);
    if (space.can_grant) grantControls(exterior, space_id);
    box.append(exterior);
  }
  for (const held of space_id ? [true, false] : [true]) {
    const group = text('div', held ? '身上' : place);
    box.append(group);
    await appendPage(group, 'objects', held ? {} : {space_id}, obj => {
      const {object_id, seal, mark, fixed, key_id, grant_count} = obj;
      const label = `${seal ? '公印' : '唯一物'} ${object_id}`;
      const line = text('p', `${label}　标记 ⟬${mark}⟭`);
      if (obj.space_id) line.append(text('small', `内部空间 ${obj.space_id}`));
      if (obj.unlocks_id) line.append(text('small', `可解除 ${obj.unlocks_id} 的固定`));
      if (grant_count) line.append(text('small', `持有者可为 ${grant_count} 处空间邀请别人`));
      if (key_id) line.append(text('small', `${fixed ? '已固定，钥匙' : '附着钥匙'} ${key_id}`));
      function button(title, act) {
        const control = text('button', title);
        control.onclick = act;
        line.append(control);
      }
      if (held) {
        if (space_id) button('放下', () => objectWrite('place-object', {object_id, space_id},
          `将${label}放在 ${place}？在场者可拿走并行使其权利。`));
        if (space_id) button('放下并固定', () => objectWrite('fix-object', {object_id, space_id, place: true},
          `将${label}放在 ${place} 并固定？${key_id ? '取下钥匙，不收费。' : '从钱包消耗 1 G 创造钥匙。'}`));
        button('交付', () => {
          const member_id = prompt('接收人的完整成员 ID');
          if (member_id) objectWrite('give-object', {object_id, member_id}, `把${label}及全部支配权交给 ${member_id}？不可撤回。`);
        });
        if (!obj.space_id) button('开辟空间', () => {
          const title = prompt('空间名称（可留空）');
          if (title !== null) objectWrite('open-interior', {object_id, title: title || undefined},
            `消耗钱包中 1 G 给${label}开辟内部空间，取得进入资格和一件可邀请他人的物件？`);
        });
      } else {
        if (!fixed) button('拿起', () => objectWrite('take-object', {object_id, space_id}, `拿起${label}？`));
        if (fixed) button('解除固定', () => objectWrite('unfix-object', {object_id, space_id}, `把钥匙放回${label}，允许在场者拿走？`));
        else button('固定', () => objectWrite('fix-object', {object_id, space_id},
          `在 ${place} 固定${label}？${key_id ? '取下钥匙，不收费。' : '从钱包消耗 1 G 创造钥匙。'}`));
      }
      const entry = document.createDocumentFragment();
      entry.append(line, descriptionControls(object_id, label, held));
      return entry;
    });
  }
}
