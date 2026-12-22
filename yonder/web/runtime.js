// All panels share one signed session, cancellable read and pending write.
import {$, text} from './ui.js';
import {loadMember} from './identity.js';

export {active, api, finish, hold, member, notice, pageRead, pending, preview, remember, run, socialButton, write};

let closePreview, invalidateReview, invalidateSource;
export function bindErrors(onUnauthorized, onReviewChanged, onMissingSource) {
  closePreview = onUnauthorized;
  invalidateReview = onReviewChanged;
  invalidateSource = onMissingSource;
}

export async function openSession(value, password) {
  session = await loadMember(value, password);
}

export function closeSession() {
  session?.close();
}

export async function loadLobby() {
  const me = await api('lobby');
  member = me.member_id;
  pages.clear();
  remember('lobby', {tasks: me.tasks, chat: me.chat});
  return me;
}

export function unlockAfterReceipt() {
  active.exclusive = main.inert = false;
  $('progress').hidden = true;
}

const errors = {unauthorized: '密钥与公会不匹配或已失效', invalid_invite: '邀请码无效、已使用或已撤回',
  invite_unavailable: '该邀请已使用或已撤回，请刷新邀请记录',
  invalid_name: '请使用可见字符，不能使用成员 ID 格式', name_taken: '昵称已被租用，请换一个或留空加入',
  lease_changed: '租约已变化，请刷新昵称租约', too_early: '到期前最后 7 天才能续约',
  unread_changed: '未读位置已变化，请重新查看未读消息', invalid_members: '请填写其他公会成员的完整 ID',
  invalid_tags: '每组填写不同的可打印标签，不含空格。不能同时包含和排除同一标签；全选须填写标签。',
  invalid_language: '请使用语言代码，如 en 或 zh-Hans。',
  invalid_recipient: '请填写本公会其他成员的完整 ID', gift_limit: '超过赠予额度，请刷新「基本保障与赠予」',
  ubi_limit: '超过当前可领金额，请刷新额度', issuance_limit: '公会发行已达技术上限，未扣除权益',
  restricted: '操作受限，请到「个人菜单 → 举报与我的限制」查看原因、到期时间和 CLI 申诉方式',
  jury_unavailable: '公款和公众追加须有三名独立志愿者',
  insufficient_funds: '可用余额不足', state_changed: '状态已变化，请刷新并重新核对',
  expired: '本轮已超时或待接期已结束，请刷新详情并核对退款或罚押。重新接单需另行确认。',
  invalid_text: '请核对文本长度，不能只含空白', idempotency_conflict: '请求与旧收据不符，请核对原始输入'};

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

async function api(action, data = {}, key) {
  const op = active;
  const signal = AbortSignal.any([op.controller.signal, AbortSignal.timeout(15000)]);
  let {response, result} = await session.request(action, data, key, signal);
  if (response.status === 429 && ('evidence_id' in data || action === 'relay' || data.body?.part || data.criteria?.part || 'body_offset' in data)) {
    await new Promise(resolve => setTimeout(resolve, 250));
    ({response, result} = await session.request(action, data, key, signal));
  }
  // Even a response already buffered when navigation cancelled cannot mutate the next view or pending write.
  signal.throwIfAborted();
  if (response.status === 429) throw Error('请求过于频繁，请稍后原样重试');
  if (response.status >= 500) throw Error('服务暂不可用，请稍后重试');
  if (!response.ok) {
    if (key) pending = null;
    if (response.status === 401) {
      pages.clear();
      if (op.preview && !$('pageStatus').hidden) closePreview();
    }
    if (action === 'post' && data.target_member_id && result.error === 'invalid_fields') {
      throw Error('请核对委托条款，指定成员须使用本公会其他成员的 ID。');
    }
    if (action === 'profile' && result.error === 'state_changed') throw Error('对方刚刚改写了自述，请重新打开档案。');
    if (['profile', 'article', 'article-relations'].includes(action) && result.error === 'not_found') return null;
    if (result.error === 'invalid_paragraph') throw Error('请核对来源段号。按原文空行分段，从 1 起。');
    if (action === 'show' && result.error === 'not_found') {
      pages.delete(`show:${data.task_id}`);
      $('detailPreview').hidden = true;
      throw Error('委托不存在或当前不可见，执行和待验收期间仅双方可查看。', {cause: 'task_hidden'});
    }
    if (action.includes('discuss') && result.error === 'not_found') {
      if (action === 'discussions') return null; // The article has left the library.
      if (action === 'mark-discussion') throw Error('该发言已不在未读中，请刷新本话题未读，核对其他端已确认的位置。');
      if (action === 'withdraw-discussion-post') throw Error('请核对发言是否仍可见且由本人发布。');
      if (key) throw Error('未发布。请刷新核对原文和回复对象是否仍可见。');
      throw Error('未找到话题或发言，请核对本公会的编号和查询类型。');
    }
    if ((action === 'message' || data.reply_to_id) && result.error === 'not_found') {
      throw Error('本会话中找不到原消息，请核对会话和消息编号。');
    }
    if (result.error === 'state_changed' && ['accept', 'dispute'].includes(action)) {
      invalidateReview(data.attempt_id);
      throw Error('本轮状态已变化，本次操作未生效。请刷新详情，核对异议或结案事件。');
    }
    if (action === 'publish-article' && data.citations?.some(link => link.cite_post_id) &&
        ['not_found', 'invalid_fields'].includes(result.error)) {
      throw Error('未发布。请重新预览引用，核对来源是否已撤下、发言是否属于这篇文献。');
    }
    if (['publish-article', 'withdraw-article', 'article-access'].includes(action) && result.error === 'not_found') {
      if (data.article_id) invalidateSource(data.article_id);
      throw Error('文献不存在或已撤下，请重新搜索或检查引用 ID。');
    }
    throw Error(errors[result.error] || `${result.error}: ${result.hint}`);
  }
  if (['show', 'restrictions', 'reports', 'failures'].includes(action) && !data.evidence_id) {
    async function complete(value) {
      if (!value || typeof value !== 'object') return;
      for (const [field, {evidence_id, size}] of Object.entries(value.evidence_refs ?? {})) {
        let offset = 0;
        const parts = [];
        while (offset < size) {
          const part = await api(action, {...data, evidence_id, evidence_offset: offset});
          if (part.evidence_id !== evidence_id || part.body_bytes !== size || part.body_offset !== offset || !part.body_part)
            throw Error('证据不完整，请重新读取');
          parts.push(part.body_part);
          offset += new Blob([part.body_part]).size;
        }
        if (offset !== size) throw Error('证据不完整，请重新读取');
        value[field] = parts.join('');
      }
      delete value.evidence_refs;
      for (const child of Object.values(value)) await complete(child);
    }
    await complete(result);
  }
  return result;
}

