// All panels share one signed session, cancellable read and pending write.
import {$, bindObjects, text} from './ui.js';
import {PAGE_WINDOW} from './api-generated.js';
import {loadMember} from './identity.js';
import {memberSession} from './transport.js';
import {expand, deliver} from './originals.js';
import {explain} from './errors.js';

export {active, api, finish, hold, member, notice, pending, preview, remember, run, socialButton, write};

let closePreview;
export function bindErrors(onUnauthorized) {
  closePreview = onUnauthorized;
}

export async function openSession(value, password) {
  const identity = await loadMember(value, password);
  if (session) clearIdentity();
  session = memberSession(identity);
  return session.origin;
}

export function sessionOrigin() {
  return session.origin;
}

// Readers may outlive a login. Bind their actions to this session, not just a reusable member ID.
export function readingHere() {
  const login = session, author = member, origin = localOrigin;
  return () => Boolean(origin && login === session && author === member && origin === localOrigin);
}
export let localOrigin;
// Full IDs in the editor are local unless a copied reference carries its origin.
const object = /⟬⟬|⟭⟭|⟬([DUVMFQZzOS])(?::([0-7][0-9a-f]{15}:[0-7][0-9a-f]{15}):)?([0-7][0-9a-f]{15})(?::([LI]?[1-9][0-9]{0,15}(?:-[1-9][0-9]{0,15})?|[_\p{ID_Start}]\p{ID_Continue}*))?⟭|[⟬⟭\0]/gu;
export function proseInput(value) {
  return value.replace(object, (raw, kind, origin, id, paragraph) => {
    if (raw.length === 2) return raw[0];
    if (['Z', 'z'].includes(kind) && !origin) throw Error('请粘贴标记的完整地址。');
    const located = kind === 'M' ? /^(?:I?[1-9]\d*|L[1-9]\d*(?:-[1-9]\d*)?)$/ : /^[1-9]\d*$/;
    const valid = kind === 'Q' ? /^[_\p{ID_Start}]\p{ID_Continue}*$/u.test(paragraph) :
      ['D', 'M', 'F'].includes(kind) && located.test(paragraph);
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
  active?.controller.abort();
  clearIdentity();
}

function clearIdentity() {
  pages.clear();
  member = null;
  localOrigin = null;
  bindObjects(null);
  document.querySelectorAll('dialog.objectReader').forEach(box => box.close());
  session?.close();
  session = null;
}

export async function loadLobby(inspect) {
  const me = await api('lobby');
  member = me.member_id;
  const {node_id, guild_id} = me;
  localOrigin = `${node_id}:${guild_id}`;
  bindObjects((kind, node, guild, id, badge, paragraph) => {
    if (kind === 'Z') return notice(`标记，没有所属公会。可转引：${badge.title}`);
    if (node !== node_id || guild !== guild_id) return notice(`外会对象，未联网。可转引：${badge.title}`);
    run(() => inspect(kind, id, badge, paragraph));
  });
  pages.clear();
  return me;
}

let session, member, active, pending;
const main = document.querySelector('main');
const pages = new Map();

function notice(text) {
  const status = [...document.querySelectorAll('.objectReader[open] .readerStatus')].at(-1);
  if (status) {
    status.textContent = text;
    if (pending && text) status.append(socialButton('原样重试', pending));
  }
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
  op.sheet?.removeAttribute('aria-busy');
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
    op.sheet = [...document.querySelectorAll('.objectReader[open]')].at(-1);
    if (op.sheet) return op.sheet.setAttribute('aria-busy', 'true');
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

async function api(action, data = {}) {
  const amount = $('readAmount')?.value.trim();
  const unread = action === 'unread';
  if (!amount || action === 'receipt' || (!unread && !('before' in data)) || data.page_size || data.before) return request(action, data);
  let left = /^(全部|all)$/i.test(amount) ? Infinity : Number(amount);
  if (left !== Infinity && (!Number.isSafeInteger(left) || left < 1)) throw Error('请填写正整数或「全部」');
  const query = {...data}, seen = new Set();
  const position = unread ? 'next_after_id' : 'next_before';
  let result;
  for (;;) {
    const page = await request(action, {...query, page_size: Math.min(left, PAGE_WINDOW)});
    left -= page.items.length;
    const cursor = page[position];
    if (!result) {
      result = page;
      if (unread && page.room_tail_id) query.through_id ??= page.room_tail_id;
    } else {
      if (page.question_id !== result.question_id || page.room?.room_id !== result.room?.room_id)
        throw Error('来源发生变化，请重新查阅');
      result.items.push(...page.items);
      result[position] = cursor;
      if (unread) Object.assign(result, {remaining: page.remaining, more: page.more});
    }
    if (!cursor || left <= 0) return result;
    if (seen.has(cursor)) throw Error('续页位置没有前进');
    seen.add(cursor);
    query[unread ? 'after_id' : 'before'] = cursor;
  }
}

export async function full(action, data) {
  const op = active;
  const read = (name, query) => {
    op.controller.signal.throwIfAborted();
    return request(name, query);
  };
  return expand(read, action, data, await api(action, data));
}

async function request(action, data, key, upload) {
  const op = active;
  const signal = AbortSignal.any([op.controller.signal, AbortSignal.timeout(15000)]);
  const login = session;
  const {response, result} = await session.request(action, data, key, signal, upload).catch(error => {
    if (action === 'say') throw Error('无法确认这句话是否递达，请勿重发。');
    throw error;
  });
  if (action === 'say' && (response.status >= 500 || response.status === 408 || signal.aborted))
    throw Error('无法确认这句话是否递达，请勿重发。');
  // Even a response already buffered when navigation cancelled cannot mutate the next view or pending write.
  signal.throwIfAborted();
  if (login !== session || (response.ok && localOrigin && result?.node_id &&
      `${result.node_id}:${result.guild_id}` !== localOrigin)) throw Error('身份或公会已变化，请重新登录。');
  if (response.status === 429) throw Error('请求过于频繁，请稍后原样重试');
  if (response.status >= 500) throw Error('服务暂不可用，请稍后重试');
  if (!response.ok) {
    if (key && !pending?.uncertain && result.outcome === 'rejected') pending = null;
    if (response.status === 401) {
      pages.clear();
      if (op.preview && !$('pageStatus').hidden) closePreview();
    }
    return explain(action, data, result);
  }
  if (key && (response.status !== 200 || result?.error || result?.outcome === 'unknown')) throw Error('未收到有效收据');
  return result;
}

function write(action, data, done, key = crypto.randomUUID()) {
  lock();
  pages.clear();
  const login = session;
  pending = async () => {
    if (session !== login) throw Error('身份已变化，不能代为重试。');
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

function socialButton(label, action) {
  const button = text('button', label, 'quiet');
  button.onclick = () => run(action);
  return button;
}
