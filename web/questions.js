// A question is a recipe, not the page of answers a particular reader saw.
import {hex, text} from './ui.js';
import {api, localOrigin, mailEpoch, proseInput, run, socialButton, write} from './runtime.js';
import {sheet} from './sheet.js';
import {carry, pickMember, relatedPage} from './related.js';
import {ID_PATTERN} from './api-generated.js';

const names = {search: '文献', people: '居民', mentions: '同时提到', relations: '关系', find: '寻找',
  'article-relations': '修订', issues: '告示', promises: '承诺', clauses: '条款', ask: '关联查询'};
const frame = (kind, id, role) => `\0{${kind}:${localOrigin}:${id}${role ? ':' + role : ''}}`;

// Only the filters from the submitted search, never the next cursor or the edited form.
export function ask(action, {before, page_size, ...filters}, label = '把这次查找变成问题') {
  const button = socialButton(label, () => preview(button, action, filters));
  button.type = 'button';
  button.classList.add('ask');
  return button;
}

async function questionId(definition) {
  const digest = new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(definition)));
  digest[0] &= 127;
  return hex(digest.slice(0, 8));
}

async function preview(origin, action, filters, dependencies = []) {
  const definition = JSON.stringify([action, Object.fromEntries(Object.keys(filters).sort().map(key => [key, filters[key]]))]);
  const question_id = await questionId(definition);
  if (!origin.isConnected || origin.closest('dialog:not([open])')) return;
  const query = {question_id, questions: [...dependencies, definition]};
  const result = await api('answers', query);
  if (!origin.isConnected || origin.closest('dialog:not([open])')) return;
  const dialog = sheet('问题 · ' + names[action]);
  return showQuestion(dialog, query, result);
}

function terms(definition) {
  const [action, args] = JSON.parse(definition);
  const parts = [names[action] || action];
  if (args.sql) parts.push(args.sql);
  if (args.relation_id) parts.push(frame('K', args.relation_id));
  for (const b of args.bindings ?? []) parts.push(`${b.name}=${b.value}`);
  if (args.targets) parts.push(...args.targets);
  if (args.focus) parts.push(args.focus);
  if (args.article_id) parts.push(frame('D', args.article_id));
  if (args.issue_id) parts.push(frame('I', args.issue_id));
  if (args.subject_promise_id) parts.push(frame('V', args.subject_promise_id));
  if (args.scope?.article_id) parts.push(`范围 ${frame('D', args.scope.article_id)}`);
  if (args.keyword) parts.push(`关键词：${args.keyword}`);
  if (args.skill) parts.push(`技能：${args.skill}`);
  if (args.mine) parts.push('只看答题人自己发表的');
  if (args.closed) parts.push('已关闭');
  if (args.outstanding) parts.push('未结束');
  return parts.join('　');
}

// Share only on an explicit choice of audience. A private enclosure does not register anything.
function letter() {
  const mail = text('form', '', 'stack questionMail');
  mail.hidden = true;
  const recipient = text('input', '');
  recipient.placeholder = '收信人的成员 ID';
  recipient.setAttribute('aria-label', recipient.placeholder);
  recipient.pattern = ID_PATTERN;
  recipient.required = true;
  const note = text('textarea', '');
  note.placeholder = '附句话（可选）';
  note.setAttribute('aria-label', note.placeholder);
  mail.append(recipient, pickMember(recipient), note, text('small', '收信人能看到全部条件，包括关键词和所依赖的问题。不会附上答案。服务端可读。'), text('button', '确认寄出问题'));
  return {mail, recipient, note};
}