export function snoozeForm(action, target, refresh) {
  const form = document.createElement('form');
  const label = text('label', '延后秒数（须在截止前恢复）');
  const input = document.createElement('input');
  Object.assign(input, {type: 'number', min: '1', required: true});
  label.append(input);
  form.append(label, text('button', '延后提醒'));
  form.onsubmit = event => {
    event.preventDefault();
    run(() => write(action, {...target, snooze_seconds: input.valueAsNumber}, async receipt => {
      await refresh();
      return `已延后至 ${receipt.snoozed_until} · 收据 ${receipt.event_id}`;
    }));
  };
  return form;
}

// One read lifetime, including live conversations. Never display a partially fetched original.
export async function originals(action, data, signal) {
  const read = signal ? (name, query) => chatRead(name, query, signal) : api;
  const page = await read(action, data);
  if (!page) return null;
  const items = page.post ? [page.post] : page.opening ? [page.opening, ...page.items] : page.items ?? [page];
  const reads = [];
  for (const [body_field, size] of Object.entries(page.deferred ?? {})) {
    const {task_id, version} = page;
    const target = body_field === 'criteria' ? page : page.terms.communication;
    reads.push([target, body_field, size, 'show', 'task_id', {task_id, version, body_field}]);
  }
  delete page.deferred;
  for (const item of items) {
    if (!('body_bytes' in item)) continue;
    const {body_bytes, bio_id, member_id, message_id, article_id, post_id} = item;
    const route = post_id ? ['discussion-post', 'post_id', {post_id}] :
      article_id ? ['article', 'article_id', item.paragraph ? {article_id, paragraph: item.paragraph} : {article_id}] :
      bio_id ? ['profile', 'bio_id', {member_id, bio_id}] :
      ['message', 'message_id', {room_id: (page.room ?? page).room_id, message_id}];
    reads.push([item, bio_id ? 'bio' : 'body', body_bytes, ...route]);
    delete item.body_bytes;
  }
  for (const [item, field, body_bytes, name, ref, query] of reads) {
    const parts = [];
    let offset = 0;
    while (offset < body_bytes) {
      const part = await read(name, {...query, body_offset: offset});
      if (!part) return null;
      if (part[ref] !== query[ref] || part.body_offset !== offset ||
          part.body_bytes !== body_bytes || !part.body_part) throw Error('原文不完整，请重新读取');
      parts.push(part.body_part);
      offset += new Blob([part.body_part]).size;
    }
    if (offset !== body_bytes) throw Error('原文不完整，请重新读取');
    item[field] = parts.join('');
  }
  return page;
}

async function deliver(action, data, key) {
  const original = ['chat', 'dm', 'send', 'publish-profile', 'publish-article', 'discuss', 'reply-discussion', 'post', 'report', 'submit', 'abandon', 'dispute', 'appeal', 'appeal-restriction'].includes(action);
  if (!original || new Blob([JSON.stringify(data)]).size <= 65536) {
    return api(action, data, key);
  }
  const field = action === 'post' ? 'criteria' : 'body';
  const bytes = new TextEncoder().encode(data[field]);
  const hash = await crypto.subtle.digest('SHA-256', bytes);
  const sha256 = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
  let offset = 0;
  while (true) {
    const part = btoa(String.fromCharCode(...bytes.subarray(offset, offset + 45 * 1024)));
    const result = await api(action, {...data, [field]: {bytes: bytes.length, sha256, offset, part}}, key);
    if (result.event_id) return result;
    const next = result.body_offset;
    if (!Number.isInteger(next) || next <= offset || next >= bytes.length) throw Error('发送中断');
    offset = next;
    $('progress').textContent = `正在发送原文 · ${Math.floor(100 * offset / bytes.length)}%`;
  }
}

function write(action, data, done, key = crypto.randomUUID()) {
  lock();
  pages.clear();
  pending = async () => {
    const receipt = await deliver(action, data, key);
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
    remember(key, action === 'lobby' ? {tasks: page.tasks, chat: page.chat} : page);
    $('pageStatus').hidden = true;
  }
  paint(page, false);
}

function socialButton(label, action) {
  const button = text('button', label, 'quiet');
  button.onclick = () => run(action);
  return button;
}
