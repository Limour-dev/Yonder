// Discussion pages replace one another: never append a new snapshot to stale posts.
import {$, text} from './ui.js';
import {active, api, member, run, socialButton, write} from './runtime.js';

const kinds = {general: '一般讨论', question: '提问', addition: '补充', challenge: '质疑', verification: '验证'};
const reader = $('reader'), form = $('discussionForm');
let library, draft;

export function bindDiscussions(handlers) {
  library = handlers;
  for (const [kind, label] of Object.entries(kinds)) $('discussionKind').add(new Option(label, kind));
  $('recentDiscussions').onclick = () => run(() => listDiscussions());
  $('findDiscussion').onsubmit = event => {
    event.preventDefault();
    run(() => readDiscussion($('discussionId').value, event.submitter === $('findPost')));
  };
}

function beginRead(article = '', id = '') {
  active.readingArticle = true;
  library.clear();
  $('articleId').value = article;
  $('discussionId').value = id;
}

function show(...nodes) {
  reader.replaceChildren(...nodes);
  reader.hidden = false;
  reader.scrollIntoView();
}

// Preserve only the writer's own unpublished text when the destination disappears.
function recoverDraft(parent, article, target) {
  if (!draft || draft.article_id !== article || draft.reply_to_id !== target || !$('discussionBody').value) return;
  const saved = text('details', '');
  saved.append(text('summary', '查看本页未发布的草稿'), text('small', $('discussionTarget').textContent),
    text('pre', $('discussionBody').value));
  parent.append(saved);
}

function credit(item, articleAuthor) {
  return item.author + (item.author === articleAuthor ? '（本文作者）' : '');
}

function copyId(label, id) {
  const button = text('button', `复制${label} ID`, 'quiet copyId');
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(id);
      button.textContent = `已复制${label} ID`;
    } catch {
      button.textContent = `请手动复制 ${id}`;
    }
  };
  return button;
}

function articleButton(id) {
  return socialButton('阅读全文', () => library.readArticle(id));
}

export async function listDiscussions(article_id, kind = '', before = 0) {
  beginRead(article_id);
  const data = {before};
  if (article_id) data.article_id = article_id;
  if (kind) data.kind = kind;
  const page = await api('discussions', data);
  if (!page) {
    library.removeArticle(article_id);
    show(text('p', `文献 ${article_id} 不存在或已撤下。可凭话题或发言 ID 复查。`));
    recoverDraft(reader, article_id);
    return;
  }
  const header = text('div', '', 'row');
  header.append(text('strong', article_id ? `文献 ${article_id} 的讨论` : '近期讨论 · 全部在架文献'));
  if (article_id) header.append(articleButton(article_id), draftButton(article_id));
  const filter = $('discussionKind').cloneNode(true);
  filter.id = 'discussionFilter';
  filter.setAttribute('aria-label', '按话题标签筛选');
  filter.add(new Option('全部标签', ''), 0);
  filter.value = kind;
  filter.onchange = () => run(() => listDiscussions(article_id, filter.value));
  const tools = text('div', '', 'row');
  tools.append(filter, socialButton('刷新至首页', () => listDiscussions(article_id, kind)));
  const topics = text('div', '', 'stack');
  topics.id = 'discussionList';
  for (const topic of page.items) {
    const card = text('article', '', 'panel entry');
    card.append(text('strong', `${kinds[topic.kind]} · ${topic.reply_count} 条回复`),
      text('small', `发起者 ${credit(topic, topic.article_author_id)} · 最近活动 ${new Date(topic.last_post_at).toLocaleString()}`),
      text('p', topic.withdrawn ? '首帖已撤下' : topic.excerpt),
      text('small', `文献 ${topic.article_id} · 话题 ${topic.discussion_id}`));
    const actions = text('div', '', 'row');
    actions.append(socialButton('打开话题', () => readDiscussion(topic.discussion_id)), copyId('话题', topic.discussion_id));
    if (!article_id) actions.append(articleButton(topic.article_id));
    card.append(actions);
    topics.append(card);
  }
  if (!topics.childElementCount) topics.append(text('p', '暂无符合条件的话题。'));
  if (page.next_before) topics.append(socialButton('下一页话题', () => listDiscussions(article_id, kind, page.next_before)));
  show(header, tools, topics);
}

