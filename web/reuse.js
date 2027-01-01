// The event names the edition. A preview, a rendered paragraph and even an identical
// string are never substitutes for it. Only the guild can connect two uses.
import {ID_PATTERN} from './api-generated.js';
import {editable, text} from './ui.js';
import {api, full, localOrigin, member, pending, proseInput, readingHere, run, socialButton, write} from './runtime.js';
import {pickMember, relatedPage} from './related.js';
import {sheet} from './sheet.js';

const labels = {message: '信与留言', draft: '手稿', article: '文献', signature: '签署',
  description: '说明', profile: '自述', response: '回应', delivery: '交付'};
const editions = {
  message: ['sender', 'message_id', 'sent_at'], draft: ['author_id', 'draft_id', 'written_at'],
  article: ['author', 'article_id', 'published_at'],
  signature: ['issuer', 'promise_id', 'issued_at', 'statement'],
  description: ['author_id', 'event_id', 'written_at'], profile: ['member_id', 'bio_id', 'bio_updated_at', 'bio'],
};
const id = new RegExp(`^${ID_PATTERN}$`);
const date = at => new Date(at).toLocaleString();

export function offerOriginal(parent, kind, item) {
  const [author, event, at, field = 'body'] = editions[kind];
  const event_id = item[event];
  if (!member || !id.test(event_id) || item.paragraph) return;
  const here = readingHere();
  const life = text('span', '', 'row lifetime');
  const check = socialButton('原文寿命', async () => {
    if (!here() || !life.isConnected) return;
    const info = await api('original-life', {use_id: event_id});
    const state = info.eternal ? '已永恒' : info.faded ? '普通原文已消逝' : `${date(info.expires_at)} 消逝`;
    life.replaceChildren(text('small', `诞生于 ${date(info.born_at)} · ${state}`));
    if (info.cost_g !== 1) return;
    life.append(socialButton('让它永恒 · 1 G', async () => {
      if (!here() || !life.isConnected) return;
      if (!confirm(`${labels[kind]} ${event_id}\n从自己的钱包消耗 1 G，让这份原文及其所有复用永不消逝？不可撤销，不改变署名、受众或今后的阅读资格。`)) return;
      await write('make-eternal', {use_id: event_id, cost_g: 1}, () => {
        life.replaceChildren(text('small', `诞生于 ${date(info.born_at)} · 已永恒`));
        return '这份原文已经永恒。';
      });
    }));
  });
  life.append(check);
  parent.append(life);
  if (member !== item[author] || item[field]?.faded) return;
  const button = socialButton('这份原文', async () => {
    const reading = () => here() && button.isConnected && !button.closest('dialog:not([open])');
    if (!reading()) return;
    // Chat includes previews, including very long letters. Read the exact message,
    // never the selection, the bubble or its attachment labels.
    const source = kind === 'message' ? await full('message', {message_id: event_id}) : item;
    if (!reading()) return;
    if (source?.[event] !== event_id || source[author] !== member || typeof source[field] !== 'string' ||
        source.paragraph) throw Error('请重新打开完整的原文。');
    const history = text('div', '', 'stack useHistory');
    await uses(history, event_id);
    if (!reading()) return;
    const label = `${labels[kind]} · ${date(source[at])} · ${event_id}`;
    const dialog = sheet('这份原文');
    const original = {event_id, body: source[field], label, dialog, here};
    compose(original);
    dialog.append(text('h3', '这份原文还在哪里用过？'), text('small', '只有你能查这条记录。仅列出现在仍可读的用法。'), history);
  });
  button.type = 'button';
  button.classList.add('originalLink');
  parent.append(button);
}

document.getElementById('myOriginals').onclick = () => run(async () => {
  const here = readingHere();
  const list = text('div', '', 'stack');
  const dialog = sheet('我的原文');
  dialog.append(list);
  await relatedPage(list, 'originals', {}, ({kind, at, event_id}) => {
    const label = `${date(at)} · ${labels[kind]} · ${event_id}`;
    return socialButton(label, async () => {
      const {body} = await full('original', {event_id});
      if (!here() || !dialog.open) return;
      if (body.faded) return '原文已消逝。';
      compose({event_id, body, label, dialog: sheet('我的原文'), here});
    });
  }, '没有原文。');
});

