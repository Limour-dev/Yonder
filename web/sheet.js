import {text} from './ui.js';
import {active} from './runtime.js';

// Sheets keep the calling view (including text selection and scroll position) in place.
export function sheet(title) {
  const dialog = text('dialog', '', 'panel objectReader');
  dialog.setAttribute('aria-label', title);
  const head = text('div', '', 'sheetHead');
  const close = text('button', document.querySelector('.objectReader[open]') ? '← 返回' : '关闭', 'quiet');
  close.onclick = () => dialog.close();
  const status = text('div', '', 'readerStatus');
  status.setAttribute('role', 'status');
  head.append(close, text('strong', title), status);
  dialog.append(head);
  dialog.onclose = () => dialog.remove();
  document.body.append(dialog);
  dialog.showModal();
  return dialog;
}

export function closeSheets() {
  for (const dialog of [...document.querySelectorAll('.objectReader[open]')].reverse()) dialog.close();
}

window.addEventListener('popstate', () => {
  if (!active?.exclusive) closeSheets();
});
