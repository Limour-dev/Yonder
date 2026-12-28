// Reading a reference never changes the underlying page, its audience or its draft.
import {$, editable, objects, position, text} from './ui.js';
import {api, full, notice, proseInput, run, socialButton} from './runtime.js';
import {related} from './related.js';
import {ask, showQuestion} from './questions.js';
import {draftLink} from './drafts.js';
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
    if (page.scope?.[2] === 'G' && kind !== 'M') dialog.append(ask('mentions', {targets: [ref]}));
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
  const item = kind === 'Q' ? {} : result?.items?.[0] ?? result ?? {body: '未发布公开档案'};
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
  dialog.append(details, line);
  if (kind === 'Q') {
    return showQuestion(dialog, query, result, (panel, role) => take(panel, kind, id, role, item));
  } else dialog.append(kind === 'D' && !part ? articleBody(item.body) :
    text('pre', item.withdrawn ? '已撤下' : item.body ?? item.statement ?? item.template ?? item.bio ?? ''));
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
    if (!item.space_id) dialog.append(ask('promises', scope, '把相关承诺变成问题'));
  }
}
