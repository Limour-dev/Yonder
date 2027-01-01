// Signed member catalogue, single-article reads and publication.
import {$, avatar, editable, text} from './ui.js';
import {miniature} from './miniature.js';
import {bindSpine} from './spine.js';
import {active, api, finish, full, member, proseInput, run, sessionOrigin, socialButton, write} from './runtime.js';
import {LIBRARY, articlePath, currentArticle, libraryURL} from './guild.js';
import {navigate, view} from './account.js';
import {articleContent, copyLink} from './reader.js';
import {doorway, mentions, passages} from './explore.js';
import {draftLink, articleSources} from './drafts.js';
import {ask} from './questions.js';
import {nearby} from './presence.js';
import {watch} from './revisions.js';
import {offerOriginal} from './reuse.js';

const reader = $('reader'), form = $('articleForm');
const missingArticle = '暂时读不到这篇文献，请核对本公会的文献 ID 或重新搜索。';

function clearReader() {
  reader.replaceChildren();
  reader.hidden = true;
}
$('articleId').oninput = () => {
  if (active?.readingArticle && !active.exclusive) finish(active);
  clearReader();
};

function beginRead(article = '') {
  active.readingArticle = true;
  clearReader();
  $('articleId').value = article;
}

function show(...nodes) {
  reader.replaceChildren(...nodes);
  reader.hidden = false;
  reader.scrollIntoView();
}


function scope(item) {
  return item.guest_readable ? '游客可读' : '未对游客开放';
}

function guestButton(item) {
  const {article_id, guest_readable} = item;
  if (guest_readable) return text('small', '已授权游客阅读');
  const label = '开启游客阅读';
  const button = socialButton(label, () => {
    const warning = '请确认你有权向任何人公开本篇标题、全文、文献 ID 和发表时间。此授权不能撤回。不会连带公开来源或修订。';
    if (!confirm(`${label}？文献 ${article_id}\n${warning}`)) return;
    const consent = {share_with_guests: true};
    return write('article-access', {article_id, ...consent}, async receipt => {
      // A retry can return an old receipt after a later change on another device.
      const hit = $('articles').querySelector(`[data-article="${article_id}"] .byline`);
      if (hit) hit.textContent = '阅读范围有变，请重新打开原文核对。';
      const missing = await readArticle(article_id);
      return `阅读范围收据 ${receipt.event_id}。${missing || '以重新查询的原文范围为准。'}`;
    });
  });
  button.classList.add('guestAccess');
  return button;
}

function byline(item) {
  const line = text('div', '', 'byline');
  line.append(avatar(item.author), text('small', item.author), text('small', new Date(item.published_at).toLocaleString()),
    text('span', scope(item), 'tag'));
  return line;
}

