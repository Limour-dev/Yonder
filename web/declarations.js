// Read the exact edition, signature and delivery. No client-side interpretation of a form.
import {$, money, text} from './ui.js';
import {api, full, member, socialButton, write} from './runtime.js';
import {view} from './account.js';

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

export function compose(back, original, copy) {
  const editing = original && !copy;
  const box = panel(editing ? '修改格式条款' : '发布格式条款', back);
  box.append(text('p', '条款对全公会公开。用 {名称} 留白，每个名称只出现一次。已有签名和副本不变。'));
  const title = field(box, '标题', original?.title);
  const template = field(box, '声明格式', copy?.statement ?? original?.template, true);
  box.append(socialButton('发布条款', () => {
    const data = {title: title.value, template: template.value};
    if (editing) return write('edit-clause', {...edition(original), ...data}, back);
    if (original) data.source = edition(original);
    return write('create-clause', data, back);
  }));
}

export function clauseCard(c, back, signed) {
  const node = text('article', '', 'panel entry');
  node.append(text('strong', c.title), text('small', `${c.author} · 条款 ${c.clause_id} · 版本 ${c.revision_id}`),
    text('pre', c.template), socialButton('填写或另存', async () => {
      const clause = edition(c);
      const {blanks} = await api('fill-clause', {...clause, fields: []});
      const box = panel(c.title, back);
      box.append(text('pre', c.template));
      const inputs = blanks.map(name => [name, field(box, name, '', true)]);
      const result = text('div', '', 'stack');
      box.append(socialButton('预览', async () => {
        const fields = inputs.filter(([, input]) => input.value.trim()).map(([name, input]) => ({name, value: input.value}));
        const copy = await api('fill-clause', {...clause, fields});
        result.replaceChildren(text('pre', copy.statement), socialButton('另存为独立条款', () => compose(back, c, copy)));
        if (copy.blanks.length) result.append(text('small', '尚未填写：' + copy.blanks.join('、')));
        else result.append(socialButton('公开签署以上原文（不付款）', () =>
          write('make-promise', {clause, fields, statement: copy.statement}, signed)));
      }), result);
      for (const [, input] of inputs) input.oninput = () => result.replaceChildren();
    }));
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

export function offer(work, back, signed) {
  const box = panel('为这份公开承诺提供资金保障', back);
  box.append(text('small', `收款人 ${work.issuer} · 工作 ${work.promise_id}`), text('pre', work.statement),
    text('p', '立即从可赠余额保管，不可撤回。所有人须在期限内明确确认，否则退回。指定确认人不使其负有义务。'));
  const amount = field(box, '金额（整 G）');
  const duration = field(box, '有效期（秒）');
  const reviewers = field(box, `确认成员 ID（空格分隔；本人 ${member}）`);
  const criteria = field(box, '公开确认标准', '', true);
  box.append(socialButton('核对并保管', () => {
    const amount_g = Number(amount.value), duration_seconds = Number(duration.value);
    const reviewer_ids = reviewers.value.trim().split(/\s+/);
    if (![amount_g, duration_seconds].every(v => Number.isSafeInteger(v) && v > 0) || !criteria.value.trim() ||
        !reviewer_ids.every(id => /^[0-9a-f]{16}$/.test(id))) throw Error('填写正整数金额、期限、完整成员 ID 和确认标准。');
    if (confirm(`立即保管 ${money(amount_g)} 给 ${work.issuer}，不可撤回。\n${duration_seconds} 秒内须全部确认：${reviewer_ids.join('、')}\n${criteria.value}`))
      return write('back-promise', {work_id: work.promise_id, recipient_id: work.issuer, amount_g, duration_seconds,
        reviewer_ids, statement: criteria.value}, signed);
  }));
}

export async function review(promise_id, back) {
  const pledge = await full('promise', {promise_id});
  const work = await full('promise', {promise_id: pledge.subject_promise_id});
  const g = pledge.guarantee;
  const box = panel('核对资金承诺与交付', back);
  box.append(text('small', `${promise_id} · ${pledge.issuer} → ${g.recipient_id}`),
    text('strong', `${money(g.amount_g)} · ${g.deadline_at} 前须全部确认`), text('pre', pledge.statement),
    text('small', '确认人：' + g.reviewer_ids.join('、')), text('small', '已确认：' + (g.confirmed_by.join('、') || '无')),
    text('h3', `工作 ${work.promise_id}`), text('pre', work.statement));
  if (work.outcome !== 'fulfilled') {
    box.append(text('p', work.outcome ? '声明已撤回，无交付。' : '尚未交付。'));
    return;
  }
  const delivery_id = work.completion_id;
  box.append(text('h3', `交付 ${delivery_id}`), text('pre', work.delivery));
  if (pledge.outcome || !g.reviewer_ids.includes(member) || g.confirmed_by.includes(member)) return;
  box.append(socialButton('确认这份交付', () => {
    if (confirm(`仅确认 ${promise_id} 所对应的交付 ${delivery_id}。不可撤销，最后一人确认即付 ${money(g.amount_g)} 给 ${g.recipient_id}。`))
      return write('confirm-delivery', {delivery_id, promise_ids: [promise_id]}, receipt => {
        box.replaceChildren(socialButton('← 返回', back), text('h2', receipt.paid_ids.includes(promise_id) ? '已付款' : '已确认，等待其他人'),
          text('small', `凭据 ${receipt.event_id}`));
      });
  }));
}
