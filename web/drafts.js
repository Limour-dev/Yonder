// The shelf and the writing desk share addresses, never copies of someone else's text.
import {$, text} from './ui.js';
import {miniature, seed} from './miniature.js';
import {api, full, member, proseInput, run, socialButton, write} from './runtime.js';
import {passagePicker, pickMember, related, relatedPage} from './related.js';
import {sheet, closeSheets} from './sheet.js';
import {offerOriginal} from './reuse.js';
import {nearby} from './presence.js';
import {view} from './account.js';
import {ID_PATTERN} from './api-generated.js';

const form = $('draftForm'), spaces = $('draftSpace');
const citations = new Map();
export const articleSources = new Map();
const access = {read: '阅读', cite: '署明出处', continue: '续写'};
const describe = rights => rights?.map(key => access[key]).join('、') || '不开放';

function label({draft_id, paragraph}) {
  return `手稿 ${draft_id}` + (paragraph ? ` · 第 ${paragraph} 段` : '');
}

export function draftLink(source, title = label(source)) {
  const button = socialButton(title, () => openDraft(source, button));
  button.type = 'button';
  button.classList.add('draftLink');
  return button;
}

function byline(draft) {
  const line = text('div', '', 'byline');
  line.append(text('small', proseInput(`作者 ⟬U${draft.author_id}⟭`) + ' · ' + new Date(draft.written_at).toLocaleString()));
  if (draft.can_continue) line.append(text('span', '可续写', 'tag'));
  if (draft.guild_readable) line.append(text('span', '公会可读', 'tag'));
  return line;
}

function card(item, compareWith) {
  const box = text('article', '', 'entry panel');
  box.classList.add('manuscript','parchment');
  box.style.setProperty('--cloth', ['#70403d','#43365e','#2c5853'][seed(item.draft_id)%3]);
  box.append(miniature(item.draft_id,'D'));
  box.append(byline(item), text('p', item.excerpt || item.preview), draftLink(item));
  if (compareWith && item.draft_id !== compareWith) box.append(compare(compareWith, item.draft_id));
  if (item.matched_paragraph) box.append(draftLink({draft_id: item.draft_id, paragraph: item.matched_paragraph}));
  return box;
}

function shelf(compareWith) {
  const dialog = sheet(compareWith ? '选另一版对照' : '手稿与续作');
  const search = text('form', '', 'trails');
  const input = text('input', '');
  input.placeholder = '在可读手稿中搜索';
  input.setAttribute('aria-label', input.placeholder);
  const list = text('div', '', 'stack');
  const show = async filters => {
    await relatedPage(list, 'drafts', filters, item => card(item, compareWith), '这里还没有可读的手稿。');
  };
  search.onsubmit = event => {
    event.preventDefault();
    run(() => show({keyword: proseInput(input.value.trim()) || undefined}));
  };
  search.append(input, text('button', '搜索手稿'));
  dialog.append(search, socialButton('别人分享给我的', () => show({shared: true})), list);
  return show({});
}
$('drafts').onclick = () => run(() => shelf());
$('pickSource').onclick = $('pickCitation').onclick = () => run(() => shelf());

function compare(draft_id, compare_draft_id) {
  const button = socialButton('对照两版', async () => {
    const left = await full('draft', {draft_id, compare_draft_id});
    const right = await full('draft', {draft_id: compare_draft_id});
    if (!button.isConnected || button.closest('dialog:not([open])')) return;
    const dialog = sheet('对照两版');
    dialog.classList.add('comparison');
    if (left.common_draft_id) dialog.append(draftLink({draft_id: left.common_draft_id}, `共同底稿 · ${left.common_draft_id}`));
    else dialog.append(text('small', '没有可见的共同底稿。'));
    const pair = text('div', '', 'pair');
    for (const [draft, path] of [[left, left.path_draft_ids], [right, left.compare_path_draft_ids]]) {
      const side = text('section', '');
      const trail = text('div', '', 'trails');
      for (const id of path ?? [draft.draft_id]) trail.append(draftLink({draft_id: id}, id));
      side.append(text('strong', label(draft)), byline(draft), trail, text('pre', draft.body));
      pair.append(side);
    }
    dialog.append(pair);
  });
  button.classList.add('compare');
  return button;
}