async function uses(panel, event_id) {
  const page = await relatedPage(panel, 'uses', {event_id}, item => {
    const row = text('div', '', 'byline');
    const kind = {message: 'M', article: 'D', signature: 'V', delivery: 'V'}[item.kind];
    row.append(text('small', date(item.at)), text('span', labels[item.kind]),
      text('small', kind ? proseInput(`⟬${kind}${item.record_id}⟭`) : item.event_id));
    if (item.kind === 'description') {
      const where = socialButton('为谁写的？', async () => {
        const result = await api('receipt', {event_id: item.event_id});
        const edition = result.items?.find(entry => entry.event_id === item.event_id);
        if (!edition || result.view !== 'story') throw Error('这处说明已不可读。');
        where.replaceWith(text('small', edition.member_id ? '我的自述' :
          proseInput(`写给 ⟬z:${localOrigin}:${edition.object_id}⟭`)));
      });
      row.append(where);
    }
    if (item.event_id === event_id) row.append(text('span', '这一处', 'tag'));
    return row;
  }, '暂无可读的记录。');
  if (!page.items.length) throw Error('原文已不可用，请重新打开。');
}

function manuscript(body) {
  // Keep literal markup and full reference addresses visible, including inside code or links.
  const paper = text('pre', '', 'manuscript');
  paper.textContent = body.replace(/\0\{([^{}]+)\}/g, '⟬$1⟭');
  paper.tabIndex = 0;
  return paper;
}

function compose(original) {
  const {dialog, body, label, here} = original;
  const actions = text('div', '', 'trails');
  const options = text('div', '', 'useOptions');
  const paper = manuscript(body);
  const heading = text('small', label);
  const edit = text('textarea', '');
  edit.setAttribute('aria-label', '另写一版');
  edit.rows = 7;
  const change = socialButton('改写成新作', () => {
    if (edit.isConnected) {
      edit.replaceWith(paper);
      heading.textContent = label;
      change.textContent = '改写成新作';
    } else {
      const value = editable(body);
      if (proseInput(value) !== body) throw Error('编辑器无法无损表示这些引用，仍在使用原文。');
      if (!edit.value) edit.value = value;
      paper.replaceWith(edit);
      heading.textContent = '新作 · 独立提交，不再关联原文。原样写出 ⟬ ⟭ 请双写。';
      change.textContent = '改用原文';
      edit.focus();
    }
  });
  dialog.append(heading, paper, change, actions, options);
  function review(intent) {
    if (!dialog.open || !here()) return;
    const source = edit.isConnected ? {dialog, here, body: proseInput(edit.value)} : original;
    confirmUse(source, intent);
  }
  function choice(label, show) {
    const button = socialButton(label, () => {
      for (const b of actions.children) b.setAttribute('aria-pressed', String(b === button));
      options.replaceChildren();
      return show();
    });
    button.setAttribute('aria-pressed', 'false');
    actions.append(button);
  }
  choice('寄给一个人', () => {
    const to = text('input', '');
    to.placeholder = '收信人的成员 ID';
    to.setAttribute('aria-label', to.placeholder);
    to.required = true;
    to.pattern = ID_PATTERN;
    options.append(to, pickMember(to), socialButton('核对私信', async () => {
      if (!to.reportValidity()) return;
      const member_id = to.value;
      if (member_id === member) throw Error('请选择另一位居民。');
      const recipient = await api('profile', {member_id, preview: true});
      if (!to.isConnected || to.value !== member_id) return;
      if (recipient && recipient.member_id !== member_id) throw Error('请重新核对收信人。');
      if (!to.isConnected || to.value !== member_id) return;
      review({action: 'send', data: {member_id}, commit: '寄出私信',
        target: `收信人 ${recipient?.name || ''} · ${member_id}`,
        effect: '只寄给此人，不签承诺。寄出后不能收回，保留期限按双方的私信设置。'});
    }));
    to.focus();
  });
  choice('发表', () => {
    const title = text('input', '');
    title.placeholder = '给文献起个标题（可留空）';
    title.setAttribute('aria-label', title.placeholder);
    options.append(title, socialButton('核对文献', () => review({action: 'publish-article',
      data: publication(title.value), commit: '向全公会发表', target: `《${title.value || '无题'}》`,
      effect: '以你的名义发表。公会现在和未来的成员都能阅读，不可收回或修改。不开放游客阅读，也不签承诺。'})));
    title.focus();
  });
  choice('用作说明', async () => {
    const list = text('div', '', 'stack');
    const search = text('form', '', 'trails');
    const keyword = text('input', '');
    keyword.placeholder = '按当前说明找随身物件';
    keyword.setAttribute('aria-label', keyword.placeholder);
    search.append(keyword, text('button', '查找'));
    options.append(socialButton('我的自述', async () => {
      const profile = await full('profile', {member_id: member});
      review(description('self', profile));
    }), search, list);
    const find = () => relatedPage(list, 'objects', {keyword: proseInput(keyword.value.trim()) || undefined}, ({object_id}) => {
      const choose = socialButton(`唯一物 · ${object_id}`, async () => {
        const obj = await full('object', {object_id});
        if (!choose.isConnected) return;
        if (!obj.held || obj.object_id !== object_id) throw Error('请重新核对随身物件。');
        review(description(object_id, obj));
      });
      return choose;
    }, '没有找到随身物件。');
    search.onsubmit = event => { event.preventDefault(); run(async () => { await find(); }); };
    await find();
  });
  choice('签作承诺', () => review(signature()));
}