function memberLink(label, path, open) {
  const link = text('a', label);
  link.href = libraryURL(path, sessionOrigin());
  link.onclick = event => {
    if (event.button || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    event.preventDefault();
    run(open);
  };
  return link;
}

function articleHit(item) {
  const card = text('article', '', 'panel entry bookHit');
  card.dataset.article = item.article_id;
  const actions = text('div', '', 'row bookActions');
  actions.append(socialButton('阅读全文', () => readArticle(item.article_id)));
  const title = memberLink(item.title || '无题', articlePath(item.article_id), () => readArticle(item.article_id));
  bindSpine(card,title,item,$('spineLabel'));
  title.prepend(miniature(item.article_id,'D'));
  const info = text('div', '', 'bookInfo');
  info.append(byline(item));
  card.append(title, info, text('p', item.excerpt), actions);
  if (item.matched_paragraph) pinpoint(card, actions, item.article_id, item.matched_paragraph);
  return card;
}

function pinpoint(card, actions, article_id, paragraph) {
  const panel = text('div', '');
  actions.append(socialButton(`核对第 ${paragraph} 段`, () => readParagraph({article_id, paragraph}, panel)));
  card.append(panel);
}

async function readParagraph(link, panel) {
  const article_id = link.article_id;
  panel.replaceChildren();
  const article = await full('article', {article_id, paragraph: link.paragraph});
  if (!article) return missingArticle;
  panel.append(text('small', `${article.title || '无题'} · ${article_id} · 第 ${article.paragraph} 段`), text('pre', article.body));
  panel.append(doorway('引用与探索', 'D', article_id, link.paragraph));
  panel.scrollIntoView();
}

function revisionSource(link) {
  const id = link.source_article_id;
  const note = text('section', '', 'revisionSource');
  note.append(text('strong', `修订自 · ${id}`));
  const source = text('div', '', 'source');
  source.append(memberLink(`查看来源 · ${link.source_title || '无题'}`, articlePath(id), () => readArticle(id)),
    text('small', `作者 ${link.source_author_id}`));
  note.append(source);
  return note;
}

async function readArticle(article_id) {
  const path = articlePath(article_id);
  navigate(path, catalogueKey);
  beginRead(article_id);
  const item = await full('article', {article_id});
  if (!item) return missingArticle;
  const card = text('article', '', 'panel entry paper');
  document.title = `${item.title || '无题'} · Yonder`;
  const plate = text('section','','bookplate');
  const back = memberLink('← 返回书目', LIBRARY, () => restoreCatalogue(catalogueKey));
  plate.append(back);
  const content = articleContent(item);
  const line = byline(item);
  line.append(doorway('作者档案', 'U', item.author), nearby(reader, {article_id}, item.title || '无题'));
  content.querySelector('small').remove();
  const ribbon = text('button','藏书票','ribbon');
  ribbon.onclick = () => line.querySelector('.doorway').click();
  plate.append(text('small','✦　星 海 藏 书　·　壹'),miniature(article_id,'D'),line,text('small', `文献 ${article_id}`));
  content.prepend(ribbon);
  content.append(text('small','✦　贰　✦'));
  card.classList.add('parchment');
  card.append(plate,content);
  const hit = $('articles').querySelector(`.bookHit[data-article="${article_id}"]`);
  hit?.querySelector('.byline').replaceWith(byline(item));
  const actions = text('div', '', 'row bookActions');
  const cite = text('button', '引用并写文献');
  cite.onclick = () => editArticle(article_id);
  actions.append(cite, copyLink(libraryURL(path, sessionOrigin())));
  plate.append(text('small', item.guest_readable ? '任何人都能凭链接阅读或保存。' : '复制链接不会开放游客阅读。'));
  const copy = text('button','复制全文');
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(editable(item.body)); copy.textContent = '已复制全文'; }
    catch { copy.textContent = '请选取正文复制'; }
  };
  if (typeof item.body === 'string') actions.append(copy);
  actions.append(mentions('D', article_id), await watch(article_id));
  if (item.via_space_id) actions.append(text('small', `凭进入 S${item.via_space_id} 阅读`));
  if (item.via_object_id) actions.append(text('small', `凭持有 O${item.via_object_id} 阅读`));
  if (item.personal) actions.append(text('small', '向你本人开放'));
  if (item.author === member) actions.append(guestButton(item), socialButton('增加阅读入口', () => {
    const ref = prompt('世界，或 O / S / U 加本公会完整编号');
    if (!ref) return;
    const data = opening(ref);
    if (confirm(`向 ${ref} 开放本篇？O 凭直接持有，S 凭进入，U 仅本人，世界为全会。不能撤回。`))
      return write('article-access', {article_id:item.article_id, ...data}, async () => '已增加阅读入口。');
  }));
  offerOriginal(actions, 'article', item);
  plate.append(actions);
  card.append(passages(item));
  const close = text('button','合上书本');
  close.onclick = () => back.click();
  card.append(close);
  if (item.roles) card.append(text('small', item.roles.map(r => `${r.name}:${r.kind}`).join(' · ')));
  for (const link of item.relations) card.append(revisionSource(link));
  for (const source of item.draft_sources) card.append(text('small', '手稿出处'), draftLink(source));
  show(card);
  bookmark = {article_id,top:$('books').scrollTop};
}
$('findArticle').onsubmit = event => {
  event.preventDefault();
  run(() => readArticle($('articleId').value));
};

function openLibrary() {
  view('books');
  clearReader();
  $('articleId').value = '';
  $('findArticles').reset();
  $('articles').replaceChildren();
  $('moreArticles').hidden = true;
  $('articleQuestion').replaceChildren();
}

