// Reading a reference never changes the underlying page, its audience or its draft.
import {$, editable, objects, position, text} from './ui.js';
import {epithet, miniature} from './miniature.js';
import {api, full, proseInput, run, socialButton, write} from './runtime.js';
import {carry, passagePicker, related} from './related.js';
import {ask, showQuestion} from './questions.js';
import {draftLink, openDraft} from './drafts.js';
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
  Q: ['answers','question'], V: ['promise','promise']};

function address(kind, id, part) {
  return `⟬${kind}${id}${part ? ':' + part : ''}⟭`;
}

export function correspond(id) {
  const letter = text('button','写信联系');
  letter.onclick = () => $('newDm').dispatchEvent(new CustomEvent('writeTo',{detail:id}));
  return letter;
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
  dialog.append(related('故事 · 历次说明', 'story', scope, item => {
    const entry = text('section', '', 'panel entry');
    const status = item.current ? '当前说明' : '公开旧稿';
    entry.append(text('small', `${new Date(item.written_at).toLocaleString()} · ${status} · ${item.author_id}`));
    if (item.published) entry.append(text('pre', item.body));
    if (item.published) offerOriginal(entry, 'description', item);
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

function entrance(space_id) {
  const dialog = sheet(`空间入口 · ${space_id}`);
  const scope = {space_id};
  carry(dialog, 'S', space_id);
  dialog.append(text('small', '地址可以转告他人。来访、留言和陈列仍需相应资格。'),
    socialButton('走进去', async () => {
      const place = await api('space', scope);
      const detail = {id: space_id, name: place.title || place.resident?.name || '空间'};
      $('benefits').dispatchEvent(new CustomEvent('journey', {detail}));
    }),
    related('读里面的留言', 'messages', {...scope, preview:true}, item => {
      const line = text('div', '', 'panel');
      line.append(doorway('原信', 'M', item.message_id), text('p', item.body ?? item.body_preview));
      return line;
    }, '这里还没有留言。'),
    related('看陈列', 'displays', scope, item => text('p', item.reference), '这里还没有陈列。'));
  const note = text('textarea', '');
  note.placeholder = '我可以进来看看吗？';
  dialog.append(text('small', '敲门信只给现在和以后能授权的人及你自己看。不会自动授予资格。'), note,
    socialButton('署名敲门', () => {
      if (!note.value.trim()) return '请写下来意。';
      return write('send', {...scope, to_right:'grant', body:proseInput(note.value)}, receipt => {
        dialog.close();
        return `敲门信已留下 · ${receipt.message_id}，不代表已读或同意。`;
      });
    }));
}

export async function inspect(kind, id, badge, part) {
  if (kind === 'S') return entrance(id);
  if (kind === 'F') return openDraft({draft_id: id, paragraph: part ? Number(part) : undefined}, badge);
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
    const dialog = sheet(epithet(id));
    const identity = text('details', '', 'address');
    identity.append(text('summary','原件印记'),text('small',`唯一物 ${id} · ⟬${result.mark}⟭`));
    dialog.append(miniature(id),identity);
    if (result.description) {
      const {author_id, written_at, body} = result.description;
      dialog.append(doorway(`说明人 · ${author_id}`, 'U', author_id),
        text('small', `${new Date(written_at).toLocaleString()} · 全会可读，署名不表示当前持有`), text('pre', body));
    } else dialog.append(text('p', '当前没有公开说明。'));
    dialog.append(text('small', '转引印记不会转交实物。'));
    if (result.space_id) dialog.append(doorway('内部入口', 'S', result.space_id));
    take(dialog, kind, result.mark.slice(1), null, result);
    timelines(dialog, id);
    return;
  }
  if (kind === 'Q') return showQuestion(sheet('问题'), query, result, role => mentions(kind, id, role));
  const item = result?.items?.[0] ?? result ?? {body: '未发布公开档案'};
  if (selection && !item.body?.faded) item.body = selectMessage(item.body, part);
  const fallback = kind === 'U' ? `成员 · ${id}` : objects[kind];
  const title = kind === 'D' ? item.title || '无题' : kind === 'M' ? `${item.name || '成员'}的消息` :
    item.title || item.name || fallback;
  const dialog = sheet(title + position(kind, part));
  if (['U','D'].includes(kind)) dialog.append(miniature(id,kind));
  const details = text('details', '', 'address');
  details.append(text('summary', '完整引用地址'), text('small', `转引：${editable(proseInput(address(kind, id, part)))}`));
  const line = text('div', '', 'byline');
  const author = item.author || item.sender || item.issuer || item.author_id;
  if (author) {
    const role = {M: '发信人', V: '承诺人'}[kind] || '作者';
    line.append(doorway(`${role} · ${author}`, 'U', author));
  }
  const date = item.published_at || item.sent_at;
  if (date) line.append(text('small', new Date(date).toLocaleString()));
  if (kind === 'M') line.append(text('span', item.to_right ? '敲门信' : item.public ? '公屏' : item.space_id ? '空间留言' : '仅原会话', 'tag'));
  if (item.space_id) line.append(doorway(`空间 ${item.space_id}`, 'S', item.space_id));
  if (kind === 'U') {
    dialog.classList.add('parchment','passport');
    details.append(text('small', `成员 ID · ${id}`));
    line.append(correspond(id));
  }
  if (kind === 'V') dialog.classList.add('parchment','contract');
  if (['D', 'V'].includes(kind)) line.append(nearby(dialog, {[field + '_id']: id}, title));
  dialog.append(details, line);
  dialog.append(kind === 'D' && !part ? articleBody(item.body) :
    text('pre', item.body ?? item.statement ?? item.bio ?? ''));
  const edition = {M: 'message', D: 'article', V: 'signature', U: 'profile'}[kind];
  if (!part && edition) offerOriginal(dialog, edition, item);
  take(dialog, kind, id, part, item);
  if (kind === 'U' && item.object_id) timelines(dialog, item.object_id);
  if (kind === 'D') {
    if (!part) dialog.append(passages(item));
    for (const draft of item.draft_sources ?? []) dialog.append(text('small', '手稿出处'), draftLink(draft));
    for (const source of item.relations ?? []) {
      dialog.append(doorway(`修订自 · ${source.source_title || '无题'}`, 'D', source.source_article_id));
    }
    dialog.append(follow);
  }
  if (item.subject_promise_id) dialog.append(doorway('所引承诺', 'V', item.subject_promise_id));
  if (kind === 'V') {
    const scope = {subject_promise_id: id};
    if (item.space_id) scope.space_id = item.space_id;
    dialog.append(related('相关承诺', 'promises', scope, p => doorway(p.statement, 'V', p.promise_id), '暂无可见承诺。'));
    if (!item.space_id) dialog.append(ask('promises', scope, '把相关承诺变成问题'));
  }
}
