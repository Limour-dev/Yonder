// Reading a reference never changes the underlying page, its audience or its draft.
import {$, editable, objects, position, text} from './ui.js';
import {api, full, proseInput, run, socialButton} from './runtime.js';
import {carry, passagePicker, related} from './related.js';
import {ask, showQuestion} from './questions.js';
import {draftLink} from './drafts.js';
import {nearby} from './presence.js';
import {sheet} from './sheet.js';
import {watch} from './revisions.js';
import {articleBody} from './reader.js';
import {offerOriginal} from './reuse.js';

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

const reads = {z: ['object','object'], D: ['article','article'], U: ['profile','member'], M: ['message','message'],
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
  const actions = text('div', '', 'trails');
  actions.append(mentions(kind, id, part));
  carry(actions, kind, id, part, item);
  if (part) actions.append(doorway('查看全文', kind, id));
  dialog.append(actions);
}

export function passages(article) {
  return passagePicker(article, (part, origin) => inspect('D', article.article_id, origin, part));
}

function timelines(dialog, object_id) {
  const scope = {object_id};
  dialog.append(related('故事 · 当前说明、公开旧稿和自己的旧稿', 'story', scope, item => {
    const entry = text('section', '', 'panel entry');
    const status = item.current ? '当前说明' : item.published ? (item.keep_public ? '公开旧稿' : '我的旧稿') : '我撤下了说明';
    entry.append(text('small', `${new Date(item.written_at).toLocaleString()} · ${status} · ${item.author_id}`));
    if (item.published) entry.append(text('pre', item.body));
    if (item.published) offerOriginal(entry, 'description', item);
    if (item.skills) entry.append(text('small', `当时的标签：${item.skills.join('、')}`));
    return entry;
  }, '没有可见的说明。'));
  dialog.append(related('迁移 · 只看自己经手的记录', 'movements', scope, item => {
    const date = new Date(item.at).toLocaleString();
    const entry = text('p', `${date} · ${item.action} `);
    if (item.member_id) entry.append(doorway(item.member_id, 'U', item.member_id));
    if (item.message_id) entry.append(doorway('原信', 'M', item.message_id));
    if (item.space_id) entry.append(text('small', `空间 ${item.space_id}`));
    return entry;
  }, '没有自己经手的迁移。'));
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
  if (kind === 'z') {
    const title = `唯一物 ${id}`;
    const dialog = sheet(title);
    if (result.description) {
      const {author_id, written_at, body} = result.description;
      dialog.append(doorway(`说明人 · ${author_id}`, 'U', author_id),
        text('small', `${new Date(written_at).toLocaleString()} · 全会可读，署名不表示当前持有`), text('pre', body));
    } else dialog.append(text('p', '当前没有公开说明。'));
    dialog.append(text('small', `转引标记 ⟬${result.mark}⟭ 不会转交实物。`));
    take(dialog, kind, result.mark.slice(1), null, result);
    timelines(dialog, id);
    return;
  }
  if (kind === 'Q') return showQuestion(sheet('问题'), query, result, role => mentions(kind, id, role));
  const item = result?.items?.[0] ?? result ?? {body: '未发布公开档案'};
  if (selection && !item.body?.faded) item.body = selectMessage(item.body, part);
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
  if (['D', 'I', 'V'].includes(kind)) line.append(nearby(dialog, {[field + '_id']: id}, title));
  dialog.append(details, line);
  dialog.append(kind === 'D' && !part ? articleBody(item.body) :
    text('pre', item.withdrawn ? '已撤下' : item.body ?? item.statement ?? item.template ?? item.bio ?? ''));
  const edition = {M: 'message', D: 'article', V: 'signature', I: 'issue', U: 'profile'}[kind];
  if (!part && edition) offerOriginal(dialog, edition, item);
  take(dialog, kind, id, part, item);
  if (kind === 'U' && item.object_id) timelines(dialog, item.object_id);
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
