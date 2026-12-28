// Reading a reference never changes the underlying page, its audience or its draft.
import {$, editable, objects, position, text} from './ui.js';
import {api, full, localOrigin, notice, proseInput, run, socialButton} from './runtime.js';
import {disclosure, related} from './related.js';
import {nearby} from './presence.js';
import {sheet, closeSheets} from './sheet.js';
import {watch} from './revisions.js';
import {articleBody} from './reader.js';

// List items and table data rows share a 1-based ordinal; fenced examples are not items.
function selectMessage(body, locator) {
  const rows = body.split('\n');
  const [a, b = a] = locator.slice(1).split('-').map(Number);
  if (locator.startsWith('L')) {
    if (a <= b && b <= rows.length) return rows.slice(a - 1, b).join('\n');
  } else {
    let fence = '', table = false, previous = false, count = 0;
    for (const row of rows) {
      const line = row.trim();
      if (/^(```|~~~)/.test(line) && (!fence || line.startsWith(fence))) {
        fence = fence ? '' : line.slice(0, 3);
        table = previous = false;
        continue;
      }
      if (fence) continue;
      const pipe = line.includes('|');
      const divider = pipe && line.replace(/^\|+|\|+$/g, '').split('|').every(cell => /^:?-+:?$/.test(cell.trim()));
      if (/^(?:[0-9]+[.、)]|[-+*])\s+/.test(line) || (table && pipe && !divider)) {
        if (++count === a) return row;
      }
      table = pipe && (divider ? previous : table);
      previous = pipe && !divider;
    }
  }
  throw Error('原文中没有这一处。');
}

function questionBody(result, selected) {
  const [action, args] = JSON.parse(result.definition);
  const ref = (kind, id, suffix = '') => `\0{${kind}:${localOrigin}:${id}${suffix}}`;
  const names = {search: '文献', people: '居民', mentions: '同时提到', relations: '关系', find: '寻找',
    'article-relations': '修订', issues: '告示', promises: '承诺', clauses: '条款'};
  const terms = [names[action]];
  if (args.relation_id) terms.push(ref('K', args.relation_id));
  for (const b of args.bindings ?? []) terms.push(`${b.name}=${b.value}`);
  if (args.targets) terms.push(...args.targets);
  if (args.focus) terms.push(args.focus);
  if (args.article_id) terms.push(ref('D', args.article_id));
  if (args.issue_id) terms.push(ref('I', args.issue_id));
  if (args.subject_promise_id) terms.push(ref('V', args.subject_promise_id));
  if (args.scope?.article_id) terms.push(`范围 ${ref('D', args.scope.article_id)}`);
  if (args.keyword) terms.push(`关键词：${args.keyword}`);
  if (args.skill) terms.push(`技能：${args.skill}`);
  if (args.mine) terms.push('只看自己发表的');
  if (args.closed) terms.push('已关闭');
  if (args.outstanding) terms.push('未结束');
  const links = selected ? ['完整记录 ' + ref('Q', result.question_id)] : [];
  for (const name of result.roles) {
    if (name !== selected) links.push(ref('Q', result.question_id, ':' + name));
  }
  return terms.join('　') + '\n' + links.join('　');
}

function answers(dialog, query, result) {
  const more = text('button', '继续阅读');
  dialog.append(more);
  function show(page) {
    if (!page.items.length) more.before(text('p', '暂未找到符合条件的记录。'));
    for (const row of page.items) {
      more.before(text('p', row.bindings.map(b => `${b.name}：${b.value}`).join('　')));
      more.before(text('small', `出处 ${row.source}`));
      if (row.witnesses) more.before(text('small', '　依此找到 ' + row.witnesses.join('　')));
    }
    more.hidden = !page.next_before;
    more.onclick = () => run(async () => show(await full('answers', {...query, before: page.next_before})));
  }
  show(result);
}

const reads = {D: ['article','article'], U: ['profile','member'], M: ['message','message'],
  Q: ['answers','question'], K: ['relation','relation'], A: ['assertion','assertion'],
  I: ['issue','issue'], V: ['promise','promise'], H: ['clause','clause']};

function address(kind, id, part) {
  return `⟬${kind}${id}${part ? ':' + part : ''}⟭`;
}

export function doorway(label, kind, id, part) {
  const button = text('button', label, 'quiet doorway');
  button.type = 'button';
  button.onclick = () => run(() => inspect(kind, id, button, part));
  return button;
}

export function draftLink({draft_id, paragraph}) {
  const label = `手稿 ${draft_id}` + (paragraph ? ` · 第 ${paragraph} 段` : '');
  return disclosure(label, async panel => {
    const draft = await full('draft', {draft_id, paragraph: paragraph ?? undefined});
    panel.append(text('small', `作者 ${draft.author_id} · ${draft.written_at}`), text('pre', draft.body));
    panel.append(nearby({draft_id}, `手稿 ${draft_id}`));
    if (paragraph) panel.append(draftLink({draft_id}));
    if (draft.parent_draft_id) panel.append(text('small', '续自'), draftLink({draft_id: draft.parent_draft_id}));
    for (const source of draft.citations) panel.append(text('small', '引用'), draftLink(source));
    if (draft.continued) panel.append(related('直接续稿', 'drafts', {parent_draft_id: draft_id}, draftLink, '暂无可见续稿。'));
    if (draft.cited) panel.append(related('引用这一版的手稿', 'drafts', {cited_draft_id: draft_id}, draftLink, '暂无可见引文。'));
    if (draft.has_articles || draft.continued || draft.cited) {
      panel.append(related('沿续写和引用找文献', 'search', {draft_id}, a => doorway(a.title || '无题', 'D', a.article_id), '暂无可见文献。'));
    }
  });
}

function sourceCard(item) {
  const card = text('div', '', 'panel entry');
  if (item.title) card.append(text('strong', item.title));
  card.append(text('div', item.source),
    text('small', `${new Date(item.written_at).toLocaleString()} · ${proseInput(address('U', item.author_id))}`));
  for (const place of item.places) {
    const passage = text('div', '', 'mentionPlace');
    passage.append(text('small', `${place.at} → ${place.target}`));
    if (place.excerpt) passage.append(text('p', place.excerpt));
    card.append(passage);
  }
  return card;
}

export function mentions(kind, id, part) {
  const ref = proseInput(address(kind, id, part));
  const open = socialButton(part ? '谁提到这一处' : '谁提到过', async () => {
    const page = await api('mentions', {targets: [ref]});
    if (!open.isConnected || open.closest('dialog:not([open])')) return;
    const dialog = sheet(part ? '谁提到这一处' : '谁提到过');
    const scope = {G: '本公会的公开内容', R: '原会话', S: '原空间'}[page.scope?.[2]] ?? '原范围';
    dialog.append(text('small', `${ref} · 只查${scope}中的明确引用`));
    function append(result) {
      if (!result.items.length) dialog.append(text('p', '暂时没有找到提及。'));
      for (const item of result.items) dialog.append(sourceCard(item));
      if (result.next_before) {
        const more = socialButton('继续查找', async () => {
          const next = await api('mentions', {targets: [ref], before: result.next_before});
          more.remove();
          append(next);
        });
        dialog.append(more);
      }
    }
    append(page);
  });
  open.classList.add('mentions');
  return open;
}

function take(dialog, kind, id, part, item) {
  const ref = address(kind, id, part);
  const copy = text('button', '复制引用', 'quiet');
  const stable = editable(proseInput(ref));
  copy.onclick = async () => {
    try { await navigator.clipboard.writeText(stable); copy.textContent = '引用已复制'; }
    catch { notice(`请手动复制 ${stable}`); }
  };
  const actions = text('div', '', 'trails');
  actions.append(mentions(kind, id, part), copy);
  const chatting = !$('conversations').hidden && !$('compose').hidden;
  const writing = !$('books').hidden && kind !== 'M';
  // Public messages have an internal room ID, but the public composer has none.
  const sameRoom = !$('thread').hidden && (item.public ? '' : item.room_id) === $('compose').dataset.room;
  if (!item.space_id && (writing || (chatting && (kind !== 'M' || sameRoom)))) {
    const insert = text('button', writing ? '引用到文献' : '带回消息框', 'quiet bringBack');
    insert.onclick = () => {
      const input = $(writing ? 'articleBody' : 'chatBody');
      input.setRangeText(ref, input.selectionEnd, input.selectionEnd, 'end');
      if (writing) {
        $('shareArticle').checked = false;
        $('articleForm').hidden = false;
      }
      if (chatting) $('roomList').classList.remove('open');
      closeSheets();
      input.focus();
    };
    actions.append(insert);
  }
  if (part && kind !== 'Q') actions.append(doorway('查看全文', kind, id));
  dialog.append(actions);
}

// Ask the original for the exact passage. Markdown layout is not a paragraph index.
export function passages(article) {
  const {article_id, paragraph_count} = article;
  const details = text('details', '', 'passages');
  details.append(text('summary', `按段阅读与引用${paragraph_count ? ` · 共 ${paragraph_count} 段` : ''}`));
  const form = text('form', '', 'trails');
  const number = text('input', '');
  number.type = 'number';
  number.min = 1;
  if (paragraph_count) number.max = paragraph_count;
  number.required = true;
  number.value = '1';
  number.setAttribute('aria-label', '原文段号');
  form.append(text('small', '原文段号'), number, text('button', '打开此段', 'quiet'));
  form.onsubmit = event => {
    event.preventDefault();
    run(() => inspect('D', article_id, form, String(number.valueAsNumber)));
  };
  details.append(form);
  details.ontoggle = () => {
    if (!details.open || details.querySelector('.passageIndex')) return;
    const parts = article.body.trim().split(/\n(?:[^\S\n]*\n)+/);
    if (paragraph_count && parts.length !== paragraph_count) return;
    const index = text('div', '', 'passageIndex');
    // Keep the outline small. Any paragraph remains directly addressable.
    let start = 0;
    const more = text('button', '更多段落', 'quiet');
    more.type = 'button';
    more.onclick = () => {
      const end = Math.min(start + 50, parts.length);
      for (; start < end; start++) {
        const label = parts[start].replace(/\0\{[^}]+\}/g, '〔引用〕');
        more.before(doorway(`${start + 1}　${label}`, 'D', article_id, start + 1));
      }
      if (end === parts.length) more.remove();
    };
    index.append(more);
    more.click();
    details.append(index);
  };
  return details;
}

export async function inspect(kind, id, badge, part) {
  const [action, field] = reads[kind];
  const query = {[field + '_id']: id};
  const selection = kind === 'M' && part && /^[LI]/.test(part);
  if (kind === 'Q' && part) query.role = part;
  else if (part && !selection) query.paragraph = Number(part);
  const result = await full(action, query);
  if (!result && kind !== 'U') return '原件不可用。';
  const follow = kind === 'D' ? await watch(id) : null;
  if (!badge.isConnected || badge.closest('dialog:not([open])')) return;
  const item = kind === 'Q' ? {body: questionBody(result, part)} : result?.items?.[0] ?? result ?? {body: '未发布公开档案'};
  if (selection) item.body = selectMessage(item.body, part);
  if (kind === 'K') item.body = `${item.creator_id ? '定义者 ' + item.creator_id : '公会记录'}\n` +
    item.roles.map(role => `${role.name}：${role.kind}`).join('\n');
  const fallback = kind === 'U' ? `成员 · ${id}` : objects[kind];
  const title = kind === 'D' ? item.title || '无题' : kind === 'M' ? `${item.name || '成员'}的消息` :
    item.title || item.name || fallback;
  const dialog = sheet(title + position(kind, part));
  const details = text('details', '', 'address');
  details.append(text('summary', '完整引用地址'), text('small', `转引：${editable(proseInput(address(kind, id, part)))}`));
  const line = text('div', '', 'byline');
  const author = item.author || item.sender || item.issuer || item.author_id;
  if (author) {
    const role = {M: '发信人', V: '承诺人', A: '声明者'}[kind] || '作者';
    line.append(doorway(`${role} · ${author}`, 'U', author));
  }
  const date = item.published_at || item.sent_at;
  if (date) line.append(text('small', new Date(date).toLocaleString()));
  if (kind === 'M') line.append(text('span', item.public ? '公屏' : item.space_id ? '空间留言' : '仅原会话', 'tag'));
  if (item.space_id) line.append(text('small', `空间 ${item.space_id}`));
  if (['D', 'I', 'V'].includes(kind)) line.append(nearby({[field + '_id']: id}, title));
  dialog.append(details, line, kind === 'D' && !part ? articleBody(item.body) :
    text('pre', item.withdrawn ? '已撤下' : item.body ?? item.statement ?? item.template ?? item.bio ?? ''));
  if (kind === 'Q') answers(dialog, query, result);
  take(dialog, kind, id, part, item);
  if (kind === 'D') {
    if (!part) dialog.append(passages(item));
    for (const draft of item.draft_sources ?? []) dialog.append(text('small', '手稿出处'), draftLink(draft));
    for (const source of item.relations ?? []) {
      dialog.append(source.source_status === 'published'
        ? doorway(`修订自 · ${source.source_title || '无题'}`, 'D', source.source_article_id)
        : text('small', '修订自已撤下的文献'));
    }
    const editions = text('div', '', 'editions');
    editions.append(related('查看修订', 'article-relations', {article_id: id},
      a => doorway(a.title || '无题', 'D', a.article_id), '暂无可见的直接修订。'), follow);
    dialog.append(editions);
  }
  if (item.subject_issue_id) dialog.append(doorway('原事项', 'I', item.subject_issue_id));
  if (item.subject_promise_id) dialog.append(doorway('所引承诺', 'V', item.subject_promise_id));
  if (kind === 'I' || kind === 'V') {
    const scope = kind === 'I' ? {issue_id: id} : {subject_promise_id: id};
    if (item.space_id) scope.space_id = item.space_id;
    dialog.append(related('相关承诺', 'promises', scope, p => doorway(p.statement, 'V', p.promise_id), '暂无可见承诺。'));
  }
}