function share(panel, result, role, definitions, draft, mentions) {
  const {question_id, registered} = result;
  const ref = frame('Q', question_id, role);
  const actions = text('div', '', 'trails');
  const {mail, recipient, note} = draft;
  mail.onsubmit = event => {
    event.preventDefault();
    const member_id = recipient.value;
    const body = (note.value ? note.value + '\n' : '') + ref;
    run(async () => {
      if (note.value.includes('\0') || !body.isWellFormed()) throw Error('请核对附言中的字符。');
      if (!confirm(`将问题（${role || '完整记录'}）和附言私信寄给 ${member_id}？`)) return;
      const mail_epoch = await mailEpoch();
      if (!mail.isConnected || mail.closest('dialog:not([open])')) return;
      return write('send', {member_id, body, mail_epoch, enclosures: definitions.length ? definitions : undefined}, receipt => {
        mail.reset();
        mail.hidden = true;
        return `问题已寄给 ${member_id} · 收据 ${receipt.event_id}`;
      });
    });
  };
  const send = text('button', '私信分享', 'quiet');
  send.onclick = () => { mail.hidden = !mail.hidden; if (!mail.hidden) recipient.focus(); };
  actions.append(send);
  if (registered) {
    actions.append(text('small', ref));
    if (mentions) actions.append(mentions(role));
    carry(actions, 'Q', question_id, role);
  } else {
    const publish = socialButton('向公会公开问题', () => {
      if (!confirm('将以下查找条件、关键词和依赖的问题永久公开给本公会成员？不会公开附言、答案或授予权限。\n\n' +
        definitions.join('\n'))) return;
      return write('register-question', {definitions}, async receipt => {
        const dialog = panel.closest('dialog[open]');
        if (dialog) {
          const next = {question_id: receipt.question_id, role};
          const registered = await api('answers', next);
          if (dialog.open) {
            dialog.replaceChildren(dialog.querySelector('.sheetHead'));
            await showQuestion(dialog, next, registered, undefined, draft);
          }
        }
        return '问题已公开。现在可以复制引用或写进正文。';
      });
    });
    publish.classList.add('publishQuestion');
    actions.append(publish);
  }
  panel.replaceChildren(actions, mail);
}

function addTarget(dialog, targets) {
  const pick = text('div', '', 'stack');
  const form = text('form', '', 'trails');
  const input = text('input', '');
  input.placeholder = '搜文献，或粘贴对象引用';
  input.setAttribute('aria-label', input.placeholder);
  form.append(input, text('button', '查找', 'quiet'));
  const list = text('div', '', 'stack');
  function candidate(label, ref) {
    const button = socialButton(label, () => preview(button, 'mentions', {targets: [...targets, ref].sort()}));
    button.disabled = targets.includes(ref);
    return button;
  }
  function search() {
    const keyword = input.value.trim();
    if (keyword.startsWith('⟬')) {
      const ref = proseInput(keyword);
      if (!/^\0\{[DUIVHKAQZ]:[^{}]+\}$/.test(ref)) throw Error('请粘贴一个公开对象的引用。');
      list.replaceChildren(candidate('同时提到 ' + keyword, ref));
    } else return relatedPage(list, 'search', {keyword: keyword || undefined},
      a => candidate(a.title || a.article_id, frame('D', a.article_id)), '没有找到文献。');
  }
  form.onsubmit = event => { event.preventDefault(); run(async () => { await search(); }); };
  const issues = socialButton('选告示', async () => {
    await relatedPage(list, 'issues', {}, a => candidate(a.title || a.issue_id, frame('I', a.issue_id)), '没有开放的告示。');
  });
  issues.type = 'button';
  form.append(issues);
  pick.append(form, list);
  const more = socialButton('再加一个提及条件', async () => { pick.hidden = !pick.hidden; if (!pick.hidden) await search(); });
  pick.hidden = true;
  dialog.append(more, pick);
}

async function publications(button, id, role, dependencies) {
  let before;
  do {
    const page = await api('relations', {before});
    const relation = page.items.find(r => !r.creator_id && r.title === '发表');
    if (relation) return preview(button, 'find', {
      bindings: [{name: role !== '原件' ? '作者' : '文献', value: frame('Q', id, role)}], relation_id: relation.relation_id,
    }, dependencies);
    before = page.next_before;
  } while (before);
  return '没有找到公会的发表关系。';
}

