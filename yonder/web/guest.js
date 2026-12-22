// Enhance the initial HTML without starting a member session.
import {$} from './ui.js';
import {articleBody, copyLink} from './reader.js';

// A history restore can skip HTTP even with no-store. Hide the snapshot before freezing it.
window.addEventListener('pagehide', () => {
  document.body.hidden = true;
  document.title = 'Yonder';
});
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });

const search = $('searchBooks');
if (search) {
  search.onsubmit = event => {
    event.preventDefault();
    location.assign('/library?' + new URLSearchParams({q: search.querySelector('input').value.trim()}));
  };
  search.hidden = false;
}
const original = $('original');
if (original) {
  $('shareLink').append(copyLink(location.pathname));
  loadArticle().catch(() => {
    original.textContent = '未能读完文献，请刷新重试。';
  });
}

// Follow the same reading links as a script-free visitor. Markdown may span pages.
async function loadArticle() {
  const parts = [original.textContent];
  const link = document.querySelector('a[rel=next]');
  let next = link?.getAttribute('href');
  if (link) {
    link.remove();
    original.textContent = '正在读取全文…';
  }
  while (next) {
    let response = await fetch(next);
    if (response.status === 429) {
      await new Promise(resolve => setTimeout(resolve, 250));
      response = await fetch(next);
    }
    if (response.status === 404) return location.replace(location.pathname);
    if (!response.ok) throw Error();
    const page = new DOMParser().parseFromString(await response.text(), 'text/html');
    parts.push(page.getElementById('original').textContent);
    next = page.querySelector('a[rel=next]')?.getAttribute('href');
  }
  original.replaceWith(articleBody(parts.join('')));
}
