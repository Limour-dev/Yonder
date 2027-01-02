import {$, text, money, editable} from './ui.js';
import {epithet, miniature, spaceName} from './miniature.js';
import {transfer} from './cards.js';

export {loadIncome};
function enterRoom(option) {
  const detail = {id: option.value, name: option.label};
  $('benefits').dispatchEvent(new CustomEvent('journey', {detail}));
}
import {api, notice, proseInput, socialButton, hold, readingHere, run, write} from './runtime.js';
import {view, renderAccount, refreshAccount} from './account.js';
import {ID_PATTERN} from './api-generated.js';
import {newPromise} from './reuse.js';
import {doorway} from './explore.js';
import {related} from './related.js';
import {list} from './listings.js';

$('freedom').onclick = () => run(freedom);
async function freedom() {
  hold('market');
  const info = await api('accusations', {with_account: true});
  view('market');
  renderAccount(info.account, info.wallet);
  $('freedom').classList.add('active');
  $('marketTitle').textContent = info.restricted ? '本会的公共活动暂时受限' : '没有生效的指控';
  $('marketRules').textContent = info.restricted
    ? '公共发言、发表、邀请、新造物和开辟空间等暂停。你仍可私信、领取 UBI、履约、指控、声援或保存原文。声援可能降低消除成本或结束本轮。你也可以等待，不会自动扣款。'
    : '这里只显示你在本公会的情况。没有公开名单。';
  $('marketRefresh').onclick = () => run(freedom);
  const rows = $('marketRows');
  rows.replaceChildren();
  if (!info.restricted) return;
  const here = readingHere();
  const {revision_id, cost_g: amount_g, accusers, supporters, net_g} = info;
  rows.append(text('p', `本轮 · 指控 ${accusers} 人，声援 ${supporters} 人，净投入 ${money(net_g)}。`),
    socialButton(`消除本轮 · ${money(amount_g)}`, async () => {
      if (!here() || !Number.isSafeInteger(amount_g) || !confirm(`从自己的钱包消耗 ${money(amount_g)}，立即消除本会对你的本轮指控？不可撤销。`)) return;
      await write('clear-accusations', {revision_id, amount_g}, async () => {
        await freedom();
        return '本轮已结束';
      });
    }));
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
}
$('surroundings').onclick = $('income').onclick = $('refreshIncome').onclick = () => run(loadIncome);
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
  if (data.member_id !== undefined && !new RegExp(`^${ID_PATTERN}$`).test(data.member_id))
    return notice('请填写完整成员 ID，不要使用昵称。');
  if (confirm(message)) run(() => write(action, data, async receipt => {
    await loadIncome(['enter-space', 'open-interior'].includes(action) ? receipt.space_id : undefined);
    if (action === 'take-reference') return `已取下 ${editable(receipt.reference)} · 收据 ${receipt.event_id}`;
    const label = receipt.object_id ? epithet(receipt.object_id) : receipt.space_id ? epithet(receipt.space_id,'S') : '';
    return `${label} · 已记入公会`;
  }));
}

$('mint').onclick = () => objectWrite('create-object', {}, '从钱包消耗 1 G 创造唯一物？');
$('depositG').onclick = () => {
  const object_id = prompt('存入哪件随身物？请输入完整 ID');
  if (!object_id) return;
  const source_id = prompt('留空用本人 G，或输入另一件随身物完整 ID');
  if (source_id === null) return;
  const amount_g = Number(prompt('单向存入多少整 G？'));
  if (Number.isSafeInteger(amount_g) && amount_g > 0)
    objectWrite('deposit-g', {object_id, amount_g, ...(source_id ? {source_id} : {})},
      `从 ${source_id || '本人'} 存入 ${object_id} ${money(amount_g)}？不能直接取回，余额随物交付。`);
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
      const name = spaceName(place);
      const option = new Option(`${name} · ${place.space_id}`, place.space_id);
      option.label = name;
      select.add(option);
    }
    before = page.next_before;
  } while (before);
  const inside = new Set(Array.from(select.options, option => option.value));
  if (inside.has(previous)) select.value = previous;
  select.disabled = !inside.size;
  if (!inside.size) select.add(new Option('暂无可进入的空间', ''));
  select.onchange = () => run(showObjects);
  await appendPage(passages, 'passages', {}, place => {
    const {space_id, object_id, via_space_id, acquire} = place;
    const via = object_id ? `凭物 ${object_id}` : via_space_id ? `经由 ${via_space_id}` : '直接通行';
    const label = `${spaceName(place, '我的内部')} · ${space_id}`;
    const line = text('p', `${label} · ${via}${acquire ? '（使用后取得个人资格）' : ''}`);
    line.dataset.space = space_id;
    if (acquire) {
      const enter = text('button', '取得资格');
      enter.onclick = () => objectWrite('enter-space', {space_id, object_id, acquire_only: true},
        `取得 ${label} 的个人通行权？会消耗这次邀请，但不会消耗物品。`);
      line.append(enter);
    }
    return line;
  });
  if (!passages.childElementCount) passages.append(text('p', '还没有进入资格。可以给随身物开辟空间。'));
  passages.append(related('探索所有可进入的地方', 'spaces', {explore:true}, place =>
    doorway(`${spaceName(place)} · ${place.space_id}`, 'S', place.space_id), '暂无可去的地方。'));
  const authorities = $('authorities');
  authorities.replaceChildren();
  await appendPage(authorities, 'authorities', {}, place => {
    const {space_id, object_id, via_space_id} = place;
    const via = via_space_id ? `可进入者共享 · ${via_space_id}` : object_id ? `凭物 ${object_id}` : '本人';
    const line = text('p', `${spaceName(place, '我的内部')} · ${space_id} · ${via}`);
    line.append(doorway('入口', 'S', space_id),
      related('查看敲门信', 'messages', {space_id, to_right:'grant', preview:true}, item => {
        const note = text('div', '', 'panel');
        note.append(doorway('原信', 'M', item.message_id), doorway(item.sender, 'U', item.sender),
          text('p', item.body ?? item.body_preview), socialButton('授予进入资格', () => {
            if (!confirm(`让 ${item.sender} 进入 ${space_id}？对方可读旧留言、拿走未固定的物件。`)) return;
            return write('grant-entry', {space_id, member_id:item.sender}, () => '进入资格已授予。');
          }));
        return note;
      }, '当前没有敲门信。'));
    grantControls(line, place);
    transferControls(line, space_id, object_id, via_space_id);
    return line;
  });
  if (!authorities.childElementCount) authorities.append(text('p', '目前没有能直接管理授权的空间。'));
  await showObjects();
}

