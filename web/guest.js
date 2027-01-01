// The guest page never loads credentials or starts the member client.
import {$, text} from './ui.js';
import {miniature} from './miniature.js';
import {bindSpine} from './spine.js';
import {articleBody, copyLink} from './reader.js';
import {PATHS} from './api-generated.js';
import {HOME, LIBRARY, apiOrigin, articlePath, currentArticle, libraryURL, preferred} from './guild.js';

// A history restore can skip HTTP even with no-store. Recheck grants on return.
window.addEventListener('pagehide', () => {
  document.body.hidden = true;
  document.title = 'Yonder';
});
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });

const results = $('results');
const params = new URLSearchParams(location.search);
let origin;
const linkTo = path => libraryURL(path, origin);
const search = $('searchBooks');
search.onsubmit = event => {
  event.preventDefault();
  location.assign(linkTo(LIBRARY + '?' + new URLSearchParams({q: search.elements.q.value.trim()})));
};

async function query(action, data) {
  const send = () => fetch(origin + PATHS['guest-' + action], {
    mode: 'cors', redirect: 'error', referrerPolicy: 'no-referrer',
    method: 'POST', credentials: 'omit', headers: {'Content-Type': 'application/json'}, body: JSON.stringify(data),
  });
  let response = await send();
  if (response.status === 429) {
    await new Promise(resolve => setTimeout(resolve, 250));
    response = await send();
  }
  if (!response.ok) throw Error('guest read failed', {cause: response.status});
  if (action === 'article') {
    if (response.headers.get('Content-Type')?.split(';')[0] !== 'text/plain') throw Error('invalid article');
    return new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(await response.arrayBuffer());
  }
  return response.json();
}

function published(item) {
  const date = new Date(item.published_at).toISOString().slice(0, 16).replace('T', ' ');
  return text('small', `文献 ${item.article_id} · ${date} UTC`);
}

async function catalogue() {
  $('catalogue').hidden = false;
  const fields = Object.fromEntries(params);
  search.elements.q.value = fields.q ?? '';
  if (Object.keys(fields).length !== params.size) throw Error('duplicate field', {cause: 400});
  const {items, next_before} = await query('catalogue', fields);
  results.classList.toggle('shelved',!fields.q);
  $('guestLabel').hidden = !!fields.q;
  results.replaceChildren();
  for (const item of items) {
    const entry = text('article', '', 'panel entry');
    const link = text('a', item.title || '无题');
    link.href = linkTo(articlePath(item.article_id));
    link.dir = 'auto';
    if (!fields.q) bindSpine(entry,link,item,$('guestLabel'));
    link.prepend(miniature(item.article_id,'D'));
    entry.append(link, published(item));
    results.append(entry);
  }
  if (!items.length) results.append(text('p', '本页没有匹配的游客文献。'));
  if (next_before) {
    const more = text('a', '继续查找更早的文献 →');
    more.href = linkTo(LIBRARY + '?' + new URLSearchParams({...fields, before: next_before}));
    more.rel = 'next';
    results.append(more);
  }
}

async function article() {
  $('back').hidden = false;
  const article_id = currentArticle();
  const body = await query('article', {article_id});
  const panel = text('article', '', 'panel box parchment');
  const heading = text('h1', `文献 ${article_id}`);
  heading.dir = 'auto';
  const share = text('p', '任何人都能阅读、保存或转发。');
  share.append(copyLink(linkTo(articlePath(article_id))));
  panel.append(heading, share, articleBody(body));
  $('back').append(text('span', '游客可读', 'tag'));
  document.title = heading.textContent + ' · Yonder';
  results.replaceChildren(panel);
}

async function openLibrary() {
  const selected = preferred();
  const api = new URLSearchParams(location.hash.slice(1)).get('api') ?? selected;
  origin = apiOrigin(/^https?:\/\//i.test(api) ? api : `https://${api}`);
  $('libraryOrigin').textContent = origin;
  $('memberLogin').href = HOME + '?' + new URLSearchParams({login: currentArticle() ?? 'library'});
  for (const link of document.querySelectorAll('a[href="./guest.html"]')) link.href = linkTo(LIBRARY);
  // A shared link must not silently contact another server or change the join destination.
  if (origin !== selected && !confirm(`确定从 ${origin} 读取游客文献？`)) {
    results.textContent = '未连接此公会。';
    return;
  }
  results.textContent = '正在读取…';
  return params.has('article') ? article() : catalogue();
}
window.addEventListener('hashchange', () => location.reload());
openLibrary().catch(error => {
  if (error.cause === 404) {
    document.title = '文献不可用 · Yonder';
    results.replaceChildren(text('h1', '文献不可用'), text('p', '请核对地址，或以本公会成员身份登录后重查。'));
  } else {
    results.textContent = error.cause === 400 ? '请核对关键词和翻页参数。' : '未能读取图书馆，请稍后刷新重试。';
  }
});
