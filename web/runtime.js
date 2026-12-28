// All panels share one signed session, cancellable read and pending write.
import {$, bindObjects, text} from './ui.js';
import {loadMember} from './identity.js';
import {memberSession} from './transport.js';
import {expand, deliver} from './originals.js';
import {explain} from './errors.js';

export {active, api, finish, hold, member, notice, pageRead, pending, preview, remember, run, socialButton, write};

let closePreview, invalidateSource;
export function bindErrors(onUnauthorized, onMissingSource) {
  closePreview = onUnauthorized;
  invalidateSource = onMissingSource;
}

export async function openSession(value, password) {
  const identity = await loadMember(value, password);
  session?.close();
  session = memberSession(identity);
  return session.origin;
}

export function sessionOrigin() {
  return session.origin;
}

let localOrigin;
// Full IDs in the editor are local unless a copied reference carries its origin.
const object = /⟬⟬|⟭⟭|⟬([DUIVHMKAQ])(?::([0-7][0-9a-f]{15}:[0-7][0-9a-f]{15}):)?([0-7][0-9a-f]{15})(?::([LI]?[1-9][0-9]{0,15}(?:-[1-9][0-9]{0,15})?|[_\p{ID_Start}]\p{ID_Continue}*))?⟭|[⟬⟭\0]/gu;
export function proseInput(value) {
  return value.replace(object, (raw, kind, origin, id, paragraph) => {
    if (raw.length === 2) return raw[0];
    const located = kind === 'M' ? /^(?:I?[1-9]\d*|L[1-9]\d*(?:-[1-9]\d*)?)$/ : /^[1-9]\d*$/;
    const valid = kind === 'Q' ? /^[_\p{ID_Start}]\p{ID_Continue}*$/u.test(paragraph) :
      ['D', 'M'].includes(kind) && located.test(paragraph);
    if (!kind || /^0{16}$/.test(id) || (paragraph && !valid)) {
      throw Error('请核对引用的完整编号和位置。原样写出括号请双写。');
    }
    if (paragraph && kind !== 'Q') {
      const [first, last = first] = paragraph.replace(/^[LI]/, '').split('-').map(Number);
      if (last < first || last > 1e15) throw Error('请核对引用的位置和行号顺序。');
    }
    if (!localOrigin) throw Error('请先确认当前公会。');
    return `\0{${kind}:${origin ?? localOrigin}:${id}${paragraph ? ':' + paragraph : ''}}`;
  });
}

export function closeSession() {
  localOrigin = null;
  bindObjects(null);
  document.querySelectorAll('dialog.objectReader').forEach(box => box.close());
  session?.close();
}

// Select only within the authorized original. List items and table data rows
// share a 1-based ordinal; fenced examples are not items.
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

export async function loadLobby() {
  const me = await api('lobby');
  member = me.member_id;
  const {node_id, guild_id} = me;
  localOrigin = `${node_id}:${guild_id}`;
  bindObjects((kind, node, guild, id, badge, paragraph) => {
    const reference = badge.title;
    if (node !== node_id || guild !== guild_id) return notice(`外会对象，未联网。可转引：${reference}`);
    const [action, field] = {D: ['article','article'], U: ['profile','member'], M: ['message','message'],
      Q: ['answers','question'], K: ['relation','relation'], A: ['assertion','assertion'],
      I: ['issue','issue'], V: ['promise','promise'], H: ['clause','clause']}[kind] ?? [];
    if (!action) return notice('原件不可用。');
    run(async () => {
      const query = {[field + '_id']: id};
      const selection = kind === 'M' && paragraph && /^[LI]/.test(paragraph);
      if (kind === 'Q' && paragraph) query.role = paragraph;
      else if (paragraph && !selection) query.paragraph = Number(paragraph);
      const result = await full(action, query);
      if (!result) return '原件不可用。';
      if (!badge.isConnected) return;
      const item = kind === 'Q' ? {body: questionBody(result, paragraph)} : result.items?.[0] ?? result;
      if (selection) item.body = selectMessage(item.body, paragraph);
      if (kind === 'K') item.body = `${item.creator_id ? '定义者 ' + item.creator_id : '公会记录'}\n` +
        item.roles.map(role => `${role.name}：${role.kind}`).join('\n');
      if (kind === 'A') item.body = `声明者 ${item.author_id}\n${item.statement}`;
      const dialog = document.createElement('dialog');
      dialog.className = 'objectReader';
      const close = text('button', '关闭');
      close.onclick = () => dialog.close();
      dialog.onclose = () => dialog.remove();
      dialog.append(close, text('h3', item.title ?? item.name ?? badge.textContent), text('small', `转引：${reference}`),
        text('pre', item.withdrawn ? '已撤下' : item.body ?? item.statement ?? item.template ?? item.bio ?? ''));
      if (kind === 'Q') answers(dialog, query, result);
      document.body.append(dialog);
      dialog.showModal();
    });
  });
  pages.clear();
  remember('lobby', {issues: me.issues, chat: me.chat});
  return me;
}

export function unlockAfterReceipt() {
  active.exclusive = main.inert = false;
  $('progress').hidden = true;
}

let session, member, active, pending;
const main = document.querySelector('main');
const pages = new Map();

function notice(text) {
  $('message').textContent = text;
  $('notice').hidden = !text;
}

// Navigation supersedes reads, never a write awaiting confirmation.
function lock() {
  active.exclusive = true;
  main.inert = true;
}

