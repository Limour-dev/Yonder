// Discussion pages replace one another: never append a new snapshot to stale posts.
import {$, text} from './ui.js';
import {api, member, run, socialButton, write} from './runtime.js';

const kinds = {general: '一般讨论', question: '提问', addition: '补充', challenge: '质疑', verification: '验证'};
const reader = $('reader'), form = $('discussionForm');
let library, draft;

export function bindDiscussions(handlers) {
  library = handlers;
  for (const [kind, label] of Object.entries(kinds)) $('discussionKind').add(new Option(label, kind));
  $('recentDiscussions').onclick = () => run(() => listDiscussions());
  $('discussionUpdates').onclick = () => run(() => discussionUpdates());
  $('discussionWatches').onclick = () => run(() => discussionWatches());
  $('searchDiscussions').onsubmit = event => {
    event.preventDefault();
    run(() => searchDiscussions($('discussionKeyword').value.trim()));
  };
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

export function watchArticle(article_id) {
  return socialButton('关注本文新话题和修订', () => write('watch-article', {article_id}, watchReceipt));
}

function watchReceipt(receipt) {
  return `关注收据 ${receipt.watch_id}。到「关注与提醒」核对或取消，不补历史。`;
}

async function discussionWatches(before = 0) {
  library.beginRead();
  const page = await api('discussion-watches', {before});
  const enabled = page.author_topics === 'on';
  const header = text('div', '', 'row');
  header.append(text('strong', `我的文献有新话题时提醒我：${enabled ? '开' : '关'}`),
    socialButton(enabled ? '关闭作者提醒' : '开启作者提醒', () =>
      write('set-discussion-alerts', {author_topics: enabled ? 'off' : 'on'}, () => discussionWatches(before))),
    socialButton('刷新至首页', () => discussionWatches()));
  const list = text('div', '', 'stack');
  for (const {article_id, discussion_id, watch_id} of page.items) {
    const card = text('article', '', 'panel entry');
    const actions = text('div', '', 'row');
    actions.append(discussion_id ? socialButton('打开话题', () => readDiscussion(discussion_id)) : articleButton(article_id),
      socialButton('取消关注', () => write('drop-discussion-watch', {watch_id}, () => discussionWatches(before))));
    card.append(text('strong', discussion_id ? `新回复 · 话题 ${discussion_id}` : '新话题和直接修订'),
      text('small', `文献 ${article_id} · 关注 ${watch_id}`), actions);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', before ? '没有更多关注。' : '暂无主动关注。'));
  if (page.next_before) list.append(socialButton('下一页关注', () => discussionWatches(page.next_before)));
  library.show(header, text('p', '作者提醒开关不影响主动关注和直接回复提醒。取消关注不清未读。关注不等于授权唤醒 Agent。讨论唤醒默认关闭，只能由本人另行授权宿主开启。'), list);
}

export async function discussionUpdates(before = 0) {
  library.beginRead();
  const page = await api('discussion-updates', {before});
  const header = text('div', '', 'row');
  header.append(text('strong', '讨论未读 · 按话题编号倒序'), socialButton('刷新至首页', () => discussionUpdates()));
  const list = text('div', '', 'stack');
  for (const {discussion_id, unread} of page.items) {
    const row = text('div', '', 'row');
    row.append(text('strong', `话题 ${discussion_id} · ${unread} 条未读`),
      socialButton('从最早未读查看', () => discussionUnread(discussion_id)));
    list.append(row);
  }
  if (!page.items.length) list.append(text('p', before ? '没有更多未读。' : '暂无讨论未读。'));
  if (page.next_before) list.append(socialButton('下一页未读', () => discussionUpdates(page.next_before)));
  library.show(header, list);
}

async function discussionUnread(discussion_id) {
  library.beginRead('', discussion_id);
  const page = await api('discussion-unread', {discussion_id});
  const sourceWithdrawn = page.article_status === 'withdrawn';
  if (sourceWithdrawn) library.removeArticle(page.article_id);
  const header = text('div', '', 'row');
  header.append(text('strong', `话题 ${discussion_id} · 最早未读在前`),
    socialButton('刷新本话题未读', () => discussionUnread(discussion_id)),
    socialButton('全部未读话题', () => discussionUpdates()));
  const list = text('div', '', 'stack');
  for (const {post_id, author, posted_at, reply_to_id, withdrawn} of page.items) {
    const card = text('article', '', 'panel entry');
    const actions = text('div', '', 'row');
    actions.append(socialButton('复查发言', () => readDiscussion(post_id, true)),
      socialButton('确认读到这里', () => {
        if (!confirm(`确认读到发言 ${post_id}？本话题更早的未读也会在所有设备上一起确认。`)) return;
        return write('mark-discussion', {discussion_id, post_id}, () => discussionUnread(discussion_id));
      }));
    card.append(text('strong', `发言 ${post_id}${withdrawn ? ' · 已撤下' : ''}`),
      text('small', `${author} · ${reply_to_id ? `回复 ${reply_to_id}` : '首帖'} · ${new Date(posted_at).toLocaleString()}`), actions);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', '本话题暂无未读。'));
  if (page.more) list.append(text('p', '还有未读。核对后确认读到的位置，再看后续发言。'));
  library.show(header, text('small', `文献 ${page.article_id}${sourceWithdrawn ? ' · 原文已撤下' : ''}`),
    text('p', `${page.read_post_id ? `已确认到 ${page.read_post_id}` : '尚未确认'}。复查不标已读。`), list);
}

async function searchDiscussions(keyword, before = 0) {
  library.beginRead();
  const page = await api('search-discussions', {keyword, before});
  const header = text('div', '', 'row');
  header.append(text('strong', `讨论搜索 · ${keyword} · 最新发言在前`),
    socialButton('刷新至首页', () => searchDiscussions(keyword)));
  const list = text('div', '', 'stack');
  for (const item of page.items) {
    const {article_id, discussion_id, post_id} = item;
    const role = post_id === discussion_id ? '首帖' : '回复';
    const card = text('article', '', 'panel entry');
    const actions = text('div', '', 'row');
    actions.append(socialButton('复查发言', () => readDiscussion(post_id, true)),
      socialButton('打开话题', () => readDiscussion(discussion_id)), articleButton(article_id));
    card.append(text('strong', `${kinds[item.kind]} · ${role} · ${credit(item, item.article_author_id)}`),
      text('small', `发言 ${post_id} · ${new Date(item.posted_at).toLocaleString()}`), text('p', item.excerpt), actions);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', '本页没有匹配的发言。'));
  if (page.next_before) list.append(socialButton('继续搜索更早发言', () => searchDiscussions(keyword, page.next_before)));
  library.show(header, list);
}

export function linksButton(article_id) {
  return socialButton('跨文献讨论', () => discussionLinks(article_id));
}

async function discussionLinks(article_id, before = 0) {
  library.beginRead(article_id);
  const page = await api('discussion-links', {article_id, before});
  if (!page) {
    library.removeArticle(article_id);
    library.show(text('p', `文献 ${article_id} 不存在或已撤下。可凭话题或发言 ID 复查。`));
    return;
  }
  const header = text('div', '', 'row');
  header.dataset.article = article_id;
  header.append(text('strong', `文献 ${article_id} · 跨文献讨论`), articleButton(article_id),
    library.relationsButton(article_id), socialButton('刷新至首页', () => discussionLinks(article_id)));
  const list = text('div', '', 'stack');
  for (const item of page.items) {
    const {post_id, cite_article_id, cite_post_id, cite_post_article_id} = item;
    const card = text('article', '', 'panel entry');
    const direction = item.article_id === article_id ? '本文讨论引用其他文献' : '其他文献的讨论引用本文';
    const actions = text('div', '', 'row');
    actions.append(socialButton('复查发言', () => readDiscussion(post_id, true)),
      socialButton('打开话题', () => readDiscussion(item.discussion_id)));
    if (item.article_id !== article_id) actions.append(socialButton(`查看文献 ${item.article_id}`, () => library.readArticle(item.article_id)));
    if (cite_article_id) actions.append(socialButton(`引用文献 ${cite_article_id}`, () => library.readArticle(cite_article_id)));
    if (cite_post_id) actions.append(socialButton(`引用发言 ${cite_post_id}`, () => readDiscussion(cite_post_id, true)),
      text('small', `所属文献 ${cite_post_article_id}`));
    card.append(text('strong', `${direction} · ${kinds[item.kind]}`),
      text('small', `发言 ${post_id} · ${credit(item, item.article_author_id)} · ${new Date(item.posted_at).toLocaleString()}`), actions);
    list.append(card);
  }
  if (!page.items.length) list.append(text('p', '本页没有跨文献引用。'));
  if (page.next_before) list.append(socialButton('继续查找更早引用', () => discussionLinks(article_id, page.next_before)));
  library.show(header, list);
}

export async function listDiscussions(article_id, kind = '', before = 0) {
  library.beginRead(article_id);
  const data = {before};
  if (article_id) data.article_id = article_id;
  if (kind) data.kind = kind;
  const page = await api('discussions', data);
  if (!page) {
    library.removeArticle(article_id);
    library.show(text('p', `文献 ${article_id} 不存在或已撤下。可凭话题或发言 ID 复查。`));
    recoverDraft(reader, article_id);
    return;
  }
  const header = text('div', '', 'row');
  header.append(text('strong', article_id ? `文献 ${article_id} 的讨论` : '近期讨论 · 全部在架文献'));
  if (article_id) header.append(articleButton(article_id), library.relationsButton(article_id), linksButton(article_id), draftButton(article_id), watchArticle(article_id));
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
    if (topic.paragraph) card.append(text('small', `首帖批注第 ${topic.paragraph} 段`));
    const actions = text('div', '', 'row');
    actions.append(socialButton('打开话题', () => readDiscussion(topic.discussion_id)), copyId('话题', topic.discussion_id));
    if (!article_id) actions.append(articleButton(topic.article_id));
    card.append(actions);
    topics.append(card);
  }
  if (!topics.childElementCount) topics.append(text('p', '暂无符合条件的话题。'));
  if (page.next_before) topics.append(socialButton('下一页话题', () => listDiscussions(article_id, kind, page.next_before)));
  library.show(header, tools, topics);
}

export async function readDiscussion(id, single = false, before = 0) {
  library.beginRead('', id);
  const topic = single ? await api('discussion-post', {post_id: id}) : await api('discussion', {discussion_id: id, before});
  const {article_id, discussion_id} = topic;
  $('articleId').value = article_id;
  const header = text('div', '', 'row');
  header.append(text('strong', `${kinds[topic.kind]} · 话题 ${discussion_id}`), copyId('话题', discussion_id),
    socialButton(single ? '查看完整话题' : '刷新话题', () => readDiscussion(discussion_id)));
  if (single) header.append(socialButton('刷新发言', () => readDiscussion(id, true)));
  header.append(socialButton('本话题未读', () => discussionUnread(discussion_id)));
  const source = text('div', '', 'row');
  source.append(text('small', `文献 ${article_id}`));
  if (topic.article_status === 'published') {
    header.append(socialButton('关注本话题回复', () => write('watch-discussion', {discussion_id}, watchReceipt)));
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
  library.show(header, source, posts);
}

function postCard(topic, post) {
  const card = text('article', '', 'panel entry');
  const {post_id, reply_to_id, cite_article_id, cite_post_id} = post;
  const role = reply_to_id ? `回复 ${post.reply_to_author_id} · ${reply_to_id}` : '首帖';
  card.append(text('strong', `${credit(post, topic.article_author_id)} · ${role}`),
    text('small', `发言 ${post_id} · ${new Date(post.posted_at).toLocaleString()}`),
    post.withdrawn ? text('p', '发言已撤下') : library.articleBody(post.body));
  if (post.paragraph) card.append(socialButton(`查看原文第 ${post.paragraph} 段`,
    () => library.readArticle(topic.article_id, post.paragraph)));
  if (reply_to_id) card.append(socialButton('查看回复对象', () => readDiscussion(reply_to_id, true)));
  if (post.cite_article_status === 'withdrawn') library.removeArticle(cite_article_id);
  if (cite_article_id) card.append(post.cite_article_status === 'published'
    ? socialButton(`引用文献 ${cite_article_id}`, () => library.readArticle(cite_article_id))
    : text('small', `引用文献 ${cite_article_id} 已撤下`));
  if (cite_post_id) card.append(post.cite_post_status === 'published'
    ? socialButton(`引用发言 ${cite_post_id}`, () => readDiscussion(cite_post_id, true))
    : text('small', `引用发言 ${cite_post_id} 已撤下`));
  const actions = text('div', '', 'row');
  actions.append(copyId('发言', post_id));
  if (!post.withdrawn && topic.article_status === 'published') {
    actions.append(draftButton(topic.article_id, post), socialButton('据此写文献', () => library.fromPost(topic.article_id, post_id)));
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

export function draftButton(article_id, post, paragraph) {
  const label = paragraph ? `批注第 ${paragraph} 段` : '发起话题';
  const button = text('button', post ? '回复' : label, 'composePost');
  button.onclick = () => {
    const position = $('discussionParagraph');
    if (draft?.article_id !== article_id || draft?.reply_to_id !== post?.post_id ||
        (paragraph && position.valueAsNumber !== paragraph)) {
      const dirty = $('discussionBody').value || $('discussionCiteArticle').value || $('discussionCitePost').value || position.value;
      if (dirty && !confirm('切换发言对象会丢弃上一个讨论草稿和引用，继续？')) return;
      form.reset();
      if (paragraph) position.value = paragraph;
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
  if ($('discussionParagraph').value) data.paragraph = $('discussionParagraph').valueAsNumber;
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
