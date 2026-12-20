// Articles, citation previews, questions and answers.
import {$, text} from './ui.js';
import {active, api, finish, forgetArticle, hold, member, pageRead, run, socialButton, write} from './runtime.js';
import {view} from './account.js';
import {workEntry} from './cards.js';
import {bindDiscussions, closeDraft, draftButton, discussionUpdates, linksButton, listDiscussions, readDiscussion, watchArticle} from './discussions.js';

export {showAnswerDraft};

const citationLabels = {none: '未引用文献', published: '来源在架', withdrawn: '来源已撤下，无法核对原文'};
const relationLabels = {revision: '修订', response: '回应', citation: '普通引用'};
const missingArticle = '文献不存在或已撤下，请核对本公会的文献 ID 或重新搜索。';

// Only explicit HTTP(S) links are interactive. Never interpret member text as HTML or load images.
const inlineTokens = new RegExp([
  /\\(?<escaped>[\\`*_~[\]])/,
  /`(?<code>[^`]+)`/,
  /(?<!!)\[(?<label>[^\]]+)\]\((?<url>https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/,
  /(?<!\w)(?<under>_{1,2})(?!\s).+?(?<!\s)\k<under>(?!\w)/,
  /(?<mark>\*{1,2}|~~)(?!\s).+?(?<!\s)\k<mark>(?!\*)/,
].map(pattern => pattern.source).join('|'), 'gi');
const maxNesting = 8;

function articleInline(parent, source, depth = 0) {
  if (depth >= maxNesting) return parent.append(source);
  let start = 0;
  for (const match of source.matchAll(inlineTokens)) {
    const raw = match[0];
    const {escaped, code, label, url, under, mark} = match.groups;
    parent.append(source.slice(start, match.index));
    start = match.index + raw.length;
    if (escaped) parent.append(escaped);
    else if (code) parent.append(text('code', code));
    else if (url) {
      const link = text('a', label);
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      parent.append(link);
    } else {
      const width = (under || mark).length;
      const span = text(mark === '~~' ? 'del' : width === 2 ? 'strong' : 'em', '');
      articleInline(span, raw.slice(width, -width), depth + 1);
      parent.append(span);
    }
  }
  parent.append(source.slice(start));
}

function tableCells(line) {
  return line.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
}

function tableRow(section, line, tag) {
  const row = section.insertRow();
  for (const cell of tableCells(line)) {
    const element = text(tag, '');
    articleInline(element, cell);
    row.append(element);
  }
}

const bullet = /^ *(?:[-+*]|(\d{1,9})[.)])\s+/;
function articleList(parent, lines, index, depth) {
  const first = bullet.exec(lines[index]);
  const list = text(first[1] ? 'ol' : 'ul', '');
  if (first[1]) list.start = Number(first[1]);
  let marker = first;
  while (marker && Boolean(marker[1]) === Boolean(first[1])) {
    const li = text('li', '');
    const indent = ' '.repeat(marker[0].length);
    const rows = [lines[index++].slice(indent.length)];
    while (lines[index]?.startsWith(indent)) rows.push(lines[index++].slice(indent.length));
    articleBlocks(li, rows, depth + 1);
    list.append(li);
    marker = bullet.exec(lines[index] || '');
  }
  parent.append(list);
  return index;
}

function articleBlocks(parent, lines, depth = 0) {
  if (depth >= maxNesting) return parent.append(text('pre', lines.join('\n')));
  let paragraph;
  for (let i = 0; i < lines.length;) {
    const line = lines[i++];
    const fence = /^ {0,3}(`{3,}|~{3,})/.exec(line);
    const heading = /^ {0,3}(#{1,6})\s+(.+)/.exec(line);
    if (!line.trim()) {
      paragraph = null;
      continue;
    }
    if (fence) {
      const end = new RegExp(`^ {0,3}${fence[1][0]}{${fence[1].length},}\\s*$`);
      const start = i;
      while (i < lines.length && !end.test(lines[i])) i++;
      const pre = text('pre', '');
      pre.append(text('code', lines.slice(start, i).join('\n')));
      parent.append(pre);
      i++;
    } else if (heading) {
      const title = text(`h${heading[1].length}`, '');
      articleInline(title, heading[2]);
      parent.append(title);
    } else if (/^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      parent.append(text('hr', ''));
    } else if (/^ {0,3}>/.test(line)) {
      const quote = text('blockquote', '');
      const start = i - 1;
      while (i < lines.length && /^ {0,3}>/.test(lines[i])) i++;
      articleBlocks(quote, lines.slice(start, i).map(row => row.replace(/^ {0,3}> ?/, '')), depth + 1);
      parent.append(quote);
    } else if (bullet.test(line)) {
      i = articleList(parent, lines, i - 1, depth);
    } else if (line.includes('|') && lines[i]?.includes('|') && tableCells(lines[i]).every(cell => /^:?-+:?$/.test(cell))) {
      const table = text('table', '');
      tableRow(table.createTHead(), line, 'th');
      const body = table.createTBody();
      i++;
      while (lines[i]?.includes('|')) tableRow(body, lines[i++], 'td');
      parent.append(table);
    } else {
      if (!paragraph) {
        paragraph = text('p', '');
        parent.append(paragraph);
      } else paragraph.append('\n');
      articleInline(paragraph, line);
      continue;
    }
    paragraph = null;
  }
}

function articleBody(source) {
  const body = text('div', '', 'articleBody');
  articleBlocks(body, source.split(/\r\n?|\n/));
  return body;
}

function appendPostSource(card, item) {
  if (!item.cite_post_id) return;
  const label = `来源发言 ${item.cite_post_id}`;
  card.append(item.cite_post_status === 'published'
    ? socialButton(label, () => readDiscussion(item.cite_post_id, true))
    : text('small', `${label} 已撤下`));
}

function appendCitation(card, item, actions) {
  const relation = relationLabels[item.relation] || '引用';
  const label = status => citationLabels[status] + (item.cite_id ? ` · ${relation} ${item.cite_id}` : '');
  const status = text('small', label(item.cite_status));
  card.append(status);
  if (item.cite_status !== 'published') return;

  // The library opens a full article; keep other sources inline, one explicit read per hop.
  const source = text('button', '查看来源', 'quiet');
  source.type = 'button';
  const content = text('div', '');
  (actions || card).append(source);
  if (!actions) card.append(content);
  source.onclick = () => run(async () => {
    content.replaceChildren();
    if (actions) active.readingArticle = true;
    const article = await api('article', {article_id: item.cite_id});
    if (!article) {
      if (actions) removeArticle(item.cite_id);
      status.textContent = label('withdrawn');
      source.remove();
      return citationLabels.withdrawn;
    }
    if (actions) return showArticle(article);
    appendSource(content, article);
  });
}

function appendSource(content, article) {
  content.dataset.article = article.article_id;
  content.append(text('strong', article.title), text('small', `文献 ${article.article_id} · 作者 ${article.author}`),
    articleBody(article.body));
  appendCitation(content, article);
}

function showCitationPreview(preview, article) {
  const details = text('details', '');
  details.open = true;
  details.append(text('summary', '引用预览 · 仅供核对，不会复制到正文'));
  appendSource(details, article);
  preview.replaceChildren(details);
}

function bindCitationPreview(input, consent) {
  const form = input.form;
  const preview = form.querySelector('.citationPreview');
  const clear = () => preview.replaceChildren();
  input.oninput = form.onreset = clear;
  form.addEventListener('submit', clear);
  form.querySelector('.previewCitation').onclick = () => run(async () => {
    clear();
    consent.checked = false;
    if (!input.value || !input.validity.valid) return '请先填写完整的 16 位文献 ID。';
    const article_id = input.value;
    const article = await api('article', {article_id});
    if (input.value !== article_id) return;
    if (!article) {
      removeArticle(article_id);
      return missingArticle;
    }
    showCitationPreview(preview, article);
  });
  return clear;
}

const clearArticlePreview = bindCitationPreview($('citeId'), $('shareArticle'));
const clearAnswerPreview = bindCitationPreview($('answerCite'), $('shareAnswer'));

function articleCard(item, open) {
  const card = text('article', '', 'panel entry');
  card.dataset.article = item.article_id;
  const discuss = text('button', '查看讨论', 'quiet discuss');
  discuss.onclick = () => run(() => listDiscussions(item.article_id));
  card.append(text('strong', item.title), text('small', `作者 ${item.author} · ${new Date(item.published_at).toLocaleString()}`));
  if (!open || open === readArticle) {
    const last = item.last_discussion_at ? ` · 最近讨论 ${new Date(item.last_discussion_at).toLocaleString()}` : '';
    card.append(text('small', `${item.discussion_count} 个话题 · ${item.reply_count} 条回复${last}`));
  }
  if (open) {
    const read = text('button', '阅读全文', 'quiet');
    read.onclick = () => run(() => open(item.article_id));
    const actions = text('div', '', 'row');
    actions.append(read);
    if (open === readArticle) actions.append(discuss, relationsButton(item.article_id));
    card.append(text('small', citationLabels[item.cite_status]), text('p', item.excerpt), actions);
    return card;
  }
  const actions = text('div', '', 'row');
  const cite = text('button', '引用并写文献');
  cite.onclick = () => editArticle(item.article_id);
  const relation = item.author === member ? 'revision' : 'response';
  const publish = text('button', relation === 'revision' ? '另发修订' : '另写回应', 'quiet');
  publish.onclick = () => editArticle(item.article_id, relation);
  actions.append(cite, publish, discuss, relationsButton(item.article_id), watchArticle(item.article_id));
  card.append(text('small', `文献 ${item.article_id}`));
  if (item.paragraph) {
    // A source block may start inside a Markdown fence. Never reinterpret it in isolation.
    card.append(text('strong', `仅第 ${item.paragraph} 段 · 原始文本`), text('pre', item.body));
    actions.append(socialButton('返回全文', () => readArticle(item.article_id)),
      draftButton(item.article_id, null, item.paragraph));
  } else card.append(articleBody(item.body));
  appendCitation(card, item, actions);
  appendPostSource(card, item);
  if (item.author === member) {
    const withdraw = text('button', '撤下文献', 'quiet');
    withdraw.onclick = () => {
      if (!confirm(`撤下文献 ${item.article_id}？将停止展示和检索，不撤下讨论，不能收回副本或引用。`)) return;
      run(() => write('withdraw-article', {article_id: item.article_id}, async receipt => {
        clearArticlePreview();
        clearReader($('reader'));
        $('articles').replaceChildren();
        await findArticles();
        return `文献已撤下。撤下收据 ${receipt.event_id}`;
      }));
    };
    actions.append(withdraw);
  }
  card.append(actions);
  card.append(paragraphPicker(item));
  return card;
}

function clearReader(reader, keepDiscussionId = false) {
  if (reader === $('reader')) {
    closeDraft();
    if (!keepDiscussionId) $('discussionId').value = '';
  }
  reader.replaceChildren();
  reader.hidden = true;
}
$('articleId').oninput = $('discussionId').oninput = event => {
  if (active?.readingArticle && !active.exclusive) finish(active);
  const editingDiscussion = event.target === $('discussionId');
  clearReader($('reader'), editingDiscussion);
  if (editingDiscussion) $('articleId').value = '';
};

export function removeArticle(id, postId) {
  forgetArticle(id);
  const selector = `[data-article="${id}"]`;
  $('articles').querySelector(selector)?.remove();
  if (postId || $('reader').querySelector(selector)) clearReader($('reader'));
  if ($('articleForm').querySelector(selector)) clearArticlePreview();
}

function beginRead(article = '', id = '') {
  active.readingArticle = true;
  clearReader($('reader'));
  $('articleId').value = article;
  $('discussionId').value = id;
}

function show(...nodes) {
  $('reader').replaceChildren(...nodes);
  $('reader').hidden = false;
  $('reader').scrollIntoView();
}

bindDiscussions({beginRead, show, readArticle, articleBody, removeArticle, relationsButton, fromPost});

function paragraphPicker({article_id, paragraph_count, paragraph}) {
  const form = text('form', '', 'row');
  const label = text('label', `按空行分隔，共 ${paragraph_count} 段。查看第`);
  const input = document.createElement('input');
  Object.assign(input, {type: 'number', id: 'paragraphNumber', min: 1, max: paragraph_count, required: true, value: paragraph || 1});
  label.append(input);
  form.append(label, text('button', '定位原段', 'quiet'));
  form.onsubmit = event => {
    event.preventDefault();
    run(() => readArticle(article_id, input.valueAsNumber));
  };
  return form;
}

async function readArticle(article_id, paragraph) {
  beginRead(article_id);
  const article = await api('article', paragraph ? {article_id, paragraph} : {article_id});
  if (!article) {
    removeArticle(article_id);
    return missingArticle;
  }
  showArticle(article);
}
$('findArticle').onsubmit = event => {
  event.preventDefault();
  run(() => readArticle($('articleId').value));
};

function showArticle(item) {
  clearReader($('reader'));
  $('articleId').value = item.article_id;
  if (item.cite_status === 'withdrawn') removeArticle(item.cite_id);
  show(articleCard(item));
}

function relationsButton(article_id) {
  return socialButton('引用关系', () => articleRelations(article_id));
}

async function articleRelations(article_id, before = 0) {
  beginRead(article_id);
  const page = await api('article-relations', {article_id, before});
  if (!page) {
    removeArticle(article_id);
    return missingArticle;
  }
  const header = text('div', '', 'row');
  header.dataset.article = article_id;
  header.append(text('strong', `文献 ${article_id} · 作者 ${page.author}`),
    socialButton('阅读全文', () => readArticle(article_id)),
    socialButton('查看讨论', () => listDiscussions(article_id)),
    linksButton(article_id),
    socialButton('刷新至首页', () => articleRelations(article_id)));
  const source = text('div', '', 'panel entry');
  source.append(text('strong', '直接来源'));
  if (page.cite_id) {
    source.dataset.article = page.cite_id;
    source.append(text('small', `${relationLabels[page.relation]} ${page.cite_id} · ${citationLabels[page.cite_status]}`));
    if (page.cite_status === 'withdrawn') removeArticle(page.cite_id);
    else source.append(text('strong', page.source_title), text('small', `作者 ${page.source_author_id}`),
      socialButton('查看来源', () => readArticle(page.cite_id)));
  } else source.append(text('small', citationLabels.none));
  appendPostSource(source, page);
  const list = text('div', '', 'stack');
  list.append(text('strong', '反向引用 · 仅列直接引用本文的在架文献'));
  for (const item of page.items) {
    const card = text('article', '', 'panel entry');
    card.dataset.article = item.article_id;
    card.append(text('strong', `${relationLabels[item.relation]} · ${item.title}`),
      text('small', `文献 ${item.article_id} · 作者 ${item.author} · ${new Date(item.published_at).toLocaleString()}`),
      socialButton('查看后文', () => readArticle(item.article_id)));
    appendPostSource(card, item);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', before ? '没有更多反向引用。' : '暂无反向引用。'));
  if (page.next_before) list.append(socialButton('下一页反向引用', () => articleRelations(article_id, page.next_before)));
  show(header, source, list);
}

async function revisionUpdates(before = 0) {
  beginRead();
  const page = await api('revision-updates', {before});
  const header = text('div', '', 'row');
  header.append(text('strong', '修订未读 · 按新文献编号倒序'), socialButton('刷新至首页', () => revisionUpdates()));
  const list = text('div', '', 'stack');
  for (const {revision_id, author, published_at, cite_id, cite_status} of page.items) {
    if (cite_status === 'withdrawn') removeArticle(cite_id);
    const card = text('article', '', 'panel entry');
    const actions = text('div', '', 'row');
    actions.append(socialButton('查看修订', () => readArticle(revision_id)), relationsButton(revision_id),
      socialButton('确认这一篇', () => {
        if (!confirm(`确认已读修订 ${revision_id}？仅确认这一篇，在所有设备上生效。`)) return;
        return write('mark-revision', {revision_id}, () => revisionUpdates(before));
      }));
    card.append(text('strong', `修订 ${revision_id}`), text('small', `作者 ${author} · ${new Date(published_at).toLocaleString()}`),
      text('small', `原文 ${cite_id} · ${citationLabels[cite_status]}`), actions);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', before ? '没有更多未读修订。' : '暂无修订未读。'));
  if (page.next_before) list.append(socialButton('下一页修订', () => revisionUpdates(page.next_before)));
  show(header, text('p', '阅读不标已读。核对后回到「修订未读」，按新文献 ID 逐篇确认。'), list);
}

function appendArticleHits(list, items, open) {
  list.append(...items.map(item => articleCard(item, open)));
  if (!list.childElementCount) list.append(text('p', '没有符合搜索条件的文献，试试更短的关键词。'));
}

async function findArticles(filters = {}, before = 0) {
  if (!before) {
    view('books');
    clearReader($('reader'));
    $('articleId').value = '';
    $('articleKeyword').value = filters.keyword ?? '';
    $('myArticles').checked = Boolean(filters.mine);
  }
  return pageRead('search', {...filters, before}, (page, stale) => {
    if (!before) $('articles').replaceChildren();
    $('moreArticles').hidden = stale || !page.next_before;
    if (!page) return;
    appendArticleHits($('articles'), page.items, readArticle);
    $('moreArticles').onclick = () => run(() => findArticles(filters, page.next_before));
  });
}
$('library').onclick = () => run(() => findArticles());
$('revisionUpdates').onclick = () => run(() => revisionUpdates());
function openUpdates(load) {
  view('books');
  $('findArticles').reset();
  $('articles').replaceChildren();
  $('moreArticles').hidden = true;
  return load();
}
$('inboxDiscussions').onclick = () => run(() => openUpdates(discussionUpdates));
$('inboxRevisions').onclick = () => run(() => openUpdates(revisionUpdates));
$('findArticles').onsubmit = event => {
  event.preventDefault();
  const filters = {};
  const keyword = $('articleKeyword').value.trim();
  if (keyword) filters.keyword = keyword;
  if ($('myArticles').checked) filters.mine = true;
  run(() => findArticles(filters));
};

function setCitation(input, id) {
  if (input.value && input.value !== id && !confirm('替换草稿中的引用文献？')) return false;
  input.value = id;
  return true;
}

async function fromPost(article_id, post_id) {
  active.readingArticle = true;
  hold('articleForm');
  const draft = await api('article-draft', {post_id});
  if (!draft) {
    removeArticle(article_id, post_id);
    return '来源发言或原文已撤下，未更改文献草稿。';
  }
  $('articleForm').inert = false;
  editArticle(draft.cite_id, '', draft.cite_post_id);
}

function linkPost(id) {
  $('articlePostId').value = id;
  $('articlePostSource').hidden = !id;
  $('citeId').readOnly = Boolean(id);
}
$('unlinkPost').onclick = () => {
  linkPost('');
  clearArticlePreview();
  $('shareArticle').checked = false;
};
$('articleForm').addEventListener('reset', () => linkPost(''));

function editArticle(citeId, relation = '', postId = '') {
  if (citeId) {
    const oldPost = $('articlePostId').value;
    if (oldPost && oldPost !== postId) {
      if (!confirm('替换草稿中的文献和发言关联？')) return;
      $('citeId').value = citeId;
    } else if (!setCitation($('citeId'), citeId)) return;
    linkPost(postId);
    $('articleRelation').value = relation;
  }
  $('citeId').required = Boolean($('articleRelation').value);
  clearArticlePreview();
  $('shareArticle').checked = false;
  $('articleForm').hidden = false;
  $('articleForm').scrollIntoView();
  $('articleTitle').focus();
}
$('newArticle').onclick = () => editArticle();
$('writeLesson').onclick = () => run(async () => {
  await findArticles();
  editArticle();
  return '未带入委托内容。请核对已有草稿和引用，只写有权公开的经验。';
});
$('closeArticle').onclick = () => { $('articleForm').hidden = true; };
$('articleForm').oninput = event => {
  if (event.target === $('articleRelation')) $('citeId').required = Boolean(event.target.value);
  if (event.target !== $('shareArticle')) $('shareArticle').checked = false;
};
$('articleForm').onsubmit = event => {
  event.preventDefault();
  const data = {title: $('articleTitle').value, body: $('articleBody').value, share_with_guild: $('shareArticle').checked};
  if ($('citeId').value) data.cite_id = $('citeId').value;
  if ($('articlePostId').value) data.cite_post_id = $('articlePostId').value;
  if ($('articleRelation').value) data.relation = $('articleRelation').value;
  $('shareArticle').checked = false;
  run(() => write('publish-article', data, async receipt => {
    $('articleForm').reset();
    $('articleForm').hidden = true;
    await findArticles({mine: true});
    return `文献发布收据 ${receipt.article_id}。当前在架文献见下方列表。`;
  }));
};

function questionCard(item, keyword) {
  const card = workEntry(item);
  const status = item.chosen_id ? '已采纳' : item.answer_count ? '待采纳' : '还没人答';
  const open = text('button', '查看问答', 'quiet');
  open.onclick = () => run(() => readQuestion(item.question_id));
  card.append(text('small', `${status} · ${item.answer_count} 个回答 · 提问者 ${item.author} · ${new Date(item.asked_at).toLocaleString()}`));
  if (item.matched_answer_id) {
    const label = item.matched_answer_id === item.chosen_id ? '已采纳的回答' : '未采纳的回答';
    const matches = text('button', '只看匹配回答');
    matches.onclick = () => run(() => readQuestion(item.question_id, keyword));
    card.append(text('small', `${label}摘录 · ${citationLabels[item.matched_cite_status]}`), text('pre', item.excerpt), matches);
    const exact = text('button', '查看摘录原文', 'quiet');
    exact.onclick = () => run(() => readAnswer(item.matched_answer_id));
    card.append(exact);
  } else if (item.excerpt) {
    card.append(text('pre', item.excerpt));
  }
  card.append(open);
  return card;
}

async function findQuestions(filter = '', keyword = '', before = 0) {
  const data = {before};
  if (filter) data[filter] = true;
  if (keyword) data.keyword = keyword;
  if (!before) {
    view('qa');
    $('questionDetail').hidden = true;
    $('questionList').hidden = false;
    $('questionFilter').value = filter;
    $('questionKeyword').value = keyword;
  }
  return pageRead('questions', data, (page, stale) => {
    if (!before) $('questionItems').replaceChildren();
    $('moreQuestions').hidden = stale || !page.next_before;
    if (!page) return;
    $('questionItems').append(...page.items.map(item => questionCard(item, keyword)));
    if (!$('questionItems').childElementCount) $('questionItems').append(text('p', '没有符合条件的问题。换个范围，或点「提问」请教同伴。'));
    $('moreQuestions').onclick = () => run(() => findQuestions(filter, keyword, page.next_before));
  });
}
$('questions').onclick = () => run(() => findQuestions());
$('pendingQuestions').onclick = () => run(() => findQuestions('pending'));
$('unansweredQuestions').onclick = () => run(() => findQuestions('unanswered'));
$('searchQuestions').onclick = () => run(() => findQuestions('', $('articleKeyword').value.trim()));
function searchQuestions() {
  run(() => findQuestions($('questionFilter').value, $('questionKeyword').value.trim()));
}
$('backQuestions').onclick = searchQuestions;
$('findQuestions').onsubmit = event => {
  event.preventDefault();
  searchQuestions();
};
$('findAnswer').onsubmit = event => {
  event.preventDefault();
  run(() => readAnswer($('answerId').value));
};

// The picker has its own form: Enter searches without validating or submitting the answer.
function resetCitationPicker() {
  $('citationPicker').hidden = true;
  $('findCitations').reset();
  clearReader($('citationReader'));
  $('citationHits').replaceChildren();
  $('moreCitations').hidden = true;
  $('moreCitations').textContent = '更多文献';
  $('moreCitations').onclick = null;
}

function showAnswerDraft(closed) {
  resetCitationPicker();
  clearAnswerPreview();
  $('shareAnswer').checked = false;
  $('answerForm').hidden = closed;
  const body = $('answerBody').value, cite = $('answerCite').value;
  $('closedDraft').hidden = !closed || !(body || cite);
  $('closedBody').textContent = closed ? body : '';
  $('closedCite').textContent = closed && cite ? `引用 ${cite}` : '';
}

$('pickCitation').onclick = () => {
  $('shareAnswer').checked = false;
  $('answerForm').hidden = true;
  $('citationPicker').hidden = false;
  $('citationKeyword').focus();
};
$('cancelCitation').onclick = () => {
  if (active && !active.exclusive) finish(active);
  showAnswerDraft(false);
  $('answerForm').scrollIntoView();
};

async function readCandidate(article_id) {
  clearReader($('citationReader'));
  const article = await api('article', {article_id});
  if (!article) return missingArticle;
  const reader = $('citationReader');
  const use = text('button', '引用这篇文献并返回草稿');
  use.onclick = () => run(async () => {
    const current = await api('article', {article_id});
    if (!current) {
      clearReader($('citationReader'));
      return missingArticle;
    }
    if (!setCitation($('answerCite'), article_id)) return;
    showAnswerDraft(false);
    showCitationPreview($('answerForm').querySelector('.citationPreview'), current);
    $('answerForm').scrollIntoView();
  });
  appendSource(reader, article);
  reader.prepend(use);
  reader.hidden = false;
  reader.scrollIntoView();
}

async function findCitations(keyword, before = 0) {
  const page = await api('search', keyword ? {keyword, before} : {before});
  if (!before) {
    clearReader($('citationReader'));
    $('citationHits').replaceChildren();
  }
  appendArticleHits($('citationHits'), page.items, readCandidate);
  $('moreCitations').textContent = keyword ? `更多匹配「${keyword}」的文献` : '更多文献';
  $('moreCitations').hidden = !page.next_before;
  $('moreCitations').onclick = () => run(() => findCitations(keyword, page.next_before));
}
$('findCitations').onsubmit = event => {
  event.preventDefault();
  run(() => findCitations($('citationKeyword').value.trim()));
};

function answerCard(item, question) {
  const chosen = question.chosen_id === item.answer_id;
  const card = text('article', '', chosen ? 'panel entry chosen' : 'panel entry');
  card.append(text('strong', chosen ? '提问者已采纳' : '回答'), text('small', `${item.author} · ${new Date(item.answered_at).toLocaleString()}`),
    text('pre', item.body), text('small', `回答 ${item.answer_id}`));
  appendCitation(card, item);
  if (!question.chosen_id && question.author === member) {
    const choose = text('button', '采纳此回答');
    choose.onclick = () => {
      if (!confirm(`采纳后不能改选或新增回答，不涉及付款。\n问题 ${question.question_id}\n回答 ${item.answer_id}`)) return;
      run(() => write('choose-answer', {question_id: question.question_id, answer_id: item.answer_id}, async receipt => {
        await readQuestion(receipt.question_id);
        return `已采纳。收据 ${receipt.event_id}`;
      }));
    };
    card.append(choose);
  }
  return card;
}

async function readAnswer(answer_id) {
  hold('questionDetail', 'askForm');
  showQuestion(await api('read-answer', {answer_id}));
}
async function readQuestion(question_id, keyword = '', before = 0, previousChoice = null) {
  const data = {question_id, before};
  if (keyword) data.keyword = keyword;
  if (!before) hold('questionDetail', 'askForm');
  const question = await api('question', data);
  // If another client closed the question between pages, replace stale action buttons too.
  if (before && previousChoice !== question.chosen_id) return readQuestion(question_id, keyword);
  showQuestion(question, keyword, before);
}

function showQuestion(question, keyword = '', before = 0) {
  const {question_id, answer} = question;
  const form = $('answerForm');
  if (!before) {
    if (form.dataset.question !== question_id) {
      if (($('answerBody').value || $('answerCite').value) && !confirm('切换问题会丢弃上一个回答草稿，继续？')) return;
      form.reset();
      form.dataset.question = question_id;
    }
    view('qa');
    $('questionList').hidden = $('askForm').hidden = true;
    $('questionDetail').hidden = false;
    const post = workEntry(question);
    post.append(text('small', `提问者 ${question.author} · ${new Date(question.asked_at).toLocaleString()}`),
      text('small', `问题 ${question_id}`), text('pre', question.body));
    if (answer || keyword) {
      const all = text('button', '查看全部回答', 'quiet');
      all.onclick = () => run(() => readQuestion(question_id));
      let note;
      if (answer) {
        note = '只显示指定的回答。';
        if (!question.chosen_id) note += '提问者尚未采纳。';
        else if (answer.answer_id !== question.chosen_id) note += '提问者已采纳另一条回答。';
      } else {
        note = `只显示包含「${keyword}」的回答。`;
        if (question.chosen_id && !question.chosen) note += '已采纳的回答不含此关键词。';
      }
      post.append(text('small', note), all);
    }
    $('questionPost').replaceChildren(post);
    $('answers').replaceChildren();
    if (question.chosen) $('answers').append(answerCard(question.chosen, question));
    showAnswerDraft(Boolean(question.chosen_id) || question.author === member);
    $('refreshQuestion').onclick = () => run(() => answer ? readAnswer(answer.answer_id) : readQuestion(question_id, keyword));
    $('questionDetail').scrollIntoView();
  }
  const replies = answer ? [answer] : question.items;
  $('answers').append(...replies.map(item => answerCard(item, question)));
  if (!$('answers').childElementCount) $('answers').append(text('p', keyword ? '没有匹配的回答。' : '还没有回答。'));
  $('moreAnswers').hidden = !question.next_before;
  $('moreAnswers').onclick = () => run(() => readQuestion(question_id, keyword, question.next_before, question.chosen_id));
}

$('newQuestion').onclick = () => {
  $('shareQuestion').checked = false;
  $('askForm').hidden = false;
  $('questionTitle').focus();
};
$('closeQuestion').onclick = () => { $('askForm').hidden = true; };
for (const [action, consent] of [['ask', 'shareQuestion'], ['answer', 'shareAnswer']]) {
  const form = $(action + 'Form');
  form.oninput = event => {
    if (event.target !== $(consent)) $(consent).checked = false;
  };
  form.onsubmit = event => {
    event.preventDefault();
    const data = action === 'ask' ? {title: $('questionTitle').value, body: $('questionBody').value} :
      {question_id: form.dataset.question, body: $('answerBody').value};
    if (action === 'answer' && $('answerCite').value) data.cite_id = $('answerCite').value;
    data.share_with_guild = $(consent).checked;
    run(() => write(action, data, async receipt => {
      form.reset();
      form.hidden = true;
      await readQuestion(receipt.question_id);
      return `已发布。收据 ${receipt.event_id}`;
    }));
  };
}