// Received questions have no local preview. Recover only their private inputs,
// not every enclosure in the letter or a Q mentioned in a search keyword.
async function privateConditions(result) {
  const definitions = [], seen = new Set([result.question_id]);
  async function visit({definition}) {
    const [action, args] = JSON.parse(definition);
    const inputs = new Set();
    // A binding consumes a column; a FROM/JOIN source consumes the whole question.
    for (const {value} of args.bindings ?? []) {
      const projection = /^\0\{Q:([^:]+:[^:]+):([^:]+):[^:}]+\}$/.exec(value);
      if (projection?.[1] === localOrigin) inputs.add(projection[2]);
    }
    if (action === 'ask') {
      const sources = /'(?:''|[^'])*'|\b(?:FROM|JOIN)\s+\0\{Q:([^:]+:[^:]+):([^:}]+)\}/giu;
      for (const [, origin, id] of args.sql.matchAll(sources)) {
        if (origin === localOrigin) inputs.add(id);
      }
    }
    for (const id of inputs) {
      if (seen.has(id)) continue;
      seen.add(id);
      const dependency = await api('question', {question_id: id});
      if (dependency.enclosed) await visit(dependency);
    }
    definitions.push(definition);
  }
  await visit(result);
  return definitions;
}

export async function showQuestion(dialog, query, result, mentions, draft = letter()) {
  const definitions = result.registered ? [] : query.questions ?? await privateConditions(result);
  const [action, args] = JSON.parse(result.definition);
  const description = text('div', '', 'questionTerms');
  const conditions = definitions.length ? definitions : [result.definition];
  // A local preview isn't addressable by another sheet. Point back to its step instead.
  const steps = await Promise.all(conditions.slice(0, -1).map(questionId));
  if (!dialog.open) return;
  for (const [index, d] of conditions.entries()) {
    const summary = terms(d).replace(/\0\{Q:([^:]+:[^:]+):([^:}]+)(?::([^}]+))?\}/g, (ref, origin, id, role) => {
      const step = steps.indexOf(id);
      return origin !== localOrigin || step < 0 ? ref : `第 ${step + 1} 步的「${role || '完整记录'}」`;
    });
    description.append(text('pre', steps.length ? `${index + 1}. ${summary}` : summary));
  }
  const whole = text('small', '\n完整记录 ' + frame('Q', result.question_id));
  if (result.registered) description.lastChild.append(whole);
  const exact = text('details', '', 'address');
  exact.append(text('summary', '核对完整条件'), text('small', conditions.join('\n')));
  description.append(exact);
  description.append(text('small', '每次打开都按阅读者此刻的权限重新查找。' + (result.registered ? '条件已公开。' : '条件尚未公开。')));
  dialog.append(description);
  if (action === 'mentions' && !args.scope && !args.targets.some(t => t.startsWith('\0{M:'))) addTarget(dialog, args.targets);
  const roles = text('div', '', 'trails roles');
  const sharing = text('div', '');
  const list = text('div', '', 'answers');
  dialog.append(roles, sharing, list);
  function display(page, request) {
    roles.replaceChildren();
    for (const role of [undefined, ...result.roles]) {
      const button = socialButton(role || '完整记录', async () => {
        const next = {...query, role};
        display(await api('answers', next), next);
      });
      button.setAttribute('aria-pressed', String(role === request.role));
      roles.append(button);
    }
    whole.hidden = !request.role;
    share(sharing, result, request.role, definitions, draft, mentions);
    list.replaceChildren();
    function append(part) {
      for (const row of part.items) {
        const card = text('div', '', 'panel entry');
        card.append(text('p', row.bindings.map(b => `${b.name}：${b.value}`).join('　')));
        card.append(text('small', `出处 ${row.source}`));
        if (row.witnesses) card.append(text('small', '依此找到 ' + row.witnesses.join('　')));
        list.append(card);
      }
      if (!part.items.length) list.append(text('p', '暂未找到符合条件的记录。'));
      if (part.next_before) {
        const more = socialButton('继续阅读', async () => {
          const next = await api('answers', {...request, before: part.next_before});
          more.remove();
          append(next);
        });
        list.append(more);
      }
    }
    append(page);
  }
  display(result, query);
  for (const role of result.roles) {
    const kind = result.columns?.find(column => column.name === role)?.kind;
    const work = role === '原件' && (!kind || kind === '*' || kind === 'D');
    const author = ['作者', '居民'].includes(role) && (!kind || kind === 'U');
    if (!work && !author) continue;
    const label = work ? '这些文献是谁写的？' : '他们还发表过什么？';
    const follow = socialButton(label, () => publications(follow, result.question_id, role, definitions));
    follow.classList.add('followQuestion');
    dialog.insertBefore(follow, list);
  }
}