function grantControls(node, place) {
  const {space_id, resident} = place;
  for (const [title, field, acquire] of [
    ['邀请居民', 'member_id'], ['制作钥匙', 'object_id'], ['制作一次性邀请', 'object_id', true]
  ]) {
    const control = text('button', title);
    control.onclick = () => {
      const person = field === 'member_id';
      const id = prompt(person ? '授予永久进入资格的成员完整 ID' : '要赋予资格的随身物完整 ID');
      if (!id) return;
      const effect = person ? '本人随时可以进入' : acquire ? '使用一次后，持有人取得永久资格' : '持有人可反复凭物进入';
      const warning = resident?.is_self ? '进入者能接触你的随身物，拿走未固定的物品，阅读这里留存的信。' : '';
      objectWrite('grant-entry', {space_id, [field]: id, acquire},
        `赋予 ${id} 进入${spaceName(place, '我的内部')} · ${space_id} 的资格？${effect}。${warning}`);
    };
    node.append(control);
  }
}

function transferControls(node, space_id, from_object_id, from_space_id) {
  for (const [label, field] of [['移交给居民', 'member_id'], ['移到随身物', 'object_id'], ['留给空间', 'shared']]) {
    const button = text('button', label);
    button.onclick = () => {
      const shared = field === 'shared';
      const target = shared || prompt(field === 'member_id' ? '居民完整 ID' : '随身物完整 ID');
      if (!target) return;
      const effect = shared ? '交给空间，所有可进入者都可以授权和移交' : `移交给 ${target}，原凭据将失效`;
      objectWrite('transfer-grant', {space_id, from_object_id: from_object_id || undefined, from_space_id, [field]: target},
        `将 ${space_id} 的这份授权能力${effect}？进入资格不变。`);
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
    if (!value || !confirm(`在 ${place} 展示 ${value}？现在及以后可进入者都可以看到或取下。不会交付实物。`)) return;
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
  panel.append(text('small', '历次说明全会可读，直到原文消逝。直接持有人可以改写。'), draft, publish);
  return panel;
}

async function showObjects() {
  const box = $('possessions'), select = $('objectSpace');
  const space_id = select.value, place = select.selectedOptions[0].text;
  box.replaceChildren();
  const gallery = $('gallery');
  $('walkInside').hidden = true;
  $('pockets').replaceChildren();
  const items = [];
  gallery.hidden = !space_id;
  $('displays').replaceChildren();
  gallery.ontoggle = () => {
    if (gallery.open && space_id) run(() => showDisplays(space_id, place));
  };
  if (gallery.open && space_id) await showDisplays(space_id, place);
  if (space_id) {
    const space = await api('space', {space_id});
    const exterior = text('section', space.resident?.is_self
      ? '每位居民生来就有自己的内部。直接放在这里的物件，就是你的随身物。'
      : space.resident ? `这里是${spaceName(space)}，可以接触这位居民的随身物。` : `外面是${epithet(space.object_id)}`);
    $('walkInside').hidden = false;
    $('walkInside').onclick = () => enterRoom(select.selectedOptions[0]);
    if (space.grant_id) {
      const leave = text('button', '放弃个人通行权');
      leave.onclick = () => objectWrite('leave-space', {space_id, grant_id: space.grant_id},
        `永久放弃 ${place} 的这份个人通行权？没有其他通路就无法再读来信或拿取物品。`);
      exterior.append(leave);
    }
    if (space.can_grant) grantControls(exterior, space);
    exterior.append(socialButton('在这里签署承诺', () => newPromise({space_id}, refreshAccount)));
    exterior.append(socialButton('这里的承诺', () => list('promises', undefined, space_id)));
    box.append(exterior);
  }
  for (const held of space_id ? [true, false] : [true]) {
    const group = text('div', '', 'collection');
    group.append(text('h3', held ? '随身珍藏' : select.selectedOptions[0].label));
    if (!held) group.append(text('small', place, 'addressLine'));
    box.append(group);
    await appendPage(group, 'objects', held ? {} : {space_id}, obj => {
      const {object_id, available_g, escrow_g, mark, fixed, key_id, grant_count} = obj;
      if (!held) items.push(obj);
      const label = `${epithet(object_id)} · ${object_id}` + (available_g === undefined ? '' : ` · 可用 ${money(available_g)} · 锁定 ${money(escrow_g)}`);
      const line = text('p', '', 'specimen');
      line.dataset.relic = object_id;
      const seal = text('span', `唯一物 ${object_id}　标记 ⟬${mark}⟭`, 'addressLine');
      line.append(miniature(object_id),text('strong',epithet(object_id)),seal);
      const pick = line.querySelector('canvas');
      pick.classList.add('pick');
      pick.tabIndex = 0;
      pick.setAttribute('role','button');
      pick.setAttribute('aria-label','端详'+epithet(object_id));
      pick.onkeydown = e => {
        if (e.key === 'Enter' || e.key === ' ') {e.preventDefault();pick.click();}
      };
      pick.onclick = () => {
        box.querySelector('.picked')?.classList.remove('picked');
        line.classList.add('picked');
        line.nextElementSibling.open = true;
        line.scrollIntoView({block:'center'});
      };
      if (held) {
        const pocket = text('button',epithet(object_id));
        pocket.prepend(miniature(object_id));
        pocket.onclick = pick.onclick;
        $('pockets').append(pocket);
      }
      if (available_g !== undefined) line.append(text('small',`可用 ${money(available_g)} · 锁定 ${money(escrow_g)}`));
      if (obj.space_id) {
        const inside = Array.from(select.options).find(option => option.value === obj.space_id);
        line.append(text('small', `内部空间 · ${inside?.label ?? epithet(obj.space_id,'S')}`));
        if (inside) button('走进里面', () => enterRoom(inside));
        if (!inside) button('查看进入资格', () => {
          const passages = $('passages');
          passages.parentElement.open = true;
          const route = Array.from(passages.children).find(row => row.dataset.space === obj.space_id);
          (route ?? passages).scrollIntoView({block: 'center'});
          route?.querySelector('button')?.focus();
        });
      }
      if (obj.unlocks_id) line.append(text('small', `可解除${epithet(obj.unlocks_id)}的固定`));
      if (grant_count) line.append(text('small', `持有者可为 ${grant_count} 处空间邀请别人`));
      if (key_id) line.append(text('small', `${fixed ? '已固定，钥匙' : '附着钥匙'} · ${epithet(key_id)}`));
      function button(title, act) {
        const control = text('button', title);
        control.onclick = act;
        line.append(control);
      }
      button('基金流水', () => run(async () => {
        const history = text('section', '');
        await appendPage(history, 'history', {object_id}, transfer);
        if (!history.childElementCount) history.textContent = '暂无流水。';
        line.querySelector('section')?.remove();
        line.append(history);
      }));
      if (held) {
        if (space_id) button('递送到这里', () => objectWrite('send', {
          space_id, body: `\0{O:${obj.mark.slice(2)}}`
        }, `将${label}放入 ${place}？到访者可取走它并行使其权利。`));
        button('交付', () => {
          const member_id = prompt('接收人的完整成员 ID');
          if (member_id) objectWrite('send', {object_id, member_id}, `把${label}及全部支配权交给 ${member_id}？不可撤回。`);
        });
        if (!obj.space_id) button('开辟空间', () => {
          const title = prompt('空间名称（可留空）');
          if (title !== null) objectWrite('open-interior', {object_id, title: title || undefined},
            `消耗个人 1 G 使${label}本身成为空间？你将获得进入和授权能力。`);
        });
      } else {
        if (!fixed) button('拿起', () => objectWrite('take-object', {object_id, space_id}, `拿起${label}？`));
        if (fixed) button('解除固定', () => objectWrite('unfix-object', {object_id, space_id}, `解除固定，允许可进入者拿走${label}？`));
        else button('固定', () => objectWrite('fix-object', {object_id, space_id},
          `在 ${place} 固定${label}？${key_id ? '取下钥匙，不收费。' : '从钱包消耗 1 G 创造钥匙。'}`));
      }
      const entry = document.createDocumentFragment();
      entry.append(line, descriptionControls(object_id, label, held));
      return entry;
    });
  }
  if (!$('pockets').childElementCount) $('pockets').append(text('small','行囊还是空的。可以拿起身边未固定的物品，或用 1 G 创造一件。'));
  if (space_id) $('benefits').dispatchEvent(new CustomEvent('contents', {detail:{id:space_id,items}}));
}