export async function openDraft({draft_id, paragraph}, origin) {
  const draft = await full('draft', {draft_id, paragraph: paragraph ?? undefined});
  if (!origin.isConnected || origin.closest('dialog:not([open])')) return;
  const dialog = sheet(label({draft_id, paragraph}));
  dialog.classList.add('parchment','manuscript');
  const line = byline(draft);
  line.append(nearby(dialog, {draft_id}, label(draft)));
  const actions = text('div', '', 'trails');
  dialog.append(line, text('pre', draft.body), actions);
  if (paragraph) {
    actions.append(draftLink({draft_id}, '查看整版'), socialButton('引用此段写手稿', () => edit({citation: {draft_id, paragraph}})));
  } else {
    dialog.append(passagePicker(draft, (paragraph, origin) => openDraft({draft_id, paragraph}, origin)));
    if (draft.can_continue) actions.append(socialButton('从这一版续写', () => edit({parent: draft})));
    actions.append(socialButton('选另一版对照', () => shelf(draft_id)));
    if (draft.author_id === member) actions.append(socialButton('管理阅读与续写', () => permissions(draft_id)));
    offerOriginal(actions, 'draft', draft);
  }
  actions.append(socialButton('注明出处写文献', () => {
    closeSheets();
    view('books');
    addSource({draft_id, paragraph: paragraph || undefined}, true);
    $('articleForm').hidden = false;
    $('articleBody').focus();
  }));
  const tree = text('section', '', 'stack lineage');
  tree.append(text('strong', '作品谱系 · 仅显示你可读的部分'));
  if (draft.parent_draft_id) {
    tree.append(text('small', '续自'), draftLink({draft_id: draft.parent_draft_id}), compare(draft_id, draft.parent_draft_id));
    tree.append(related('同一底稿的分支', 'drafts', {parent_draft_id: draft.parent_draft_id}, i => card(i, draft_id), '暂无可见分支。'));
  }
  for (const source of draft.citations) tree.append(text('small', '引用'), draftLink(source));
  tree.append(related('直接续稿', 'drafts', {parent_draft_id: draft_id}, i => card(i, draft_id), '暂无可见续稿。'),
    related('引用这一版的手稿', 'drafts', {cited_draft_id: draft_id}, i => card(i, draft_id), '暂无可见引文。'),
    related('沿续写和引用找文献', 'search', {draft_id}, a => text('div', (a.title || '无题') + ' ' + proseInput(`⟬D${a.article_id}⟭`)), '暂无可见文献。'));
  dialog.append(tree);
}

// The desk holds only explicitly selected sources. Adding one never overwrites an unfinished article.
function addSource(source, article = false) {
  const entries = article ? articleSources : citations;
  const panel = $(article ? 'articleSources' : 'draftCitations');
  const consent = $(article ? 'shareArticle' : 'confirmDraft');
  consent.checked = false;
  const key = label(source);
  if (entries.has(key)) return;
  entries.set(key, source);
  const row = text('div', '', 'trails');
  const remove = text('button', '移除', 'quiet');
  remove.type = 'button';
  remove.onclick = () => { entries.delete(key); row.remove(); consent.checked = false; };
  row.append(text('small', article ? '取材于' : '引用'), draftLink(source), remove);
  panel.append(row);
}