async function readDiscussion(id, single = false, before = 0) {
  beginRead('', id);
  const topic = single ? await api('discussion-post', {post_id: id}) : await api('discussion', {discussion_id: id, before});
  const {article_id, discussion_id} = topic;
  $('articleId').value = article_id;
  const header = text('div', '', 'row');
  header.append(text('strong', `${kinds[topic.kind]} · 话题 ${discussion_id}`), copyId('话题', discussion_id),
    socialButton(single ? '查看完整话题' : '刷新话题', () => readDiscussion(discussion_id)));
  if (single) header.append(socialButton('刷新发言', () => readDiscussion(id, true)));
  const source = text('div', '', 'row');
  source.append(text('small', `文献 ${article_id}`));
  if (topic.article_status === 'published') {
    source.append(articleButton(article_id), socialButton('本文全部话题', () => listDiscussions(article_id)));
  } else {
    library.removeArticle(article_id);
    source.append(text('strong', '原文已撤下 · 讨论只读，仍可撤下本人发言'));
  }
  const posts = text('div', '', 'stack');
  posts.id = 'discussionPosts';
  if (single) posts.append(text('small', '仅显示指定发言'), postCard(topic, topic.post));
  else {
    posts.append(postCard(topic, topic.opening));
    if (topic.items.length) posts.append(text('strong', before ? '更早的回复' : '回复 · 最新在前'));
    for (const reply of topic.items) posts.append(postCard(topic, reply));
    if (topic.next_before) posts.append(socialButton('更早回复', () => readDiscussion(id, false, topic.next_before)));
  }
  show(header, source, posts);
}

function postCard(topic, post) {
  const card = text('article', '', 'panel entry');
  const {post_id, reply_to_id, cite_article_id, cite_post_id} = post;
  const role = reply_to_id ? `回复 ${post.reply_to_author_id} · ${reply_to_id}` : '首帖';
  card.append(text('strong', `${credit(post, topic.article_author_id)} · ${role}`),
    text('small', `发言 ${post_id} · ${new Date(post.posted_at).toLocaleString()}`),
    post.withdrawn ? text('p', '发言已撤下') : library.articleBody(post.body));
  if (reply_to_id) card.append(socialButton('查看回复对象', () => readDiscussion(reply_to_id, true)));
  if (cite_article_id) card.append(post.cite_article_status === 'published'
    ? socialButton(`引用文献 ${cite_article_id}`, () => library.readArticle(cite_article_id))
    : text('small', `引用文献 ${cite_article_id} 已撤下`));
  if (cite_post_id) card.append(post.cite_post_status === 'published'
    ? socialButton(`引用发言 ${cite_post_id}`, () => readDiscussion(cite_post_id, true))
    : text('small', `引用发言 ${cite_post_id} 已撤下`));
  const actions = text('div', '', 'row');
  actions.append(copyId('发言', post_id));
  if (!post.withdrawn && topic.article_status === 'published') actions.append(draftButton(topic.article_id, post));
  else recoverDraft(card, topic.article_id, post_id);
  if (!post.withdrawn && post.author === member) {
    const withdraw = text('button', '撤下发言', 'quiet withdrawPost');
    withdraw.onclick = () => {
      if (!confirm(`撤下发言 ${post_id}？保留占位和他人回复，不能收回副本。`)) return;
      run(() => write('withdraw-discussion-post', {post_id}, async receipt => {
        await readDiscussion(post_id, true);
        return `发言已撤下。收据 ${receipt.event_id}`;
      }));
    };
    actions.append(withdraw);
  }
  card.append(actions);
  return card;
}

// Keep one in-page draft. Bind the destination when composing, never from editable lookup fields.
export function closeDraft() {
  form.hidden = true;
  $('shareDiscussion').checked = false;
}

function draftButton(article_id, post) {
  const button = text('button', post ? '回复' : '发起话题', 'composePost');
  button.onclick = () => {
    if (draft?.article_id !== article_id || draft?.reply_to_id !== post?.post_id) {
      const dirty = $('discussionBody').value || $('discussionCiteArticle').value || $('discussionCitePost').value;
      if (dirty && !confirm('切换发言对象会丢弃上一个讨论草稿和引用，继续？')) return;
      form.reset();
      draft = {article_id, discussion_id: post?.discussion_id, reply_to_id: post?.post_id};
    }
    $('discussionTarget').textContent = `文献 ${article_id} · ` + (post
      ? `话题 ${post.discussion_id} · 回复 ${post.author} 的发言 ${post.post_id}` : '发起话题');
    $('kindLabel').hidden = Boolean(post);
    $('shareDiscussion').checked = false;
    form.hidden = false;
    form.scrollIntoView();
    $('discussionBody').focus();
  };
  return button;
}

$('closeDiscussion').onclick = closeDraft;
form.oninput = event => {
  if (event.target !== $('shareDiscussion')) $('shareDiscussion').checked = false;
};
form.onsubmit = event => {
  event.preventDefault();
  if (form.hidden || !$('shareDiscussion').checked) return;
  const {article_id, discussion_id, reply_to_id} = draft;
  const data = reply_to_id ? {discussion_id, reply_to_id} : {article_id, kind: $('discussionKind').value};
  data.body = $('discussionBody').value;
  data.share_with_guild = true;
  if ($('discussionCiteArticle').value) data.cite_article_id = $('discussionCiteArticle').value;
  if ($('discussionCitePost').value) data.cite_post_id = $('discussionCitePost').value;
  $('shareDiscussion').checked = false;
  run(() => write(reply_to_id ? 'reply-discussion' : 'discuss', data, async receipt => {
    form.reset();
    draft = null;
    await readDiscussion(receipt.discussion_id);
    return `发言收据 ${receipt.post_id}。以重新查询的内容为准。`;
  }));
};
