// Signed member catalogue, single-article reads and publication.
import {$, avatar, text} from './ui.js';
import {active, api, finish, full, member, run, sessionOrigin, socialButton, write} from './runtime.js';
import {parallel} from './originals.js';
import {LIBRARY, articlePath, currentArticle, libraryURL} from './guild.js';
import {ID_PATTERN} from './api-generated.js';
import {navigate, view} from './account.js';
import {articleContent, copyLink} from './reader.js';
import {articleDiscussion, bindDiscussions, closeDraft, discussionUpdates, listDiscussions, postHit, readDiscussion} from './discussions.js';
import {disclosure, related} from './related.js';
import {showProfile} from './navigation.js';

const reader = $('reader'), form = $('articleForm'), preview = form.querySelector('.citationPreview');
const citationLabels = {none: '未引用文献', published: '来源在架', mixed: '部分来源已撤下', withdrawn: '来源已撤下，无法核对原文'};
const relationLabels = {revision: '修订', response: '回应', citation: '普通引用'};
const missingArticle = '文献不存在或已撤下，请核对本公会的文献 ID 或重新搜索。';

function clearReader() {
  closeDraft();
  reader.replaceChildren();
  reader.hidden = true;
}
$('articleId').oninput = $('discussionId').oninput = event => {
  if (active?.readingArticle && !active.exclusive) finish(active);
  clearReader();
  $(event.target === $('articleId') ? 'discussionId' : 'articleId').value = '';
};

export function removeArticle(id) {
  const selector = `[data-article="${id}"]`;
  for (const card of $('articles').querySelectorAll(selector)) card.remove();
  // A source can appear in several notes. Keep their numbers and independent posts.
  for (const source of reader.querySelectorAll(`.source${selector}`)) {
    delete source.dataset.article;
    source.replaceChildren(text('small', citationLabels.withdrawn));
  }
  for (const work of reader.querySelectorAll(`.later ${selector}`)) work.remove();
  if (reader.querySelector(selector)) clearReader();
  if (preview.querySelector(selector)) clearPreview();
}

function beginRead(article = '', id = '') {
  active.readingArticle = true;
  clearReader();
  $('articleId').value = article;
  $('discussionId').value = id;
}

function show(...nodes) {
  reader.replaceChildren(...nodes);
  reader.hidden = false;
  reader.scrollIntoView();
}

function removePost(id) {
  const selector = `[data-post="${id}"]`;
  $('articles').querySelector(selector)?.remove();
  if (preview.querySelector(selector)) clearPreview();
}

bindDiscussions({beginRead, show, readArticle, readParagraph, removeArticle, removePost, editArticle, pinpoint});

function discussButton(item) {
  const button = socialButton(`讨论 · ${item.discussion_count} 个话题 · ${item.reply_count} 条回复`, () => listDiscussions(item.article_id));
  if (item.last_discussion_at) button.title = `最近讨论 ${new Date(item.last_discussion_at).toLocaleString()}`;
  button.classList.add('discuss');
  return button;
}

function scope(item) {
  return item.guest_readable ? '游客可读' : '仅公会';
}