async function edit({parent, citation} = {}) {
  const origin = document.querySelector('dialog[open]:last-child');
  const current = form.dataset.parent;
  const unfinished = current || citations.size || $('draftBody').value;
  if (parent && unfinished && current !== parent.draft_id && !confirm('保留已写正文和引用，改为从选中的底稿续写？')) return;
  const previous = spaces.value;
  const options = [];
  let before;
  do {
    const page = await api('spaces', {before});
    for (const s of page.items) options.push(spaceOption(s));
    before = page.next_before;
  } while (before);
  if (origin && !origin.open) return;
  closeSheets();
  view('books');
  spaces.replaceChildren(new Option('独立手稿（不归属空间）', ''), ...options);
  const preferred = [previous, parent?.space_id].find(id => options.some(o => o.value === id));
  if (preferred) spaces.value = preferred;
  if (parent) {
    form.dataset.parent = parent.draft_id;
    const unlink = text('button', '不再续自这一版', 'quiet');
    unlink.type = 'button';
    unlink.onclick = () => { delete form.dataset.parent; $('draftParent').replaceChildren(); $('confirmDraft').checked = false; };
    $('draftParent').replaceChildren(text('small', '续自 '), draftLink(parent), unlink);
  }
  if (citation) addSource(citation);
  $('confirmDraft').checked = false;
  form.hidden = false;
  form.scrollIntoView();
  $('draftBody').focus();
}
$('newDraft').onclick = () => run(() => edit());
$('closeDraft').onclick = () => { form.hidden = true; };
function spaceOption({title, space_id}) {
  return new Option(title ? `${title} · ${space_id}` : space_id, space_id);
}
$('createSpace').onclick = () => {
  const title = prompt('初始成员只有你。空间名称可留空；若填写，受邀人也能看到。')?.trim();
  if (title === undefined) return;
  run(() => write('create-space', title ? {title} : {}, ({space_id}) => {
    spaces.add(spaceOption({title, space_id}));
    spaces.value = space_id;
    $('confirmDraft').checked = false;
    return '已创建并选中新空间。';
  }));
};
form.oninput = event => { if (event.target !== $('confirmDraft')) $('confirmDraft').checked = false; };
form.onsubmit = event => {
  event.preventDefault();
  if (form.hidden || !$('confirmDraft').checked) return;
  run(() => {
    const data = {space_id: spaces.value || undefined, body: proseInput($('draftBody').value), parent_draft_id: form.dataset.parent,
      citations: citations.size ? [...citations.values()] : undefined,
      space_access: spaces.value ? [...$('draftAccess').selectedOptions].map(o => o.value) : undefined,
      guild_access: $('guildDraft').checked ? ['read'] : []};
    return write('write-draft', data, async receipt => {
      form.reset();
      form.hidden = true;
      delete form.dataset.parent;
      citations.clear();
      $('draftParent').replaceChildren();
      $('draftCitations').replaceChildren();
      await openDraft(receipt, form);
      return `已保存新版本 · 收据 ${receipt.event_id}`;
    });
  });
};

async function permissions(draft_id) {
  const dialog = sheet('管理阅读与续写');
  const list = text('div', '', 'stack');
  const status = text('p', '');
  const change = (args, summary) => {
    if (!confirm(`${label({draft_id})}：${summary}？已读副本和续稿无法收回。`)) return;
    return write('draft-access', {draft_id, ...args}, async receipt => {
      await refresh();
      return `权限收据 ${receipt.event_id}。重新打开手稿查看最新权限。`;
    });
  };
  async function refresh() {
    const page = await relatedPage(list, 'draft-grants', {draft_id}, g => {
      const row = text('div', '', 'trails');
      row.append(text('small', `${g.member_id} · ${describe(g.permissions)}`));
      return row;
    }, '暂无单独授权。');
    status.textContent = `空间：${page.space_access ? describe(page.space_access) : '无'} · 公会：${describe(page.guild_access)}`;
  }
  const target = text('input', '');
  target.placeholder = '成员 ID';
  target.setAttribute('aria-label', '授权成员 ID');
  target.required = true;
  target.pattern = ID_PATTERN;
  const actions = text('div', '', 'trails');
  const scope = text('div', '', 'trails');
  const options = Object.entries(access).map(([value, name]) => {
    const box = document.createElement('input');
    box.type = 'checkbox'; box.value = value;
    const label = text('label', name);
    label.prepend(box); scope.append(label);
    return box;
  });
  function apply(subject, label) {
    const permissions = options.filter(box => box.checked).map(box => box.value);
    if (!permissions.length) return;
    return change({subject, permissions}, `为${label}增加权限：${describe(permissions)}`);
  }
  for (const [subject, name] of [['space', '空间'], ['guild', '公会']])
    scope.append(socialButton('应用到' + name, () => apply(subject, name + '现在和未来成员')));
  actions.append(pickMember(target), socialButton('应用到成员', () => {
    if (target.reportValidity()) return apply(target.value, target.value);
  }));
  dialog.append(text('strong', label({draft_id})), status, scope, text('small', '其他途径的权限仍然有效。'),
    text('h3', '单独授权'), target, actions, list);
  await refresh();
}