function finish(op) {
  if (active !== op) return;
  active = null;
  clearTimeout(op.delay);
  op.controller.abort();
  for (const node of op.held) node.inert = false;
  main.removeAttribute('aria-busy');
  main.inert = Boolean(pending);
  $('retry').hidden = !pending;
  $('progress').hidden = true;
  if (op.preview && !$('pageStatus').hidden) {
    $('pageStatus').textContent = op.cached ? '上次查看的内容 · 未能更新，请重新打开' : '未加载完成，请重新打开';
  }
}

// Only pause the forms a read is about to replace, not the navigation bar.
function hold(...ids) {
  for (const id of ids) {
    $(id).inert = true;
    active.held.add($(id));
  }
}

async function run(fn, exclusive = false) {
  if (active?.exclusive || (pending && fn !== pending)) return;
  if (active) finish(active);
  const op = active = {controller: new AbortController(), held: new Set()};
  if (exclusive || !member || pending) lock();
  main.setAttribute('aria-busy', 'true');
  $('retry').hidden = true;
  notice('');
  op.delay = setTimeout(() => {
    if (op.preview && !$('pageStatus').hidden) return;
    $('progress').textContent = op.exclusive ? '处理中…' : '加载中…';
    $('progress').hidden = false;
  }, 300);
  try {
    const message = await fn();
    if (active === op) notice(message || '');
  } catch (err) {
    if (active === op) notice(pending ? '操作结果未知，请勿刷新或重复发起。请恢复连接后原样重试。' : err.message);
  } finally {
    finish(op);
  }
}

// A thread owns its read lifetime. It must not borrow a foreground operation,
// lock the composer, change pending receipts or overwrite navigation errors.
export async function chatRead(action, data, lifetime) {
  const signal = AbortSignal.any([lifetime, AbortSignal.timeout(20000)]);
  const {response, result} = await session.request(action, data, undefined, signal);
  signal.throwIfAborted();
  if (response.status === 401) pages.clear();
  if (!response.ok) throw Error(result.error, {cause: response.status});
  return result;
}

export async function chatOriginals(query, items, lifetime) {
  const read = (action, data) => chatRead(action, data, lifetime);
  return expand(read, 'unread', query, items);
}

function api(action, data = {}) {
  return request(action, data);
}

export async function full(action, data) {
  const op = active;
  const read = (name, query) => {
    op.controller.signal.throwIfAborted();
    return request(name, query);
  };
  return expand(read, action, data, await read(action, data));
}

async function request(action, data, key, upload) {
  const op = active;
  const signal = AbortSignal.any([op.controller.signal, AbortSignal.timeout(15000)]);
  const {response, result} = await session.request(action, data, key, signal, upload).catch(error => {
    if (action === 'say') throw Error('无法确认这句话是否递达，请勿重发。');
    throw error;
  });
  if (action === 'say' && (response.status >= 500 || response.status === 408 || signal.aborted))
    throw Error('无法确认这句话是否递达，请勿重发。');
  // Even a response already buffered when navigation cancelled cannot mutate the next view or pending write.
  signal.throwIfAborted();
  if (response.status === 429) throw Error('请求过于频繁，请稍后原样重试');
  if (response.status >= 500) throw Error('服务暂不可用，请稍后重试');
  if (!response.ok) {
    if (key && (result.error === 'receipt_lost' || (!pending?.uncertain && response.status >= 400 && response.status < 500))) pending = null;
    if (response.status === 401) {
      pages.clear();
      if (op.preview && !$('pageStatus').hidden) closePreview();
    }
    return explain(action, data, key, result, {
      sourceMissing: invalidateSource,
    });
  }
  if (key && response.status !== 200) throw Error('未收到有效收据');
  return result;
}

function write(action, data, done, key = crypto.randomUUID()) {
  lock();
  pages.clear();
  pending = async () => {
    let receipt;
    try {
      receipt = await deliver(request, action, data, key);
    } catch (err) {
      if (pending) pending.uncertain = true;
      throw err;
    }
    pending = null;
    try {
      return await done(receipt);
    } catch {
      return `操作已成功，后续加载失败，请重新查看。收据 ${receipt.event_id}`;
    }
  };
  return pending();
}
$('retry').onclick = () => run(pending);
window.addEventListener('beforeunload', event => {
  if (pending) { event.preventDefault(); event.returnValue = true; }
});

// Bounded, document-only first pages. Never replay an account, a wallet or a cursor.
function remember(key, page) {
  const {account, wallet, ...snapshot} = page;
  pages.delete(key);
  pages.set(key, snapshot);
  if (pages.size > 24) pages.delete(pages.keys().next().value);
}

function preview(key) {
  const snapshot = pages.get(key);
  active.preview = true;
  active.cached = Boolean(snapshot);
  $('pageStatus').textContent = snapshot ? '上次查看的内容 · 正在更新…' : '加载中…';
  $('pageStatus').hidden = false;
  return snapshot;
}

async function pageRead(action, data, paint) {
  const key = action === 'lobby' ? action : JSON.stringify([action, data]);
  if (!data.before) paint(preview(key), true);
  const page = await api(action, data);
  if (!data.before) {
    remember(key, action === 'lobby' ? {issues: page.issues, chat: page.chat} : page);
    $('pageStatus').hidden = true;
  }
  paint(page, false);
}

function socialButton(label, action) {
  const button = text('button', label, 'quiet');
  button.onclick = () => run(action);
  return button;
}
