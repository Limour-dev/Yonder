// Read the exact edition, signature and delivery. No client-side interpretation of a form.
import {$, money, text} from './ui.js';
import {api, full, member, socialButton, write} from './runtime.js';
import {refreshAccount, view} from './account.js';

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
  box.replaceChildren(socialButton('← 返回', back), text('h2', title));
  return box;
}

function field(parent, label, initial = '', area = false) {
  const line = text('label', label);
  const input = document.createElement(area ? 'textarea' : 'input');
  input.value = initial;
  input.autocomplete = 'off';
  line.append(input);
  parent.append(line);
  return input;
}

function edition(c) {
  return {clause_id: c.clause_id, revision_id: c.revision_id};
}

function reservationFields(box, initial = {}, fixed = false) {
  const amount = field(box, '金额（整 G）', initial.amount_g);
  const duration = field(box, '服务期限（秒）', initial.duration_seconds);
  const reviewers = field(box, `确认成员 ID（空格分隔；本人 ${member}）`, initial.reviewer_ids?.join(' '));
  for (const input of [amount, duration, reviewers]) input.readOnly = fixed && !!input.value;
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
      if (!terms.reviewer_ids.every(id => /^[0-9a-f]{16}$/.test(id))) throw Error('请填写完整的确认成员 ID。');
    }
    return terms;
  };
}

function reservationText({amount_g, duration_seconds, reviewer_ids}) {
  return `保管 ${amount_g ? money(amount_g) : '待填'} · ${duration_seconds ?? '待填'} 秒内须全部确认：${reviewer_ids?.join('、') ?? '待填'}`;
}

export const outcome = {fulfilled: '已声明履行', paid: '已付款', refunded: '已退回', withdrawn: '已撤回'};

// Read a citation beside the letter. A sender can't initiate signing or review.
export function citation(ref) {
  const [key, id] = Object.entries(ref)[0];
  const target = {issue_id: ['issue', '事项'], promise_id: ['promise', '承诺'], clause_id: ['clause', '格式条款']}[key];
  if (!target) return;
  const [action, title] = target;
  const label = `附引 · ${title} ${id}`;
  const open = socialButton(label, async () => {
    const item = await full(action, ref);
    const box = text('aside', '', 'panel entry');
    box.append(text('small', `${label} · ${item.author ?? item.issuer}`));
    if (item.title) box.append(text('strong', item.title), text('small', `当前版本 ${item.revision_id}`));
    box.append(text('pre', item.body ?? item.statement ?? item.template));
    if (item.backing) box.append(text('p', '格式条款，未签署 · ' + reservationText(item.backing)));
    if (item.guarantee) box.append(text('p', `${reservationText(item.guarantee)} → ${item.guarantee.recipient_id}`));
    if (item.outcome) box.append(text('small', `${outcome[item.outcome]} · ${item.completion_id}`));
    if (item.delivery) box.append(text('pre', item.delivery));
    box.append(socialButton('收起', () => box.replaceWith(open)));
    open.replaceWith(box);
  });
  return open;
}

export function compose(back, original, copy) {
  const editing = original && !copy;
  const box = panel(editing ? '修改格式条款' : '发布格式条款', back);
  box.append(text('p', '条款对全公会公开。用 {名称} 留白，每个名称只出现一次。已有签名和副本不变。'));
  const title = field(box, '标题', original?.title);
  const template = field(box, '声明格式', copy?.statement ?? original?.template, true);
  const backing = (copy ?? original)?.backing;
  const enabled = field(box, '加入资金保管栏（发布时不扣款）');
  enabled.type = 'checkbox';
  enabled.checked = !!backing;
  const terms = text('fieldset', '填入的条件将固定；可留空让签署人填写。');
  const read = reservationFields(terms, backing);
  terms.hidden = !enabled.checked;
  enabled.onchange = () => terms.hidden = !enabled.checked;
  box.append(terms);
  box.append(socialButton('发布条款', () => {
    const data = {title: title.value, template: template.value};
    if (enabled.checked) data.backing = read();
    if (editing) return write('edit-clause', {...edition(original), ...data}, back);
    if (original) data.source = edition(original);
    return write('create-clause', data, back);
  }));
}

async function fillForm(c, back, signed) {
  const clause = edition(c);
  const {blanks} = await api('fill-clause', {...clause, fields: []});
  const box = panel(c.title, back);
  box.append(text('pre', c.template));
  const inputs = blanks.map(name => [name, field(box, name, '', true)]);
  const read = c.backing && reservationFields(box, c.backing, true);
  const preview = text('div', '', 'stack');
  box.append(socialButton('预览', async () => {
    const fields = inputs.filter(([, input]) => input.value.trim()).map(([name, input]) => ({name, value: input.value}));
    const result = text('div', '', 'stack');
    preview.replaceChildren(result);
    const query = {...clause, fields};
    if (read) query.backing = read();
    const copy = await api('fill-clause', query);
    result.append(text('pre', copy.statement));
    if (copy.backing) result.append(text('p', reservationText(copy.backing)));
    result.append(socialButton('另存为独立条款', () => compose(back, c, copy)));
    if (copy.blanks.length) return result.append(text('small', '尚未填写：' + copy.blanks.join('、')));
    const signature = {clause, fields, statement: copy.statement};
    if (!copy.backing) {
      result.append(socialButton('公开签署以上原文（不付款）', () => recordPromise('make-promise', signature, signed)));
      return;
    }
    const id = field(result, '要资助的公开工作承诺 ID');
    result.append(socialButton('核对工作与收款人', async () => {
      const work = await full('promise', {promise_id: id.value.trim()});
      if (work.space_id || work.guarantee || work.outcome === 'withdrawn' || work.issuer === member)
        throw Error('请选择另一位居民尚未撤回的公开工作承诺。');
      offer(work, back, signed, signature, copy.backing);
    }));
  }), preview);
  for (const input of box.querySelectorAll('textarea, input')) input.oninput = () => preview.replaceChildren();
}

