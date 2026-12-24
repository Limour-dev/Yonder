// Discussion pages replace one another: never append a new snapshot to stale posts.
import {$, avatar, text} from './ui.js';
import {api, full, member, run, socialButton, write} from './runtime.js';
import {articleBody} from './reader.js';

const kinds = {general: '一般讨论', question: '提问', addition: '补充', challenge: '质疑', verification: '验证'};
const reader = $('reader'), form = $('discussionForm');
const annotation = $('discussionParagraph'), preview = $('annotationPreview');
let library, draft;

export function bindDiscussions(handlers) {
  library = handlers;
  for (const [kind, label] of Object.entries(kinds)) $('discussionKind').add(new Option(label, kind));
  $('recentDiscussions').onclick = () => run(() => listDiscussions());
  $('discussionUpdates').onclick = () => run(() => discussionUpdates());
  $('findDiscussion').onsubmit = event => {
    event.preventDefault();
    run(() => readDiscussion($('discussionId').value, event.submitter === $('findPost')));
  };
}

// Preserve only the writer's own unpublished text when the destination disappears.
function recoverDraft(parent, article, target) {
  if (!draft || draft.article_id !== article || draft.reply_to_id !== target || !$('discussionBody').value) return;
  const saved = text('details', '');
  saved.append(text('summary', '查看本页未发布的草稿'), text('small', $('discussionTarget').textContent),
    text('pre', $('discussionBody').value));
  parent.append(saved);
}