export function publication(title) {
  return {title: title || undefined, share_with_guild: true};
}

function description(describe, object) {
  const self = describe === 'self';
  return {action: 'send', data: {describe}, commit: self ? '署名公开自述' : '署名公开说明',
    target: self ? '我的自述' : `唯一物 ${describe} · ⟬${object.mark}⟭`,
    previous: self && object?.bio ? {body: object.bio, author_id: member} : object?.description,
    effect: '以你的名义替换当前说明。历次说明在原文消逝前全公会可读。不签承诺。' + (self ? '' : '物件不转手。以后的持有人可以改写说明。')};
}

function signature(scope = {}) {
  const audience = scope.space_id ? `空间 ${scope.space_id} 现在和未来的成员` : '全公会现在和未来的成员';
  return {action: 'make-promise', data: scope, commit: scope.space_id ? '在空间签署承诺' : '公开签署承诺',
    target: '独立承诺',
    effect: `以你的名义签署，${audience}可读。签署不可撤回。不付款，不设担保。`};
}

export function newPromise(scope, done) {
  const dialog = sheet('写下承诺');
  dialog.classList.add('parchment','contract');
  const here = readingHere();
  const input = text('textarea', '');
  input.setAttribute('aria-label', '承诺正文');
  input.rows = 7;
  dialog.append(input, socialButton('核对承诺', () => confirmUse({dialog, here, body: proseInput(input.value)}, signature(scope), done)));
  input.focus();
}

// Freeze the exact intent on a separate sheet. Going back discards it, including
// its audience. Only the final button can enter the runtime's keyed write path.
function confirmUse({dialog, here, body, label, event_id}, {action, data, target, commit, effect, previous}, done) {
  if (!dialog.open || !here()) return;
  if (!body.trim() || !body.isWellFormed()) throw Error('请检查正文是否完整。');
  const content = event_id ? {original_id: event_id} : action === 'make-promise' ? {statement: body} : {body};
  const review = sheet('最后核对');
  const back = review.querySelector('.sheetHead button');
  back.textContent = '取消';
  const decide = text('button', commit);
  review.append(text('small', `我 · ${member}　公会 · ${localOrigin.split(':')[1]}`), text('h3', target),
    text('small', label ? `同一份原文 · ${label}` : '新作 · 不关联旧原文'), manuscript(body));
  if (previous) {
    const old = text('details', '');
    old.append(text('summary', `将替换的说明 · ${previous.author_id}`), manuscript(previous.body));
    review.append(old);
  }
  review.append(text('p', effect));
  if (!done) review.append(text('p', '只用完整正文。不带原收件人、通信记录、附件、财物、签名或授权。写在正文里的姓名、私事和引用也会被读到。', 'useWarning'));
  review.append(decide);
  review.oncancel = e => { if (back.disabled || pending) e.preventDefault(); };
  back.onclick = () => { if (!pending) review.close(); };
  decide.onclick = () => run(async () => {
    if (decide.disabled || !review.open || !dialog.open || !here()) return;
    decide.disabled = back.disabled = true;
    try {
      // Access can lapse while the reader is deciding. This check never runs on
      // an uncertain retry: that must ask for the original receipt with the same key.
      if (event_id) {
        const page = await api('uses', {event_id, page_size: 1});
        if (!review.open || !dialog.open || !here()) return;
        if (!page.items.length) throw Error('原文已不可用，请重新打开。');
      }
      return await write(action, {...data, ...content}, async receipt => {
        review.close();
        dialog.close();
        if (done) await done(receipt);
        const result = receipt.unchanged ? '内容未变，请查看原有记录' : receipt.queued ? '已排队' :
          receipt.published === false ? '本次未公开' : `已${commit}`;
        const lifetime = receipt.original_expires_at ? ` · 复用不续期，原文将于 ${date(receipt.original_expires_at)} 消逝` : '';
        const note = `${result} · 收据 ${receipt.event_id}${lifetime}`;
        if (!done && here()) {
          const after = sheet(result);
          after.append(text('small', note));
          if (event_id) {
            const list = text('div', '', 'stack useHistory');
            after.append(text('h3', '同一份原文 · 我仍能读到的记录'), list);
            await uses(list, event_id);
          }
        }
        return note;
      });
    } finally {
      back.disabled = false;
      back.textContent = '返回';
    }
  });
}
