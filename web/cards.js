import {text, money, change} from './ui.js';

const labels = {reserve: '保管', honour: '履约付款', release: '退回', ubi: '基本收入', create: '创造唯一物', allocate: '建立基金', invite: '邀请'};
export function transfer(row) {
  const card = text('article', '', 'panel entry');
  card.append(text('strong', `${labels[row.kind] ?? row.kind} · ${money(row.amount_g)}`),
    text('p', `可用 ${change(row.available_delta_g)} · 保管 ${change(row.escrow_delta_g)}`),
    text('small', `${new Date(row.created_at).toLocaleString()} · ${row.event_id}`));
  if (['reserve', 'honour', 'release'].includes(row.kind)) card.append(text('small', `资金承诺 ${row.reference}`));
  return card;
}