function guestButton(item) {
  const {article_id, guest_readable} = item;
  const label = guest_readable ? '关闭游客阅读' : '开启游客阅读';
  const button = socialButton(label, () => {
    const warning = guest_readable ? '停止对外提供此文，公会成员仍可阅读。已保存的副本无法收回。' :
      '请确认你有权向任何人公开本篇标题、全文、文献 ID 和发表时间。任何人都能保存或转发，副本无法收回。不会连带公开来源、修订或讨论。';
    if (!confirm(`${label}？文献 ${article_id}\n${warning}`)) return;
    const consent = guest_readable ? {guild_only: true} : {share_with_guests: true};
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
  actions.append(socialButton('阅读全文', () => readArticle(item.article_id)), discussButton(item));
  const title = memberLink(item.title, articlePath(item.article_id), () => readArticle(item.article_id));
  const info = text('div', '', 'bookInfo');
  info.append(byline(item), text('small', citationLabels[item.cite_status]));
  card.append(title, info, text('p', item.excerpt), actions);
  if (item.matched_paragraph) pinpoint(card, actions, item.article_id, item.matched_paragraph);
  return card;
}

function citationLabel(link) {
  const place = link.paragraph ? ` · 第 ${link.paragraph} 段` : '';
  const post = link.cite_post_id ? ` · 发言 ${link.cite_post_id}${link.cite_post_status === 'withdrawn' ? ' 已撤下' : ''}` : '';
  return relationLabels[link.relation] + place + post;
}

async function backlinks(article_id, panel, relation = '', before) {
  const query = {article_id, before};
  if (relation) query.relation = relation;
  const page = await api('article-relations', query);
  if (!page) {
    removeArticle(article_id);
    return missingArticle;
  }
  const filters = text('div', '', 'row');
  for (const [key, label] of Object.entries({'': '全部后文', ...relationLabels})) {
    const button = socialButton(label, () => backlinks(article_id, panel, key));
    button.value = key;
    button.setAttribute('aria-pressed', String(key === relation));
    filters.append(button);
  }
  panel.replaceChildren(text('strong', `直接引用 ${article_id} 的后文`), filters);
  for (const item of page.items) {
    const open = memberLink(item.title, articlePath(item.article_id), () => readArticle(item.article_id));
    const notes = item.citations.map(link => `[${link.number}] ${citationLabel(link)}`);
    const work = text('div', '');
    work.dataset.article = item.article_id;
    work.append(open, text('small', `${item.article_id} · ${notes.join('；')}`));
    panel.append(work);
  }
  if (!page.items.length) panel.append(text('p', '这页没有在架的后文。'));
  if (page.next_before) panel.append(socialButton('更早的后文', () => backlinks(article_id, panel, relation, page.next_before)));
  panel.scrollIntoView();
}

function pinpoint(card, actions, cite_id, paragraph) {
  const panel = text('div', '');
  actions.append(socialButton(`核对第 ${paragraph} 段`, () => readParagraph({cite_id, paragraph}, panel)));
  card.append(panel);
}

async function readParagraph(link, panel) {
  const article_id = link.cite_id;
  panel.replaceChildren();
  const article = await full('article', {article_id, paragraph: link.paragraph});
  if (!article) {
    removeArticle(article_id);
    return missingArticle;
  }
  panel.dataset.article = article_id;
  panel.append(text('small', `${article.title} · ${article_id} · 第 ${article.paragraph} 段`), text('pre', article.body));
  panel.scrollIntoView();
}

function footnote(link) {
  const {cite_id, number, paragraph} = link;
  const note = text('section', '', 'footnote');
  note.append(text('strong', `[${number}] ${relationLabels[link.relation]} · ${cite_id}`));
  if (link.cite_post_status === 'published') {
    const post = socialButton(`[${number}] 查看发言`, () => readDiscussion(link.cite_post_id, true));
    post.classList.add('citedPost');
    note.append(text('small', `发言 ${link.cite_post_id}`), post);
  } else if (link.cite_post_id) {
    removePost(link.cite_post_id);
    note.append(text('small', `发言 ${link.cite_post_id} 已撤下`));
  }
  if (link.cite_status === 'withdrawn') {
    removeArticle(cite_id);
    note.append(text('small', citationLabels.withdrawn));
    return note;
  }
  const source = text('div', '', 'source');
  source.dataset.article = cite_id;
  const open = memberLink(`查看来源 · ${link.source_title}`, articlePath(cite_id), () => readArticle(cite_id));
  const actions = text('div', '', 'row');
  const original = text('div', ''), later = text('div', '', 'later');
  if (paragraph) {
    const check = socialButton(`[${number}] 核对原段 · 第 ${paragraph} 段`, () => readParagraph(link, original));
    check.classList.add('pinpoint');
    actions.append(check);
  }
  actions.append(socialButton('查看修订', () => backlinks(cite_id, later, 'revision')));
  source.append(open, text('small', `作者 ${link.source_author_id}`), actions, original, later);
  note.append(source);
  return note;
}

function draftLink({draft_id, paragraph}) {
  const label = `手稿 ${draft_id}` + (paragraph ? ` · 第 ${paragraph} 段` : '');
  return disclosure(label, async panel => {
    const draft = await full('draft', {draft_id, paragraph: paragraph ?? undefined});
    panel.append(text('small', `作者 ${draft.author_id} · ${draft.written_at}`), text('pre', draft.body));
    if (paragraph) panel.append(draftLink({draft_id}));
    if (draft.parent_draft_id) panel.append(text('small', '续自'), draftLink({draft_id: draft.parent_draft_id}));
    for (const source of draft.citations) panel.append(text('small', '引用'), draftLink(source));
    if (draft.continued) panel.append(related('直接续稿', 'drafts', {parent_draft_id: draft_id}, draftLink, '暂无可见续稿。'));
    if (draft.cited) panel.append(related('引用这一版的手稿', 'drafts', {cited_draft_id: draft_id}, draftLink, '暂无可见引文。'));
    if (draft.has_articles || draft.continued || draft.cited) {
      panel.append(related('沿续写和引用找文献', 'search', {draft_id}, workButton, '暂无可见文献。'));
    }
  });
}

function workButton(item) {
  if (item.draft_id) return draftLink(item);
  return socialButton(`${item.title} · ${item.article_id}`, () => {
    if ($('books').hidden) openLibrary();
    return readArticle(item.article_id);
  });
}

export function workLink(item) {
  const row = text('div', '', 'entry');
  const labels = {...relationLabels, continuation: '续写', draft_source: '取材于'};
  row.append(text('small', `作者 ${item.author_id}`), workButton(item),
    text('small', `${item.relations.map(k => labels[k]).join('、')} · 来源作者 ${item.source_author_id}`),
    workButton({draft_id: item.source_draft_id, article_id: item.source_article_id, title: item.source_title}));
  return row;
}

async function readArticle(article_id) {
  const path = articlePath(article_id);
  navigate(path, catalogueKey);
  beginRead(article_id);
  const item = await full('article', {article_id});
  if (!item) {
    removeArticle(article_id);
    return missingArticle;
  }
  const card = text('article', '', 'panel entry paper');
  document.title = `${item.title} · Yonder`;
  card.append(memberLink('← 返回书目', LIBRARY, () => restoreCatalogue(catalogueKey)));
  const content = articleContent(item);
  content.querySelector('small').replaceWith(byline(item), text('small', `文献 ${article_id}`));
  card.append(content);
  const hit = $('articles').querySelector(`.bookHit[data-article="${article_id}"]`);
  hit?.querySelector('.byline').replaceWith(byline(item));
  hit?.querySelector('.discuss').replaceWith(discussButton(item));
  const actions = text('div', '', 'row bookActions');
  const cite = text('button', '引用并写文献');
  cite.onclick = () => editArticle(article_id);
  actions.append(cite, copyLink(libraryURL(path, sessionOrigin())));
  card.append(text('small', item.guest_readable ? '任何人都能凭链接阅读或保存。' : '复制链接不会开放游客阅读。'));
  const later = text('div', '', 'later');
  const follow = socialButton('查看后文', () => backlinks(article_id, later));
  follow.classList.add('backlinks');
  actions.append(follow);
  if (item.author === member) {
    actions.append(guestButton(item));
    actions.append(socialButton('撤下文献', () => {
      if (!confirm(`撤下文献 ${article_id}？将停止展示和检索，不撤下讨论，不能收回副本或引用。`)) return;
      return write('withdraw-article', {article_id}, async receipt => {
        removeArticle(article_id);
        await findArticles();
        return `文献已撤下。撤下收据 ${receipt.event_id}`;
      });
    }));
  }
  card.append(actions, later);
  for (const link of item.citations) card.append(footnote(link));
  if (item.author !== member) card.append(socialButton('与作者的往来', () => showProfile(item.author, item.author, null, true)));
  for (const source of item.draft_sources) card.append(text('small', '手稿出处'), draftLink(source));
  show(card, articleDiscussion(item));
}
$('findArticle').onsubmit = event => {
  event.preventDefault();
  run(() => readArticle($('articleId').value));
};

function openLibrary() {
  view('books');
  clearReader();
  clearPreview();
  $('articleId').value = $('discussionId').value = '';
  $('findArticles').reset();
  $('articles').replaceChildren();
  $('moreArticles').hidden = true;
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

async function findArticles({scope = 'all', keyword} = {}, before, key = ++sequence) {
  const filters = {scope, keyword};
  const posts = scope === 'posts';
  if (posts && !keyword) return '请输入发言中的关键词，或点「近期讨论」浏览话题。';
  catalogueKey = key;
  catalogues.set(key, {filters, before});
  if (catalogues.size > 64) catalogues.delete(catalogues.keys().next().value);
  navigate(LIBRARY, key);
  openLibrary();
  $('articleKeyword').value = keyword ?? '';
  $('libraryScope').value = scope;
  const query = {before};
  if (keyword) query.keyword = keyword;
  if (scope === 'mine') query.mine = true;
  const page = await api(posts ? 'search-discussions' : 'search', query);
  $('articles').append(...page.items.map(posts ? postHit : articleHit));
  if (!page.items.length) {
    const empty = page.next_before ? '这批发言没有命中，可继续查找。' : '没有更多匹配的发言。';
    $('articles').append(text('p', posts ? empty : '没有符合搜索条件的文献，试试更短的关键词。'));
  }
  $('moreArticles').textContent = posts ? '继续查找更早的发言' : '更多文献';
  $('moreArticles').hidden = !page.next_before;
  $('moreArticles').onclick = () => run(() => findArticles(filters, page.next_before));
  $('findArticles').scrollIntoView({block: 'nearest'});
}
$('library').onclick = () => run(() => findArticles());
$('inboxDiscussions').onclick = () => run(() => {
  openLibrary();
  return discussionUpdates();
});
$('findArticles').onsubmit = event => {
  event.preventDefault();
  run(() => findArticles({scope: $('libraryScope').value, keyword: $('articleKeyword').value.trim()}));
};

const citationPattern = new RegExp(String.raw`^(${ID_PATTERN})(?:\s+([1-9]\d*))?(?:\s+@(${ID_PATTERN}))?$`);
function citations() {
  const links = [];
  for (const line of $('citeId').value.split('\n')) {
    if (!line.trim()) continue;
    const match = citationPattern.exec(line.trim());
    if (!match || (match[2] && !Number.isSafeInteger(Number(match[2])))) {
      throw Error('每行填写文献 ID，可依次加段号（从 1 起）和 @发言ID，以空格分开。');
    }
    const link = {cite_id: match[1]};
    if (match[2]) link.paragraph = Number(match[2]);
    if (match[3]) link.cite_post_id = match[3];
    links.push(link);
  }
  return links;
}

function clearPreview() {
  preview.replaceChildren();
  $('shareArticle').checked = false;
}
$('citeId').oninput = clearPreview;
form.querySelector('.previewCitation').onclick = () => run(async () => {
  clearPreview();
  const input = $('citeId').value;
  const links = citations();
  if (!links.length) return '请先填写完整的 16 位文献 ID。';
  const sources = new Map();
  function source(action, query) {
    const key = JSON.stringify([action, query]);
    if (!sources.has(key)) sources.set(key, {action, query});
    return sources.get(key);
  }
  const rows = links.map(link => ({link,
    work: source('article', {article_id: link.cite_id, paragraph: link.paragraph}),
    post: link.cite_post_id && source('discussion-post', {post_id: link.cite_post_id}),
  }));
  const op = active;
  await parallel([...sources.values()], async entry => {
    op.controller.signal.throwIfAborted();
    entry.value = await full(entry.action, entry.query);
  });
  if (active !== op || form.hidden || $('citeId').value !== input) return;
  for (const [i, {link, work, post}] of rows.entries()) {
    const article = work.value;
    if (!article) {
      removeArticle(link.cite_id);
      return `[${i + 1}] ${missingArticle}`;
    }
    const details = text('details', '');
    details.open = true;
    details.dataset.article = link.cite_id;
    details.append(text('summary', `[${i + 1}] 引用预览 · 作者 ${article.author} · 不会复制到正文`));
    if (link.paragraph) {
      details.append(text('small', `${article.title} · ${link.cite_id} · 第 ${link.paragraph} 段`), text('pre', article.body));
    } else details.append(articleContent(article));
    if (link.cite_post_id) {
      const topic = post.value;
      if (topic.article_id !== link.cite_id) return `[${i + 1}] 发言不属于这篇文献。`;
      if (topic.article_status === 'withdrawn') {
        removeArticle(link.cite_id);
        return `[${i + 1}] ${missingArticle}`;
      }
      if (topic.post.withdrawn) {
        removePost(link.cite_post_id);
        return `[${i + 1}] 发言已撤下。`;
      }
      details.dataset.post = link.cite_post_id;
      details.append(text('small', `发言 ${link.cite_post_id} · ${topic.post.author}`), text('pre', topic.post.body));
    }
    preview.append(details);
  }
});

function editArticle(articleId, post) {
  if (articleId) {
    const citeId = [articleId, post?.paragraph, post && `@${post.post_id}`].filter(Boolean).join(' ');
    const input = $('citeId');
    const lines = input.value.trim().split('\n').filter(Boolean);
    if (!lines.includes(citeId)) lines.push(citeId);
    input.value = lines.join('\n');
  }
  clearPreview();
  form.hidden = false;
  form.scrollIntoView();
  $('articleTitle').focus();
}
$('newArticle').onclick = () => editArticle();
$('closeArticle').onclick = () => {
  clearPreview();
  form.hidden = true;
};
form.oninput = event => {
  if (event.target !== $('shareArticle')) $('shareArticle').checked = false;
};
form.onsubmit = event => {
  event.preventDefault();
  if (form.hidden || !$('shareArticle').checked) return;
  const data = {title: $('articleTitle').value, body: $('articleBody').value, share_with_guild: true};
  clearPreview();
  run(() => {
    const links = citations();
    if (links.length) data.citations = links;
    return write('publish-article', data, async receipt => {
      form.reset();
      form.hidden = true;
      await findArticles({scope: 'mine'});
      return `文献发布收据 ${receipt.article_id}。当前在架文献见下方列表。`;
    });
  });
};