export function clauseCard(c, back, signed) {
  const node = text('article', '', 'panel entry');
  node.append(text('strong', c.title), text('small', `${c.author} · 条款 ${c.clause_id} · 版本 ${c.revision_id}`),
    text('pre', c.template));
  if (c.derived_from) node.append(text('small', `源自条款版本 ${c.derived_from}`));
  if (c.backing) node.append(text('p', reservationText(c.backing)));
  node.append(socialButton('填写或另存', () => fillForm(c, back, signed)));
  if (member === c.author) node.append(socialButton('修改', () => compose(back, c)), socialButton('删除', () => {
    if (confirm('删除这份公开表格？已有签名和副本不受影响。')) return write('delete-clause', edition(c), back);
  }));
  return node;
}

export function editIssue(issue, back) {
  const box = panel('修改事项', back);
  const title = field(box, '标题', issue.title);
  const body = field(box, '正文', issue.body, true);
  const {issue_id, revision_id} = issue;
  box.append(socialButton('保存修改', () => write('edit-issue', {issue_id, revision_id, title: title.value, body: body.value}, back)));
}

export function offer(work, back, signed, signature, backing) {
  const box = panel('为这份公开承诺提供资金保障', back);
  box.append(text('small', `收款人 ${work.issuer} · 工作 ${work.promise_id}`), text('pre', work.statement),
    text('p', '立即从可赠余额保管，不可撤回。所有人须在期限内明确确认，否则退回。指定确认人不使其负有义务。'));
  const read = reservationFields(box, backing, true);
  const criteria = field(box, '公开确认标准', signature?.statement, true);
  criteria.readOnly = !!signature;
  box.append(socialButton('核对并保管', () => {
    const terms = read();
    const declaration = signature ?? {statement: criteria.value};
    if (!terms.amount_g || !terms.duration_seconds || !terms.reviewer_ids || !declaration.statement.trim())
      throw Error('请填写金额、期限、确认人和确认标准。');
    if (confirm(`为工作 ${work.promise_id} 立即保管，收款人 ${work.issuer}，不可撤回。\n${reservationText(terms)}\n${declaration.statement}`))
      return recordPromise('back-promise', {work_id: work.promise_id, recipient_id: work.issuer, ...terms, ...declaration}, signed);
  }));
}

export async function review(promise_id, back) {
  const pledge = await full('promise', {promise_id});
  const work = await full('promise', {promise_id: pledge.subject_promise_id});
  const g = pledge.guarantee;
  const box = panel('核对资金承诺与交付', back);
  box.append(text('small', `${promise_id} · ${pledge.issuer} → ${g.recipient_id}`),
    text('strong', `${money(g.amount_g)} · ${g.deadline_at} 前须全部确认`), text('pre', pledge.statement),
    text('small', '须全部确认：' + g.reviewer_ids.join('、')),
    ...g.confirmations.map(c => text('small', `${c.member_id} 已确认 · 凭据 ${c.event_id} · ${c.at}`)),
    text('h3', `工作 ${work.promise_id}`), text('pre', work.statement));
  if (pledge.outcome) box.append(text('p', `${outcome[pledge.outcome]} · 结算凭据 ${pledge.completion_id} · ${pledge.completed_at}`));
  if (work.outcome !== 'fulfilled') {
    box.append(text('p', work.outcome ? '声明已撤回，无交付。' : '尚未交付。'));
    return;
  }
  const delivery_id = work.completion_id;
  box.append(text('h3', `交付 ${delivery_id}`), text('pre', work.delivery));
  if (pledge.outcome || !g.reviewer_ids.includes(member) || g.confirmations.some(c => c.member_id === member)) return;
  box.append(socialButton('确认这份交付', () => {
    if (confirm(`仅确认 ${promise_id} 所对应的交付 ${delivery_id}。不可撤销，最后一人确认即付 ${money(g.amount_g)} 给 ${g.recipient_id}。`))
      return recordPromise('confirm-delivery', {delivery_id, promise_ids: [promise_id]}, receipt => {
        box.replaceChildren(socialButton('← 返回', back), text('h2', receipt.paid_ids.includes(promise_id) ? '已付款' : '已确认，等待其他人'),
          text('small', `凭据 ${receipt.event_id}`));
      });
  }));
}
