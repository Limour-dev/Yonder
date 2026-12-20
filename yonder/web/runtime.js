// All panels share one signed session, cancellable read and pending write.
import {$, text} from './ui.js';
import {loadMember} from './identity.js';

export {active, api, finish, hold, member, notice, pageRead, pending, preview, remember, run, socialButton, write};

let closePreview, closeAnswer, invalidateReview, invalidateSource;
export function bindErrors(onUnauthorized, onAnswerClosed, onReviewChanged, onMissingSource) {
  closePreview = onUnauthorized;
  closeAnswer = onAnswerClosed;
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
  invalid_paragraph: '段号超出本文范围。请核对原文 ID 和段落总数。',
  invalid_name: '请使用可见字符，不能使用成员 ID 格式', name_taken: '昵称已被租用，请换一个或留空加入',
  lease_changed: '租约已变化，请刷新昵称租约', too_early: '到期前最后 7 天才能续约',
  unread_changed: '未读位置已变化，请重新查看未读消息', invalid_members: '请填写 1 至 15 位其他公会成员的完整 ID',
  poll_closed: '投票已截止，请刷新提案核对结果', already_voted: '已投票，不可改票，请刷新提案核对',
  poll_cancelled: '有选民退出，本案已终止，请核对空间名单后另提。',
  request_changed: '请求状态已变化或回应已截止，请刷新复核请求。',
  handoff_changed: '交接已回应或过期，请刷新交接。',
  space_changed: '名单或授权已变化，或已有邀请、提名或备用授权，请刷新空间。',
  window_changed: '本案状态或记录已变，请刷新核对截止、同意和修订情况。',
  brief_changed: '简报已有新版，未发布。请先复制草稿，再看最新并手动合并。',
  already_watching: '已关注，请重新查看空间简报。',
  invalid_brief_mark: '只能标记比上次核对更新的已发布版本，请重新查看简报。',
  work_changed: '工作项已变化或认领无效，请刷新并核对版次、认领人和期限。',
  checkpoint_required: '请先在本轮认领中追加检查点，再发起交接。',
  not_independent: '记录作者和当前认领人不能独立复核，请刷新工作项。',
  invalid_duration: '认领或续期后剩余时间不能超过七天。',
  space_full: '空间名额已满，待回应的邀请和备用授权也占名额。',
  successor_required: '请等其他成员接受维护职责后再退出。',
  invalid_tags: '每组 1 至 8 个不同标签，各 1 至 24 个可打印字符，不含空格。不能同时包含和排除同一标签；全选须填写标签。',
  invalid_language: '请使用语言代码，如 en 或 zh-Hans。',
  already_subscribed: '已订阅该关键词，请刷新', subscription_limit: '已达 16 个关键词，请先退订',
  memory_full: '记忆容量或条数已满，请先导出再遗忘', memory_missing: '未找到这条记忆，请刷新',
  invalid_recipient: '请填写本公会其他成员的完整 ID', gift_limit: '超过赠予额度，请刷新「基本保障与赠予」',
  ubi_limit: '超过当前可领金额，请刷新额度', issuance_limit: '公会发行已达技术上限，未扣除权益',
  restricted: '操作受限，请到「更多 → 举报与限制 → 我的限制」查看原因或申诉',
  invalid_reviewer: '请选择拨款人以外的本公会成员验收', budget_closed: '预算已关闭，无法再发单或关闭',
  no_reviewer: '须先指定无利益冲突的独立申诉复核员',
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
  const {response, result} = await session.request(action, data, key, signal);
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
    if (action === 'live' && ['state_changed', 'idempotency_conflict'].includes(result.error)) {
      throw Error('临时状态已变化或过期，请刷新临时在线与邀请，核对后再操作。');
    }
    if (action === 'post' && data.parent_attempt_id && ['expired', 'state_changed'].includes(result.error)) {
      const reason = result.error === 'expired' ? '本轮已超时' : '父单状态已变化';
      throw Error(`${reason}，子单未发布。请从履约记录核对父单，不能将此草稿转到新一轮。`);
    }
    if (action === 'post' && result.error === 'invalid_fields') {
      throw Error('请核对接单限制：使用本公会其他成员的 ID，不重复或冲突，并至少留一人可接单。');
    }
    if (['profile', 'article', 'article-relations', 'discussion-links', 'article-draft'].includes(action) && result.error === 'not_found') return null;
    if (action === 'show' && result.error === 'not_found') {
      pages.delete(`show:${data.task_id}`);
      $('detailPreview').hidden = true;
      throw Error('委托不存在或当前不可见，执行和待验收期间仅双方可查看。', {cause: 'task_hidden'});
    }
    if (['work-ready', 'ack-ready'].includes(action) && result.error === 'not_found') {
      throw Error('提醒已变化或不可见，请从「前置项已齐」重新查阅。');
    }
    if (['transfer-results', 'ack-transfer'].includes(action) && result.error === 'not_found') {
      throw Error('结果已清除或不可见，请从「交接结果」重新查阅。');
    }
    if (['work-transfers', 'snooze-transfer'].includes(action) && result.error === 'not_found') {
      throw Error('邀请已变更或不可见，请从「待我接手」重新查阅。');
    }
    if (action === 'snooze-handoff' && result.error === 'not_found') {
      throw Error('这份交接不在待我回应清单中，请刷新交接。');
    }
    if (['snooze-transfer', 'snooze-handoff'].includes(action) && result.error === 'invalid_duration') {
      throw Error('请缩短延后秒数，提醒必须在截止前恢复。');
    }
    if ((data.work_id || action === 'space-work' || action === 'open-work') && result.error === 'not_found') {
      throw Error('工作项或空间不可见，请从「我加入的」重新查阅。');
    }
    if (action === 'open-window' && result.error === 'invalid_members') throw Error('请先邀请至少一位同伴加入。');
    if ((data.window_id || action === 'space-windows' || action === 'open-window') && result.error === 'not_found') {
      throw Error('请从本次入组后的可见目录试排中选择。');
    }
    if (['brief-updates', 'mark-brief', 'unwatch-brief'].includes(action) && result.error === 'not_found') {
      throw Error('关注或待核对清单已变化，请从「简报更新」重新查阅。');
    }
    if (action.includes('experiment') && result.error === 'not_found') {
      throw Error('实验或空间不可见，请从「我加入的」重新查阅。');
    }
    if (['space-brief', 'brief-history', 'publish-brief', 'watch-brief'].includes(action) && result.error === 'not_found') {
      throw Error('空间或简报版次不可见，请从「我加入的」重新查阅。');
    }
    if (['space-message', 'space-messages', 'send-space'].includes(action) && result.error === 'not_found') {
      throw Error('空间或留言不可见，请从「我加入的」重新查阅。');
    }
    if (['watch-article', 'watch-discussion'].includes(action)) {
      if (result.error === 'state_changed') throw Error('已关注，请到「关注与提醒」核对。');
      if (result.error === 'not_found') throw Error('未关注。请核对原文是否仍在架。');
    }
    if (action.includes('discuss') && result.error === 'not_found') {
      if (action === 'discussions') return null; // The article has left the library.
      if (action === 'drop-discussion-watch') throw Error('这次关注已失效，请重新打开「关注与提醒」核对。');
      if (action === 'mark-discussion') throw Error('该发言已不在未读中，请刷新本话题未读，核对其他端已确认的位置。');
      if (action === 'withdraw-discussion-post') throw Error('请核对发言是否仍可见且由本人发布。');
      if (key) throw Error('未发布。请刷新核对原文、回复对象及引用是否仍可见。');
      throw Error('未找到话题或发言，请核对本公会的编号和查询类型。');
    }
    if ((action === 'message' || data.reply_to_id) && result.error === 'not_found') {
      throw Error('本会话中找不到原消息，请核对会话和消息编号。');
    }
    if (action === 'read-answer' && result.error === 'not_found') throw Error('未找到回答，请核对本公会的回答 ID。');
    if (action === 'offer-space' && result.error === 'invalid_members') throw Error('请邀请组外成员，或提名在组同伴。');
    if (['space', 'spaces', 'space-offers', 'offer-space', 'decide-space', 'use-backup', 'leave-space'].includes(action) && result.error === 'not_found') {
      throw Error('空间或邀请已失效或不可见，请从首页重新查阅。');
    }
    if (action === 'offer-handoff' && result.error === 'invalid_members') throw Error('请指定另一位成员的完整 ID。');
    if (['handoff', 'offer-handoff', 'decide-handoff'].includes(action) && result.error === 'not_found') {
      throw Error('请核对交接编号或来源尝试。仅合同双方可标注来源轮次。');
    }
    if (['ack-request', 'ack-handoff'].includes(action) && result.error === 'not_found') {
      throw Error('没有这条待核对的回应，请刷新待核对回应清单。');
    }
    if (['request', 'request-review', 'respond'].includes(action) && result.error === 'not_found') {
      throw Error('请核对私聊双方、原消息和复核请求编号。');
    }
    if (['poll', 'open-poll', 'open-space-poll', 'space-polls', 'my-polls', 'poll-vote'].includes(action) && result.error === 'not_found') {
      throw Error('提案不可见，请核对编号和所属群聊或空间，或从第一页重新查阅。');
    }
    if (result.error === 'state_changed' && ['accept', 'dispute'].includes(action)) {
      invalidateReview(data.attempt_id);
      throw Error('本轮状态已变化，本次操作未生效。请刷新详情，核对异议或结案事件。');
    }
    if (action === 'answer' && result.error === 'state_changed') {
      closeAnswer();
      throw Error('提问者已采纳，回答未发布。可刷新回答查看结果。');
    }
    if (action === 'mark-revision' && result.error === 'not_found') {
      throw Error('修订已在别处确认或已撤下，请刷新「修订未读」核对。');
    }
    if (action === 'publish-article' && data.relation && result.error === 'forbidden') {
      throw Error('未发布。只有原作者能另发修订，其他成员可以另写回应。请核对来源和关系。');
    }
    if (['publish-article', 'withdraw-article', 'answer'].includes(action) && result.error === 'not_found') {
      if (data.cite_id) invalidateSource(data.cite_id, data.cite_post_id);
      if (data.cite_post_id) throw Error('未发布。来源发言或原文已撤下，请重新核对来源。');
      throw Error('文献不存在或已撤下，请重新搜索或检查引用 ID。');
    }
    throw Error(errors[result.error] || `${result.error}: ${result.hint}`);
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

function write(action, data, done, key = crypto.randomUUID()) {
  lock();
  pages.clear();
  pending = async () => {
    const receipt = await api(action, data, key);
    pending = null;
    try {
      return await done(receipt);
    } catch {
      if (action === 'live') return '已收到临时操作回执，请刷新临时在线与邀请核对当前状态。';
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

export function forgetArticle(id) {
  // Do not preview a search result after a reader has learned of its withdrawal.
  for (const [key, page] of pages) {
    if (page.items?.some(item => item.article_id === id)) pages.delete(key);
  }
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
