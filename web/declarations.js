import {$, money, text} from './ui.js';
import {full, member, socialButton, write} from './runtime.js';
import {refreshAccount, view} from './account.js';
import {ID_PATTERN} from './api-generated.js';

// Refresh balances and open signatures only after a definite receipt, including on retry.
export function recordPromise(action, data, done) {
  return write(action, data, async receipt => {
    await done(receipt);
    await refreshAccount();
  });
}

function panel(title, back) {
  view('detail');
  const box = $('detail');
  box.classList.add('parchment','contract');
  box.replaceChildren(socialButton('← 返回', back), text('h2', title));
  return box;
}

function field(parent, label, area = false) {
  const line = text('label', label);
  const input = document.createElement(area ? 'textarea' : 'input');
  input.autocomplete = 'off';
  line.append(input);
  parent.append(line);
  return input;
}

function reservationFields(box) {
  const amount = field(box, '金额（整 G）');
  const duration = field(box, '服务期限（秒）');
  const reviewers = field(box, `确认成员 ID（空格分隔；本人 ${member}）`);
  const required = field(box, '同一版至少几人确认（留空须全部确认）');
  return () => {
    const terms = {};
    for (const [name, input] of [['amount_g', amount], ['duration_seconds', duration]]) {
      if (!input.value.trim()) continue;
      if (!/^\d+$/.test(input.value) || !Number.isSafeInteger(+input.value) || +input.value < 1)
        throw Error('金额和服务期限须为正整数。');
      terms[name] = +input.value;
    }
    if (reviewers.value.trim()) {
      terms.reviewer_ids = reviewers.value.trim().split(/\s+/);
      const idPattern = new RegExp(`^${ID_PATTERN}$`);
      if (!terms.reviewer_ids.every(id => idPattern.test(id))) throw Error('请填写完整的确认成员 ID。');
    }
    if (required.value.trim()) {
      terms.required = Number(required.value);
      if (!Number.isSafeInteger(terms.required) || terms.required < 1 || terms.required > terms.reviewer_ids?.length)
        throw Error('请填写可达到的确认人数。');
    }
    return terms;
  };
}

function reservationText({amount_g, duration_seconds, reviewer_ids, required}) {
  return `保管 ${money(amount_g)} · ${duration_seconds} 秒内同一版须 ${required ?? reviewer_ids.length} 人确认：${reviewer_ids.join('、')}`;
}

export const outcome = {fulfilled: '已声明履行', paid: '已付款', refunded: '已退回'};

export function offer(work, back, signed) {
  const box = panel('为这份承诺提供资金保障', back);
  box.append(text('small', `收款人 ${work.issuer} · 工作 ${work.promise_id} · ${work.space_id ? '空间 ' + work.space_id : '全公会'}`), text('pre', work.statement),
    text('p', '立即锁定，不可单方撤回。指定确认人可读工作、交付和本约定，不负有义务。到期未达条件，原路退回。'));
  const read = reservationFields(box);
  const criteria = field(box, '确认标准', true);
  const source = field(box, '付款物品完整 ID（留空用本人 G）');
  box.append(socialButton('核对并保管', () => {
    const terms = read();
    const statement = criteria.value;
    if (!terms.amount_g || !terms.duration_seconds || !terms.reviewer_ids || !statement.trim())
      throw Error('请填写金额、期限、确认人和确认标准。');
    if (source.value.trim()) terms.source_id = source.value.trim();
    const payer = terms.source_id ? `随身物 ${terms.source_id}` : '本人';
    if (confirm(`从${payer}为工作 ${work.promise_id} 立即保管，收款人 ${work.issuer}，不可撤回。\n${reservationText(terms)}\n${statement}`))
    {
      const cost = prompt('必要原文每份消耗 1 G（不计入锁款）。请确认新增永恒费用：声明与工作通常共 2 G，已永恒的依据不重复收费。', '2');
      if (cost === null || !/^\d+$/.test(cost)) return;
      return recordPromise('back-promise', {work_id: work.promise_id, recipient_id: work.issuer, ...terms, statement,
        ...(Number(cost) ? {eternity_g: Number(cost)} : {})}, signed);
    }
  }));
}

export async function versions(box, promise_id, select, before) {
  const page = await full('promise-deliveries', {promise_id, before});
  for (const {delivery_id, at} of page.items)
    box.append(socialButton(`${at} · ${delivery_id}`, () => select(delivery_id)));
  if (page.next_before) {
    const more = socialButton('更早的交付', async () => {
      await versions(box, promise_id, select, page.next_before);
      more.remove();
    });
    box.append(more);
  }
}

export async function review(promise_id, back, version) {
  const pledge = await full('promise', {promise_id});
  const work = await full('promise', {promise_id: pledge.subject_promise_id, delivery_id: version});
  const g = pledge.guarantee;
  const box = panel('核对资金承诺与交付', back);
  box.append(text('small', `${promise_id} · ${pledge.issuer} → ${g.recipient_id}`),
    text('small', g.source_id ? `随身物 ${g.source_id}` : '本人'),
    text('strong', `${money(g.amount_g)} · ${g.deadline_at} 前同一版须 ${g.required} 人确认`), text('pre', pledge.statement),
    text('small', '确认人：' + g.reviewer_ids.join('、')),
    ...g.confirmations.map(c => text('small', `${c.member_id} 已确认 ${c.delivery_id} · 凭据 ${c.event_id} · ${c.at}`)),
    text('h3', `工作 ${work.promise_id}`), text('pre', work.statement));
  if (pledge.outcome) box.append(text('p', `${outcome[pledge.outcome]} · 结算凭据 ${pledge.completion_id} · ${pledge.completed_at}`));
  if (!work.delivery_id) {
    box.append(text('p', '尚未交付。'));
    return;
  }
  const {delivery_id} = work;
  await versions(box, work.promise_id, id => review(promise_id, back, id));
  box.append(text('h3', `交付 ${delivery_id}`), text('pre', work.delivery));
  if (pledge.outcome || !g.reviewer_ids.includes(member) || g.confirmations.some(c => c.member_id === member && c.delivery_id === delivery_id)) return;
  box.append(socialButton('确认这份交付', () => {
    if (confirm(`仅确认 ${promise_id} 所对应的交付 ${delivery_id}。不可撤销，达到约定人数即付 ${money(g.amount_g)} 给 ${g.recipient_id}。`))
      return recordPromise('confirm-delivery', {delivery_id, promise_ids: [promise_id]}, receipt => {
        box.replaceChildren(socialButton('← 返回', back), text('h2', receipt.paid_ids.includes(promise_id) ? '已付款' : '已确认，等待其他人'),
          text('small', `凭据 ${receipt.event_id}`));
      });
  }));
}
