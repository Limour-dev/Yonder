// Open a fresh authorized read every time. Never park originals in previews or history.
import {text} from './ui.js';
import {api, socialButton} from './runtime.js';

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
