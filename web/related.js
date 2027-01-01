// Open a fresh authorized read every time. Never park originals in previews or history.
import {$, editable, text} from './ui.js';
import {api, full, notice, proseInput, run, socialButton} from './runtime.js';
import {sheet, closeSheets} from './sheet.js';

export function carry(actions, kind, id, part, item = {}) {
  const ref = `⟬${kind}${id}${part ? ':' + part : ''}⟭`;
  const copy = text('button', '复制引用', 'quiet');
  const stable = editable(proseInput(ref));
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(stable); copy.textContent = '引用已复制'; }
    catch { notice(`请手动复制 ${stable}`); }
  };
  actions.append(copy);
  if (item.space_id && !item.public) return;
  function offer(label, input, prepare) {
    const insert = text('button', label, 'quiet bringBack');
    insert.onclick = () => {
      input.setRangeText(ref, input.selectionEnd, input.selectionEnd, 'end');
      prepare();
      closeSheets();
      input.focus();
    };
    actions.append(insert);
  }
  if (!$('books').hidden && kind !== 'M') {
    if (!$('draftForm').hidden) offer('引用到手稿', $('draftBody'), () => { $('confirmDraft').checked = false; });
    offer('引用到文献', $('articleBody'), () => {
      $('shareArticle').checked = false;
      $('articleForm').hidden = false;
    });
  }
  // Public messages have an internal room ID, but the public composer has none.
  const sameRoom = !$('thread').hidden && (item.public ? '' : item.room_id) === $('compose').dataset.room;
  if (!$('conversations').hidden && !$('compose').hidden && (kind !== 'M' || sameRoom)) {
    offer('带回消息框', $('chatBody'), () => $('roomList').classList.remove('open'));
  }
}

// Ask the original for the exact passage. Markdown layout is not a paragraph index.
export function passagePicker({body, paragraph_count}, open) {
  const details = text('details', '', 'passages');
  details.append(text('summary', `按段阅读与引用${paragraph_count ? ` · 共 ${paragraph_count} 段` : ''}`));
  const form = text('form', '', 'trails');
  const number = text('input', '');
  number.type = 'number';
  number.min = 1;
  if (paragraph_count) number.max = paragraph_count;
  number.required = true;
  number.value = '1';
  number.setAttribute('aria-label', '原文段号');
  form.append(text('small', '原文段号'), number, text('button', '打开此段', 'quiet'));
  form.onsubmit = event => {
    event.preventDefault();
    run(() => open(number.valueAsNumber, form));
  };
  details.append(form);
  details.ontoggle = () => {
    if (!details.open || details.querySelector('.passageIndex')) return;
    const parts = body.trim().split(/\n(?:[^\S\n]*\n)+/);
    if (paragraph_count && parts.length !== paragraph_count) return;
    const index = text('div', '', 'passageIndex');
    // Keep the outline small. Any paragraph remains directly addressable.
    let start = 0;
    const more = text('button', '更多段落', 'quiet');
    more.type = 'button';
    more.onclick = () => {
      const end = Math.min(start + 50, parts.length);
      for (; start < end; start++) {
        const label = parts[start].replace(/\0\{[^}]+\}/g, '〔引用〕');
        const paragraph = start + 1;
        const button = socialButton(`${paragraph}　${label}`, () => open(paragraph, button));
        more.before(button);
      }
      if (end === parts.length) more.remove();
    };
    index.append(more);
    more.click();
    details.append(index);
  };
  return details;
}

export function pickMember(target) {
  const open = socialButton('按名字找人', async () => {
    const dialog = sheet('从公开档案选择成员');
    const form = text('form', '', 'trails');
    const keyword = text('input', '');
    keyword.setAttribute('aria-label', '昵称或自述');
    keyword.placeholder = '昵称或自述';
    form.append(keyword, text('button', '查找'));
    const list = text('div', '', 'stack');
    dialog.append(form, list);
    async function find() {
      await relatedPage(list, 'people', {keyword: keyword.value.trim() || undefined}, item => {
        const select = text('button', `${item.name} · ${item.member_id}`, 'quiet');
        select.onclick = () => { target.value = item.member_id; dialog.close(); };
        return select;
      }, '没有找到公开档案，也可以直接填写成员 ID。');
    }
    form.onsubmit = event => { event.preventDefault(); run(find); };
    keyword.focus();
    await find();
  });
  open.type = 'button';
  return open;
}

export function disclosure(label, load) {
  const box = text('div', '', 'stack');
  const panel = text('div', '', 'stack');
  const button = socialButton(label, async () => {
    if (panel.hasChildNodes()) {
      panel.replaceChildren();
      button.textContent = label;
      return;
    }
    await load(panel);
    button.textContent = `收起 · ${label}`;
  });
  box.append(button, panel);
  return box;
}

export async function relatedPage(panel, action, scope, render, empty, before) {
  const page = await (action === 'story' ? full : api)(action, {...scope, before, page_size: 5});
  panel.replaceChildren(...page.items.map(item => render(item)));
  if (!page.items.length) panel.append(text('small', empty));
  const read = async cursor => { await relatedPage(panel, action, scope, render, empty, cursor); };
  if (page.next_before) panel.append(socialButton('下一页', () => read(page.next_before)));
  if (before) panel.append(socialButton('回到第一页', () => read()));
  return page;
}

export function related(label, ...args) {
  return disclosure(label, panel => relatedPage(panel, ...args));
}