let bookmark;
$('books').addEventListener('scroll', () => {
  if (bookmark && !$('books').hidden && !reader.hidden && form.hidden && $('draftForm').hidden) bookmark.top = $('books').scrollTop;
});
export async function resume() {
  if (!bookmark) return browse(false);
  const {article_id,top} = bookmark;
  openLibrary();
  const message = await readArticle(article_id);
  if (!message) $('books').scrollTop = top;
  return message;
}
export function writing() {
  openLibrary();
  $('newDraft').click();
}
function arrange(index) {
  $('books').classList.toggle('shelved',!index);
  $('arrange').textContent = index ? '书架' : '目录柜';
  $('spineLabel').textContent = '轻触书脊，查看书名与作者';
}
$('arrange').onclick = () => {
  const index = $('books').classList.contains('shelved');
  arrange(index);
  const page = catalogues.get(catalogueKey);
  if (page) page.filters.index = index;
  if (index) $('articleKeyword').focus();
};
export function browse(index) {
  return findArticles({index});
}
// Keep just query positions in this document. Going back always rechecks the server.
const catalogues = new Map();
let catalogueKey = null, sequence = 0;

function restoreCatalogue(key) {
  const {filters, before} = catalogues.get(key) ?? {};
  return findArticles(filters, before, key);
}

export function restoreLibrary() {
  catalogueKey = history.state;
  const id = currentArticle();
  if (!id) return restoreCatalogue(catalogueKey);
  openLibrary();
  return readArticle(id);
}

function opening(ref) {
  if (ref === '世界') return {share_with_guild:true};
  const match = /^([OSU])([0-7][0-9a-f]{15})$/.exec(ref);
  if (!match) throw Error('请填写世界，或 O / S / U 加本公会完整编号。');
  const field = {O:'object_id', S:'space_id', U:'member_id'}[match[1]];
  return {[field]:match[2]};
}

async function findArticles({scope = 'all', keyword, index = true, route = ''} = {}, before, key = ++sequence) {
  const filters = {scope, keyword, index, route};
  $('articleRoute').value = route;
  arrange(index);
  catalogueKey = key;
  catalogues.set(key, {filters, before});
  if (catalogues.size > 64) catalogues.delete(catalogues.keys().next().value);
  navigate(LIBRARY, key);
  openLibrary();
  $('articleKeyword').value = keyword ?? '';
  $('libraryScope').value = scope;
  const query = {before};
  if (keyword) query.keyword = proseInput(keyword);
  if (scope === 'mine') query.mine = true;
  if (route) Object.assign(query, opening(route));
  const page = await api('search', query);
  $('articleQuestion').replaceChildren(ask('search', query));
  $('articles').append(...page.items.map(articleHit));
  if (!page.items.length) $('articles').append(text('p', '没有符合搜索条件的文献，试试更短的关键词。'));
  $('moreArticles').textContent = '更多文献';
  $('moreArticles').hidden = !page.next_before;
  $('moreArticles').onclick = () => run(() => findArticles(filters, page.next_before));
  $('books').scrollTop = 0;
}
$('library').onclick = () => run(() => findArticles());
$('findArticles').onsubmit = event => {
  event.preventDefault();
  run(() => findArticles({scope: $('libraryScope').value, route:$('articleRoute').value.trim(), keyword: $('articleKeyword').value.trim()}));
};

function editArticle(articleId) {
  if (articleId) {
    const input = $('articleBody');
    const ref = `⟬D${articleId}⟭`;
    input.setRangeText(ref, input.selectionEnd, input.selectionEnd, 'end');
  }
  $('shareArticle').checked = false;
  form.hidden = false;
  form.scrollIntoView();
  $('articleTitle').focus();
}
$('newArticle').onclick = () => editArticle();
$('closeArticle').onclick = () => {
  form.hidden = true;
};
form.oninput = event => {
  if (event.target !== $('shareArticle')) $('shareArticle').checked = false;
};
form.onsubmit = event => {
  event.preventDefault();
  if (form.hidden || !$('shareArticle').checked) return;
  run(() => {
    const data = {...opening($('openTo').value.trim()), title:$('articleTitle').value || undefined, body: proseInput($('articleBody').value)};
    if (articleSources.size) data.draft_sources = [...articleSources.values()];
    return write('publish-article', data, async receipt => {
      form.reset();
      articleSources.clear();
      $('articleSources').replaceChildren();
      form.hidden = true;
      await findArticles({scope: 'mine'});
      return `文献发布收据 ${receipt.article_id}。`;
    });
  });
};
