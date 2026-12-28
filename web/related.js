// Open a fresh authorized read every time. Never park originals in previews or history.
import {text} from './ui.js';
import {api, run, socialButton} from './runtime.js';
import {sheet} from './sheet.js';

export function pickMember(target) {
  const open = socialButton('按名字找人', async () => {
    const dialog = sheet('从公开档案选择成员');
    const form = text('form', '', 'trails');
    const keyword = text('input', '');
    keyword.setAttribute('aria-label', '昵称、标签或自述');
    keyword.placeholder = '昵称、标签或自述';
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
  const page = await api(action, {...scope, before, page_size: 5});
  panel.replaceChildren(...page.items.map(item => render(item)));
  if (!page.items.length) panel.append(text('small', empty));
  const read = cursor => relatedPage(panel, action, scope, render, empty, cursor);
  if (page.next_before) panel.append(socialButton('下一页', () => read(page.next_before)));
  if (before) panel.append(socialButton('回到第一页', () => read()));
  return page;
}

export function related(label, ...args) {
  return disclosure(label, panel => relatedPage(panel, ...args));
}