function comment(item, date, reply = false) {
  const card = text('article', '', 'comment');
  const meta = text('div', '', 'commentMeta');
  meta.append(avatar(item.author), text('strong', item.author));
  if (item.author === item.article_author_id) meta.append(text('span', '本文作者', 'authorBadge'));
  if (item.kind && !reply) meta.append(text('span', kinds[item.kind], 'tag'));
  meta.append(text('small', date));
  card.append(meta);
  return card;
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

function showComments(...content) {
  const panel = text('section', '', 'panel comments');
  panel.append(...content);
  library.show(panel);
}

export async function discussionUpdates(before) {
  library.beginRead();
  const page = await api('discussion-updates', {before});
  const header = text('div', '', 'row commentsHead');
  header.append(text('h3', '讨论未读'), text('small', '按话题编号倒序'), socialButton('刷新至首页', () => discussionUpdates()));
  const list = text('div', '', 'unreadComments');
  for (const {discussion_id, unread} of page.items) {
    const row = text('div', '', 'row');
    row.append(text('strong', `话题 ${discussion_id}`), text('span', `${unread} 条未读`, 'tag'),
      socialButton('从最早未读查看', () => discussionUnread(discussion_id)));
    list.append(row);
  }
  if (!page.items.length) list.append(text('p', before ? '没有更多未读。' : '暂无讨论未读。'));
  if (page.next_before) list.append(socialButton('下一页未读', () => discussionUpdates(page.next_before)));
  showComments(header, list);
}

async function discussionUnread(discussion_id) {
  library.beginRead('', discussion_id);
  const page = await api('discussion-unread', {discussion_id});
  const sourceWithdrawn = page.article_status === 'withdrawn';
  if (sourceWithdrawn) library.removeArticle(page.article_id);
  const header = text('div', '', 'row commentsHead');
  header.append(text('strong', `话题 ${discussion_id} · 最早未读在前`),
    socialButton('刷新本话题未读', () => discussionUnread(discussion_id)),
    socialButton('全部未读话题', () => discussionUpdates()));
  const list = text('div', '', 'unreadComments');
  for (const {post_id, author, posted_at, reply_to_id, withdrawn} of page.items) {
    if (withdrawn) library.removePost(post_id);
    const card = comment({author}, new Date(posted_at).toLocaleString());
    const actions = text('div', '', 'row commentActions');
    actions.append(socialButton('复查发言', () => readDiscussion(post_id, true)),
      socialButton('确认读到这里', () => {
        if (!confirm(`确认读到发言 ${post_id}？本话题更早的未读也会在所有设备上一起确认。`)) return;
        return write('mark-discussion', {discussion_id, post_id}, () => discussionUnread(discussion_id));
      }));
    card.append(text('small', `发言 ${post_id}${withdrawn ? ' · 已撤下' : ''} · ${reply_to_id ? `回复 ${reply_to_id}` : '首帖'}`), actions);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', '本话题暂无未读。'));
  if (page.more) list.append(text('p', '还有未读。核对后确认读到的位置，再看后续发言。'));
  showComments(header, text('small', `文献 ${page.article_id}${sourceWithdrawn ? ' · 原文已撤下' : ''}`),
    text('p', `${page.read_post_id ? `已确认到 ${page.read_post_id}` : '尚未确认'}。复查不标已读。`), list);
}

// Opening the list from a paper keeps the original in view. No prefetch on article reads.
export function articleDiscussion({article_id, discussion_count, reply_count}) {
  const section = text('section', '', 'panel comments');
  const header = text('div', '', 'row commentsHead');
  const open = socialButton('查看讨论', () => listDiscussions(article_id, undefined, section));
  open.classList.add('discuss');
  header.append(text('h3', '讨论区'), text('small', `${discussion_count} 个话题 · ${reply_count} 条回复`), open);
  section.append(header, draftButton(article_id));
  return section;
}

export async function listDiscussions(article_id, before, section) {
  if (!section) library.beginRead(article_id);
  const page = await api('discussions', article_id ? {article_id, before} : {before});
  if (section && !section.isConnected) return;
  if (!page) {
    library.removeArticle(article_id);
    library.show(text('p', `文献 ${article_id} 不存在或已撤下。可凭话题或发言 ID 复查。`));
    recoverDraft(reader, article_id);
    return;
  }
  const panel = section ?? text('section', '', 'panel comments');
  if (panel.contains(form)) closeDraft();
  const header = text('div', '', 'row commentsHead');
  header.append(text('h3', article_id ? '讨论区' : '近期讨论'),
    text('small', article_id ? `文献 ${article_id}` : '全部在架文献'));
  if (article_id && !section) header.append(articleButton(article_id));
  header.append(socialButton('刷新至首页', () => listDiscussions(article_id, undefined, section)));
  const topics = text('div', '');
  topics.id = 'discussionList';
  const posts = text('div', '');
  posts.id = 'discussionPosts';
  for (const topic of page.items) {
    const {discussion_id, reply_count} = topic;
    if (topic.withdrawn) library.removePost(discussion_id);
    const thread = text('div', '', 'commentThread');
    const card = comment(topic, `最近活动 ${new Date(topic.last_post_at).toLocaleString()}`);
    card.append(text('p', topic.withdrawn ? '首帖已撤下' : topic.excerpt));
    if (topic.paragraph) card.append(text('small', `首帖批注第 ${topic.paragraph} 段`));
    const actions = text('div', '', 'row commentActions');
    const label = reply_count ? `展开 ${reply_count} 条回复` : '展开节选';
    actions.append(socialButton(label, () => readDiscussion(discussion_id, false, undefined, thread)),
      socialButton('完整话题', () => readDiscussion(discussion_id)));
    if (!topic.withdrawn) actions.append(draftButton(topic.article_id, {...topic, post_id: discussion_id}));
    if (!article_id) actions.append(articleButton(topic.article_id));
    actions.append(postDetails(`文献 ${topic.article_id} · 话题 ${discussion_id}`, copyId('话题', discussion_id)));
    card.append(actions);
    thread.append(card);
    posts.append(thread);
  }
  if (!page.items.length) posts.append(text('p', article_id ? '还没有话题，来聊聊这篇文献吧。' : '暂无符合条件的话题。', 'emptyComments'));
  topics.append(posts);
  if (page.next_before) topics.append(socialButton('下一页话题', () => listDiscussions(article_id, page.next_before, section)));
  panel.replaceChildren(header);
  if (article_id) panel.append(draftButton(article_id));
  panel.append(topics);
  if (section) panel.scrollIntoView({block: 'start'});
  else library.show(panel);
}

export function postHit(item) {
  const {article_id, discussion_id, post_id, paragraph} = item;
  const card = comment(item, new Date(item.posted_at).toLocaleString());
  card.classList.add('panel');
  card.dataset.article = article_id;
  card.dataset.post = post_id;
  const actions = text('div', '', 'row commentActions');
  actions.append(socialButton('查看发言', () => readDiscussion(post_id, true)),
    socialButton('打开话题', () => readDiscussion(discussion_id)), articleButton(article_id));
  card.append(text('small', `${discussion_id === post_id ? '首帖' : '回复'} · 文献 ${article_id} · 发言 ${post_id}`),
    text('p', item.excerpt), actions);
  if (paragraph) library.pinpoint(card, actions, article_id, paragraph);
  return card;
}

export async function readDiscussion(id, single = false, before, thread) {
  if (!thread) library.beginRead('', id);
  const topic = single ? await full('discussion-post', {post_id: id})
    : thread ? await api('discussion', {discussion_id: id, before, preview: true})
             : await full('discussion', {discussion_id: id, before});
  if (thread && !thread.isConnected) return;
  const {article_id, discussion_id} = topic;
  const posts = text('div', '', 'commentThread');
  if (single) posts.append(text('small', '仅显示指定发言'), postCard(topic, topic.post));
  else {
    posts.append(postCard(topic, topic.opening));
    if (topic.items.length) {
      const replies = text('details', '', 'replies');
      replies.open = true;
      replies.append(text('summary', before ? '更早的回复' : '回复 · 最新在前'));
      for (const reply of topic.items) replies.append(postCard(topic, reply));
      if (topic.next_before) replies.append(socialButton('更早回复', () =>
        readDiscussion(id, false, topic.next_before, thread)));
      posts.append(replies);
    }
  }
  if (thread?.isConnected && topic.article_status === 'published') {
    if (thread.contains(form)) closeDraft();
    const actions = text('div', '', 'row commentActions');
    actions.append(socialButton('查看完整话题', () => readDiscussion(id)),
      socialButton('本话题未读', () => discussionUnread(id)), copyId('话题', id), articleButton(article_id));
    posts.append(actions);
    thread.replaceChildren(...posts.childNodes);
    if (before) thread.scrollIntoView();
    return;
  }
  if (thread) library.beginRead('', id);
  $('articleId').value = article_id;
  const header = text('div', '', 'row commentsHead');
  header.append(text('strong', `${kinds[topic.kind]} · 话题 ${discussion_id}`), copyId('话题', discussion_id),
    socialButton(single || thread ? '查看完整话题' : '刷新话题', () => readDiscussion(discussion_id)));
  if (single) header.append(socialButton('刷新发言', () => readDiscussion(id, true)));
  header.append(socialButton('本话题未读', () => discussionUnread(discussion_id)));
  const source = text('div', '', 'row');
  source.append(text('small', `文献 ${article_id}`));
  if (topic.article_status === 'published') {
    source.append(articleButton(article_id), socialButton('本文全部话题', () => listDiscussions(article_id)));
  } else {
    library.removeArticle(article_id);
    source.append(text('strong', '原文已撤下 · 讨论只读，仍可撤下本人发言'));
  }
  posts.id = 'discussionPosts';
  showComments(header, source, posts);
}

function postCard(topic, post) {
  const {post_id, reply_to_id, cite_article_id, cite_post_id} = post;
  const card = comment({...post, kind: topic.kind, article_author_id: topic.article_author_id},
    new Date(post.posted_at).toLocaleString(), Boolean(reply_to_id));
  if (reply_to_id) card.append(text('small', `回复 @${post.reply_to_author_id}`, 'replyTo'));
  card.append(post.withdrawn ? text('p', '发言已撤下') : articleBody(post.body ?? post.body_preview));
  if (post.body_preview !== undefined) card.append(socialButton('节选 · 阅读全文', () => readDiscussion(post_id, true)));
  if (post.withdrawn) library.removePost(post_id);
  if (post.cite_article_status === 'withdrawn') library.removeArticle(cite_article_id);
  if (cite_article_id) card.append(text('small', `引用文献 ${cite_article_id}${post.cite_article_status === 'withdrawn' ? ' 已撤下' : ''}`));
  if (cite_post_id) card.append(text('small', `引用发言 ${cite_post_id}${post.cite_post_status === 'withdrawn' ? ' 已撤下' : ''}`));
  const actions = text('div', '', 'row commentActions');
  const details = postDetails(`发言 ${post_id}` + (reply_to_id ? ` · 回复 ${reply_to_id}` : ' · 首帖'), copyId('发言', post_id));
  if (reply_to_id) actions.append(socialButton('查看回复对象', () => readDiscussion(reply_to_id, true)));
  if (post.cite_article_status === 'published') actions.append(socialButton('查看引用文献', () => library.readArticle(cite_article_id)));
  if (post.cite_post_status === 'published') actions.append(socialButton('查看引用发言', () => readDiscussion(cite_post_id, true)));
  else if (cite_post_id) library.removePost(cite_post_id);
  if (!post.withdrawn && topic.article_status === 'published') {
    actions.append(draftButton(topic.article_id, post));
    const cite = text('button', '引用发言写文献', 'quiet citePost');
    cite.onclick = () => library.editArticle(topic.article_id, post);
    details.append(cite);
  } else recoverDraft(card, topic.article_id, post_id);
  if (!post.withdrawn && post.author === member) {
    const withdraw = text('button', '撤下发言', 'quiet withdrawPost');
    withdraw.onclick = () => {
      if (!confirm(`撤下发言 ${post_id}？保留占位和他人回复，不能收回副本。`)) return;
      run(() => write('withdraw-discussion-post', {post_id}, async receipt => {
        await readDiscussion(post_id, true);
        return `发言已撤下。收据 ${receipt.event_id}`;
      }));
    };
    details.append(withdraw);
  }
  card.append(actions);
  if (post.paragraph) library.pinpoint(card, actions, topic.article_id, post.paragraph);
  actions.append(details);
  return card;
}

function postDetails(label, copy) {
  const details = text('details', '', 'postDetails');
  details.append(text('summary', '更多'), text('small', label), copy);
  return details;
}

// Keep one in-page draft. Bind the destination when composing, never from editable lookup fields.
export function closeDraft() {
  form.hidden = true;
  reader.after(form);
  preview.replaceChildren();
  $('shareDiscussion').checked = false;
}

function draftButton(article_id, post) {
  const button = text('button', post ? '回复' : '写下你的想法，发起话题…', 'composePost');
  button.onclick = () => {
    if (draft?.article_id !== article_id || draft?.reply_to_id !== post?.post_id) {
      if ($('discussionBody').value && !confirm('切换发言对象会丢弃上一个讨论草稿，继续？')) return;
      form.reset();
      preview.replaceChildren();
      draft = {article_id, discussion_id: post?.discussion_id, reply_to_id: post?.post_id};
    }
    $('discussionTarget').textContent = `文献 ${article_id} · ` + (post
      ? `话题 ${post.discussion_id} · 回复 ${post.author} 的发言 ${post.post_id}` : '发起话题');
    $('kindLabel').hidden = Boolean(post);
    $('shareDiscussion').checked = false;
    (button.closest('.commentActions') ?? button).after(form);
    form.hidden = false;
    form.scrollIntoView({block: 'nearest'});
    $('discussionBody').focus({preventScroll: true});
  };
  return button;
}

$('checkAnnotation').onclick = () => run(() => {
  const paragraph = annotation.valueAsNumber;
  if (!Number.isSafeInteger(paragraph) || paragraph < 1) return '请先填写要批注的段号，从 1 起。';
  // Replacing the panel on edits detaches a late response from the new draft.
  const panel = text('div', '');
  preview.replaceChildren(panel);
  return library.readParagraph({cite_id: draft.article_id, paragraph}, panel);
});

$('closeDiscussion').onclick = closeDraft;
form.oninput = event => {
  if (event.target === annotation) preview.replaceChildren();
  if (event.target !== $('shareDiscussion')) $('shareDiscussion').checked = false;
};
form.onsubmit = event => {
  event.preventDefault();
  if (form.hidden || !$('shareDiscussion').checked) return;
  const {article_id, discussion_id, reply_to_id} = draft;
  const data = reply_to_id ? {discussion_id, reply_to_id} : {article_id, kind: $('discussionKind').value};
  if (annotation.value) data.paragraph = annotation.valueAsNumber;
  data.body = $('discussionBody').value;
  data.share_with_guild = true;
  $('shareDiscussion').checked = false;
  run(() => write(reply_to_id ? 'reply-discussion' : 'discuss', data, async receipt => {
    form.reset();
    draft = null;
    await readDiscussion(receipt.discussion_id);
    return `发言收据 ${receipt.post_id}。以重新查询的内容为准。`;
  }));
};
