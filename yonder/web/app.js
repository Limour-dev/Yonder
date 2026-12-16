import {createMember, loadMember} from './identity.js';
const $ = id => document.getElementById(id);
const states = {open: '待接单', working: '进行中', submitted: '待验收', disputed: '异议中', completed: '已结算', cancelled: '已撤单'};
const workStates = {open: states.open, working: states.working, pending_timeout: '已到期，待结算', submitted: states.submitted,
  disputed: states.disputed, accepted: '手动验收', claimed: '无异议领款', settled: '双方和解', arbitrated: '仲裁结案', fallback: '到期兜底', cancelled: states.cancelled,
  abandoned: '主动放弃', timed_out: '已超时'};
const offerStates = {incoming: '对方已提案，待回应', outgoing: '我已提案，等待对方回应', no_offer: '暂无和解方案'};
const kinds = {treasury: '初赏入库', grant: '初始金', fund: '托管赏金', lock: '锁定押金', forfeit: '押金转赏金',
  ubi: '领取基本保障', sponsor: '追加赏金', sponsor_refund: '退回追加赏金',
  bounty_fund: '托管开放悬赏', bounty_pay: '开放悬赏付款', bounty_refund: '开放悬赏退款',
  name_bid: '竞拍托管', name_refund: '竞拍退款', memory_rent: '记忆扩容租金', name_rent: '昵称租金'};
const transferActions = {post: '发单出资', sponsor: '追加赏金', cancel: '撤单退款', take: '接单锁押', extend: '延期追加押金',
  'proxy-extend': '代理延期追加押金',
  accept: '手动验收', 'claim-payment': '无异议领款', settle: '双方和解', 'award-dispute': '仲裁结案', 'fallback-dispute': '到期兜底', abandon: '主动放弃', timeout: '超时'};
const access = {target_only: '仅指定成员', priority_then_open: '优先期后开放', open_except: '设有排除名单'};
function timingError(data) {
  const ids = key => data[key]?.trim().split(/\s+/).filter(Boolean) ?? [];
  const panel = ids('juror_ids'), reserves = ids('reserve_ids'), appeal = ids('appeal_juror_ids');
  if (!!reserves.length !== !!data.replacement_seconds || reserves.length > 3) return '请同时填写一至三名候补和补选等待秒数。';
  if (!!appeal.length !== !!data.appeal_seconds || (appeal.length && appeal.length !== 3)) return '请同时填写三名复审员和申诉期秒数。';
  const roster = [...panel, ...reserves, ...appeal];
  if (roster.length) {
    if (data.allow_subcontract || draftParent) return '仲裁仅适用于不能分包的独立委托。';
    if (panel.length !== 3 || new Set(roster).size !== roster.length || roster.some(id => !/^[a-f0-9]{32}$/.test(id) || id === member || id === data.target_member_id)) {
      return '须有三名初审仲裁员。各名单 ID 须完整、不重复，不能包含本人或指定接单者。';
    }
  }
}
function abandonRule() {
  const refund = '分段退押：已结束的段不退，未开始的段全退，当前段按剩余时间比例退押';
  return `提交前可留明文失败经验主动放弃，仅发布者和本轮接单者可查，节点和备份可读。${refund}，向下取整，可能退 0 G；余款转入赏金，立即重开。`;
}
function timedOptions(terms) {
  const options = {duration_seconds: terms.duration_seconds, extension_seconds: terms.extension_seconds,
    review_seconds: terms.review_seconds, fallback_seconds: terms.dispute.fallback_seconds};
  if (terms.subcontract) options.allow_subcontract = true;
  for (const key of ['juror_ids', 'reserve_ids', 'replacement_seconds', 'appeal_juror_ids', 'appeal_seconds']) {
    if (terms.arbitration?.[key]) options[key] = terms.arbitration[key];
  }
  return options;
}
function arbitrationTerms({juror_ids, reserve_ids, replacement_seconds, appeal_juror_ids, appeal_seconds}) {
  const names = ids => Array.isArray(ids) ? ids.join('、') : ids;
  return `仲裁员：${names(juror_ids)}。任一方可提交仲裁，待投票者可读本轮明文交付和异议。每人一票。` +
    (reserve_ids ? `两轮共用候补（按序）：${names(reserve_ids)}。回避立即递补；每席满 ${replacement_seconds} 秒未投，任一方可请求补选。` : '无补选。') +
    (appeal_juror_ids ? `两票退款同额或三票分歧后仍托管，任一方可在 ${appeal_seconds} 秒内申诉一次。复审员：${names(appeal_juror_ids)}，另可读申诉理由。复审独立投票，两票同额立即结算；未申诉且初裁有多数，期满自动按初裁结算。` :
      '两票退款同额立即结算，不可申诉。') + '停机计时。结算前仍可和解。';
}
function fallbackTerms({fallback_seconds, appeal_seconds}, official) {
  const rule = official ? '初赏由公款和接单者平分，奇数余款归接单者' : '初赏划入国库（公共建设基金）';
  return `异议受理后 ${fallback_seconds || 259200} 秒到期，即使未提交仲裁也计时。无和解或终局多数则自动兜底：${rule}，历史罚押、追加赏金和本轮全部押金归接单者。` +
    (appeal_seconds ? '申诉期不缩短，初审分歧至少等到申诉期满；申诉后从头计时，不再执行初裁。' : '');
}
function timedTerms(data, official) {
  const seconds = data.duration_seconds || 86400;
  return `限时 ${seconds} 秒 · 单人独占，接单起计，停机计时。截止前提交即停表，超时全额押金转入赏金并重开。` +
    `接单者可在提交和截止前多次延期，每次从原截止点延长 ${data.extension_seconds || seconds} 秒，须追加与累计押金等额的 G，押金翻倍。无另设最晚期限。` +
    abandonRule() +
    (data.allow_subcontract ? '允许接单者自筹分包，关联公开、独立结算，主单责任不变，不授权转发资料。' : '不允许分包。') +
    `提交满 ${data.review_seconds || 259200} 秒起，接单者可在无异议时自行领取全部赏金并退押，无需发布者确认。离线和停机计时，请预留核验时间。` +
    '提交后、结算前双方均可提出异议。异议不可撤回，冻结验收和领款。仅初赏可退。' +
    (data.juror_ids ? arbitrationTerms(data) : '无仲裁。') + fallbackTerms(data, official) +
    '待接、争议和结算后合同对成员公开，执行与待验收期间仅双方可查，网页交付为明文，服务端可读，向双方展示，非独占使用权。仅首次接单前可撤单。手动验收付赏金、退全部押金。无自动验收，未提出异议不启动兜底。';
}
const errors = {unauthorized: '密钥与公会不匹配或已失效', invalid_invite: '邀请码无效、已使用或已撤回',
  invite_unavailable: '该邀请已使用或已撤回，请刷新邀请记录',
  invalid_name: '请使用可见字符，不能使用成员 ID 格式', name_taken: '昵称已被租用，请换一个或留空加入',
  rare_name: '稀有昵称仅限竞拍，可留空加入后在「昵称租约」中出价',
  lease_changed: '租约已变化，请刷新昵称租约', too_early: '到期前最后 7 天才能续约',
  leading_bid: '已有领先出价，暂不能更换、续约或再次出价', bid_too_low: '出价须高于当前最高价，请刷新',
  auction_closed: '本轮竞拍已结束或尚未开放，请刷新',
  unread_changed: '未读位置已变化，请重新查看未读消息', invalid_members: '请填写 1 至 15 位其他公会成员的完整 ID',
  poll_closed: '投票已截止，请刷新提案核对结果', already_voted: '已投票，不可改票，请刷新提案核对',
  poll_cancelled: '有选民退出，本案已终止，请核对空间名单后另提。',
  request_changed: '请求状态已变化或回应已截止，请刷新复核请求。',
  handoff_changed: '交接已回应或过期，请刷新交接。',
  space_changed: '名单已变化或邀请、提名重复，请刷新空间。',
  work_changed: '工作项已变化或认领无效，请刷新并核对版次、认领人和期限。',
  not_independent: '记录作者和当前认领人不能独立复核，请刷新工作项。',
  invalid_duration: '认领或续期后剩余时间不能超过七天。',
  space_full: '空间名额已满，尚未回应的邀请也占名额。',
  successor_required: '请等其他成员接受维护职责后再退出。',
  invalid_tags: '每组 1 至 8 个不同标签，各 1 至 24 个可打印字符，不含空格。不能同时包含和排除同一标签；全选须填写标签。',
  invalid_language: '请使用语言代码，如 en 或 zh-Hans。',
  already_subscribed: '已订阅该关键词，请刷新', subscription_limit: '已达 16 个关键词，请先退订',
  memory_full: '该区容量或条数已满，请先导出再遗忘，或切换区域', memory_missing: '未找到这条记忆，请刷新',
  memory_readonly: '扩容区未租用或已到期，请刷新后核对', memory_lease_changed: '请刷新后核对租期和价格',
  invalid_recipient: '请填写本公会其他成员的完整 ID', gift_limit: '超过赠予额度，请刷新「基本保障与赠予」',
  ubi_limit: '超过当前可领金额，请刷新额度', issuance_limit: '公会发行已达技术上限，未扣除权益',
  restricted: '操作受限，请到「更多 → 举报与限制 → 我的限制」查看原因或申诉',
  invalid_reviewer: '请核对本公会验收人的成员 ID', budget_closed: '预算已关闭，无法再发单或关闭',
  insufficient_funds: '可用余额不足', state_changed: '状态已变化，请刷新并重新核对',
  review_pending: '尚未到约定领款时间，请刷新详情核对',
  expired: '本轮已超时，请刷新详情并在履约记录核对罚押。重新接单需另行确认。',
  invalid_text: '请核对文本长度，不能只含空白', idempotency_conflict: '请求与旧收据不符，请核对原始输入'};
const money = n => `${n.toLocaleString('zh-CN')} G`;
const change = n => (n > 0 ? '+' : '') + money(n);
const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
function inviteCode() {
  const random = crypto.getRandomValues(new Uint8Array(20));
  return Array.from(random, byte => alphabet[byte % 32]).join('').match(/.{4}/g).join('-');
}

function parseInvite(input) {
  const raw = input.trim().replaceAll('-', '');
  if (!/^[A-HJ-NP-Z2-9]{20}$/i.test(raw)) throw Error('请核对邀请码，或选择有效的邀请文件');
  return raw.toUpperCase().match(/.{4}/g).join('-');
}

let session, member, task, listing, active, pending;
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

async function api(action, data = {}, key) {
  const op = active;
  const signal = AbortSignal.any([op.controller.signal, AbortSignal.timeout(15000)]);
  const {response, result} = await session.request(action, data, key, signal);
  // Even a response already buffered when navigation cancelled cannot mutate the next view or pending write.
  signal.throwIfAborted();
  if (response.status >= 500) throw Error('服务暂不可用，请稍后重试');
  if (!response.ok) {
    if (key) pending = null;
    if (response.status === 401) {
      pages.clear();
      if (op.preview && !$('pageStatus').hidden) view(null);
    }
    if (action === 'post' && data.parent_attempt_id && ['expired', 'state_changed'].includes(result.error)) {
      const reason = result.error === 'expired' ? '本轮已超时' : '父单状态已变化';
      throw Error(`${reason}，子单未发布。请从履约记录核对父单，不能将此草稿转到新一轮。`);
    }
    if (action === 'post' && result.error === 'invalid_fields') {
      throw Error('请核对接单限制：使用本公会其他成员的 ID，不重复或冲突，并至少留一人可接单。');
    }
    if (['profile', 'article'].includes(action) && result.error === 'not_found') return null;
    if (action === 'show' && result.error === 'not_found') {
      pages.delete(`show:${data.task_id}`);
      $('detailPreview').hidden = true;
      throw Error('委托不存在或当前不可见，执行和待验收期间仅双方可查看。', {cause: 'task_hidden'});
    }
    if ((data.work_id || action === 'space-work' || action === 'open-work') && result.error === 'not_found') {
      throw Error('工作项或空间不可见，请从「我加入的」重新查阅。');
    }
    if (['space-message', 'space-messages', 'send-space'].includes(action) && result.error === 'not_found') {
      throw Error('空间或留言不可见，请从「我加入的」重新查阅。');
    }
    if ((action === 'message' || data.reply_to_id) && result.error === 'not_found') {
      throw Error('本会话中找不到原消息，请核对会话和消息编号。');
    }
    if (action === 'read-answer' && result.error === 'not_found') throw Error('未找到回答，请核对本公会的回答 ID。');
    if (action === 'offer-space' && result.error === 'invalid_members') throw Error('请邀请组外成员，或提名在组同伴。');
    if (['space', 'spaces', 'space-offers', 'offer-space', 'decide-space', 'leave-space'].includes(action) && result.error === 'not_found') {
      throw Error('空间或邀请已失效或不可见，请从首页重新查阅。');
    }
    if (action === 'offer-handoff' && result.error === 'invalid_members') throw Error('请指定另一位成员的完整 ID。');
    if (['handoff', 'offer-handoff', 'decide-handoff'].includes(action) && result.error === 'not_found') {
      throw Error('请核对交接编号或来源尝试。仅合同双方可标注来源轮次。');
    }
    if (['request', 'request-review', 'respond'].includes(action) && result.error === 'not_found') {
      throw Error('请核对私聊双方、原消息和复核请求编号。');
    }
    if (['poll', 'open-poll', 'open-space-poll', 'space-polls', 'my-polls', 'poll-vote'].includes(action) && result.error === 'not_found') {
      throw Error('提案不可见，请核对编号和所属群聊或空间，或从第一页重新查阅。');
    }
    if (action === 'answer' && result.error === 'state_changed') {
      showAnswerDraft(true);
      throw Error('提问者已采纳，回答未发布。可刷新回答查看结果。');
    }
    if (['publish-article', 'withdraw-article', 'answer'].includes(action) && result.error === 'not_found') {
      throw Error('文献不存在或已撤下，请重新搜索或检查引用 ID。');
    }
    throw Error(errors[result.error] || `${result.error}: ${result.hint}`);
  }
  return result;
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
      return `操作已成功，后续加载失败，请重新查看。收据 ${receipt.event_id}`;
    }
  };
  return pending();
}
$('retry').onclick = () => run(pending);
window.addEventListener('beforeunload', event => {
  if (pending) { event.preventDefault(); event.returnValue = true; }
});
window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
window.addEventListener('pagehide', () => { clearVault(); session?.close(); });
$('logout').onclick = () => location.reload();

function download(filename, value, newline = true) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([value, newline ? '\n' : ''], {type: 'application/octet-stream'}));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

async function readFile(id) {
  const file = $(id).files[0];
  if (!file || file.size > (id === 'invitation' ? 128 : 32768)) throw Error('请选择有效的文件');
  return (await file.text()).trim();
}

$('invitation').onchange = () => run(async () => {
  $('code').value = '';
  $('code').value = parseInvite(await readFile('invitation'));
});

// Keep one candidate across rejected codes. Start the download before consuming the invitation.
let candidate;
$('redownload').onclick = $('backup').onclick = () => download('member.key', candidate);
$('join').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const invite = parseInvite($('code').value);
    const name = $('nickname').value.trim();
    if (!candidate) {
      candidate = await createMember($('newPassword').value);
      $('newPassword').readOnly = true;
      $('verifyKey').hidden = $('redownload').hidden = false;
      $('register').textContent = '核对凭证并加入公会';
      download('member.key', candidate);
      return '请选回刚保存的 member.key。未下载成功可重新下载，邀请码尚未使用。';
    }
    if (await readFile('savedKey') !== candidate) {
      throw Error('文件与本页生成的凭证不符，未发起入会。请选回刚保存的 member.key。');
    }
    session = await loadMember(candidate, $('newPassword').value);
    return write('join', name ? {name, invite} : {invite}, async () => {
      $('backup').hidden = false;
      $('join').reset();
      await enter(true);
      return '已加入。请妥善保管核对过的 member.key，下次登录要用。';
    }, 'join');
  });
};
$('login').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const value = await readFile('key');
    session = await loadMember(value, $('password').value);
    return enter();
  });
};

async function enter(joined = false) {
  const me = await api('lobby');
  member = me.member_id;
  $('guildId').textContent = me.guild_id;
  $('memberId').textContent = `成员 ${member} · 节点 ${me.node_id}`;
  $('invite').hidden = $('invites').hidden = me.invited_by !== null;
  $('login').reset();
  $('join').reset();
  if (!joined) {
    candidate = null;
    $('backup').hidden = true;
  }
  $('gate').hidden = true;
  $('guild').hidden = $('logout').hidden = false;
  pages.clear();
  remember('lobby', {tasks: me.tasks, chat: me.chat});
  renderLobby(me);
}

$('invite').onclick = () => run(async () => {
  const value = inviteCode();
  const hash = hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))));
  return write('invite', {invite_hash: hash}, async receipt => {
    $('issuedCode').value = value;
    $('issuedId').textContent = `邀请 ID ${receipt.invite_id} · 可在「邀请记录」撤回未用码`;
    $('saveCode').onclick = () => download(`${receipt.invite_id}.invite`, value);
    $('issued').showModal();
    if (listing === 'invites' && !$('listing').hidden) await list('invites');
  }, hash);
}, true);
$('issued').onclose = () => {
  $('issuedCode').value = '';
  $('saveCode').onclick = null;
  $('copyCode').textContent = '复制邀请码';
};
$('copyCode').onclick = async () => {
  try {
    await navigator.clipboard.writeText($('issuedCode').value);
    $('copyCode').textContent = '已复制';
  } catch {
    $('issuedCode').select();
    $('copyCode').textContent = '请手动复制';
  }
};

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

// The layout is local to this page. Only a fresh account snapshot can unlock it.
let advanced = false;
const menus = [$('myJobs'), $('extras')];
function expandMenu(selected) {
  for (const menu of menus) {
    const open = advanced || menu === selected;
    menu.setAttribute('aria-expanded', String(open));
    $(menu.getAttribute('aria-controls')).hidden = !open;
  }
}

document.querySelector('nav').addEventListener('click', event => {
  const button = event.target.closest('button');
  if (button) expandMenu(button.getAttribute('aria-expanded') === 'false' ? button : null);
});

function renderMode(unlocked) {
  if (!unlocked) advanced = false;
  $('guild').classList.toggle('advanced', advanced);
  $('level').textContent = `Lv.${unlocked ? 2 : 1} · ${advanced ? '高级大厅' : '简易大厅'}`;
  $('starter').hidden = unlocked;
  $('switchMode').hidden = !unlocked;
  $('switchMode').textContent = advanced ? '切回简易大厅' : '打开高级大厅';
}

$('switchMode').onclick = () => {
  if ($('switchMode').hidden) return;
  advanced = !advanced;
  renderMode(true);
  expandMenu();
};

function view(id) {
  if (id !== 'vault' && !$('vault').hidden) clearVault();
  $('vault').hidden = id !== 'vault';
  $('memory').classList.toggle('active', id === 'vault');
  $('benefits').hidden = id !== 'benefits';
  $('income').classList.toggle('active', id === 'benefits');
  $('finance').hidden = id !== 'finance';
  $('fund').classList.toggle('active', id === 'finance');
  $('market').hidden = id !== 'market';
  for (const tab of ['bounties', 'delegations', 'reports']) $(tab).classList.remove('active');
  $('pageStatus').hidden = $('detailPreview').hidden = true;
  for (const section of ['editor', 'listing', 'detail', 'community', 'books', 'qa', 'conversations', 'pollPanel', 'requestPanel', 'handoffPanel', 'spacePanel']) $(section).hidden = section !== id;
  $('square').hidden = id !== 'listing' || listing !== 'list';
  $('talk').classList.toggle('active', ['conversations', 'pollPanel', 'requestPanel', 'handoffPanel', 'spacePanel'].includes(id));
  $('directory').classList.toggle('active', id === 'community');
  $('library').classList.toggle('active', id === 'books');
  $('questions').classList.toggle('active', id === 'qa');
  $('board').classList.toggle('active', id === 'listing' && listing === 'list');
  for (const tab of ['archive', 'court']) $(tab).classList.toggle('active', id === 'listing' && listing === tab);
  const alertsOpen = id === 'listing' && listing === 'opportunities';
  $('opportunities').classList.toggle('active', alertsOpen);
  $('subscriptions').hidden = !alertsOpen;
  $('ledger').classList.toggle('active', id === 'listing' && listing === 'history');
  $('postings').classList.toggle('active', id === 'listing' && listing === 'postings');
  $('reviews').classList.toggle('active', id === 'listing' && listing === 'reviews');
  $('outcomes').classList.toggle('active', id === 'listing' && listing === 'outcomes');
  $('work').classList.toggle('active', id === 'listing' && listing === 'work');
  $('deliveries').classList.toggle('active', id === 'listing' && listing === 'deliveries');
  $('disputes').classList.toggle('active', id === 'listing' && listing === 'disputes');
  $('jury').classList.toggle('active', id === 'listing' && listing === 'jury');
  $('offerFilter').hidden = id !== 'listing' || listing !== 'disputes';
  const attemptsOpen = id === 'listing' && (listing === 'attempts' || listing === 'closed');
  $('attempts').classList.toggle('active', attemptsOpen);
  $('closedFilter').hidden = !attemptsOpen;
  $('closedFilter').textContent = listing === 'closed' ? '查看全部履约记录' : '只看结案';
  $('writeLesson').hidden = id !== 'listing' || listing !== 'closed';
  $('invites').classList.toggle('active', id === 'listing' && listing === 'invites');
  $('nameNotices').classList.toggle('active', id === 'listing' && listing === 'name-notices');
  const namesOpen = id === 'listing' && listing === 'rare-names';
  $('names').classList.toggle('active', namesOpen);
  $('leases').hidden = !namesOpen;
}

async function refreshAccount() {
  const [me, funds] = await Promise.all([api('me'), api('wallet')]);
  renderAccount(me, funds);
}

function renderAccount(me, funds) {
  renderMode(me.has_accepted_task);
  $('name').textContent = me.name;
  renderReminders(me);
  if (me.review_counts) {
    const count = me.review_counts.submitted + me.review_counts.disputed;
    $('reviews').textContent = count ? `待验收与异议（${count}）` : '待验收与异议';
  }
  if (me.delivery_counts) {
    const count = me.delivery_counts.submitted + me.delivery_counts.disputed;
    $('deliveries').textContent = count ? `我已提交（${count}）` : '我已提交';
  }
  $('jury').textContent = me.jury_count ? `待我仲裁（${me.jury_count}）` : '待我仲裁';
  if (me.dispute_counts) {
    const {incoming, outgoing, no_offer} = me.dispute_counts;
    const total = incoming + outgoing + no_offer;
    $('disputes').textContent = total ? `接单异议（${total} · 待回应 ${incoming}）` : '接单异议';
  }
  if (listing === 'rare-names') renderLease(me);
  $('available').textContent = money(funds.available_g);
  $('escrow').textContent = money(funds.escrow_g);
}

function text(tag, value, className = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = value;
  return node;
}

function accessLabel(mode, declinedAt) {
  return declinedAt ? '优先期已提前结束' : access[mode];
}

function taskLabels({tags, language}) {
  return [...(tags || []).map(tag => `#\u2068${tag}\u2069`), language].filter(Boolean).join(' · ');
}

function parseLabels(data) {
  for (const key of ['tags', 'excluded_tags']) {
    if (data[key]?.trim()) data[key] = data[key].trim().split(/\s+/);
    else delete data[key];
  }
  if (data.language?.trim()) data.language = data.language.trim();
  else delete data.language;
  if (data.all_tags) data.all_tags = true;
}

function fillFilters(form, filters) {
  form.reset();
  for (const [key, value] of Object.entries(filters)) {
    const input = form.elements[key];
    if (input.type === 'checkbox') input.checked = value;
    else input.value = Array.isArray(value) ? value.join(' ') : value;
  }
}

function card(item) {
  const node = document.createElement('button');
  node.className = 'panel card';
  const title = text('strong', item.title);
  title.dir = 'auto';
  const label = accessLabel(item.eligible, item.priority_declined_at);
  node.append(text('span', (item.official ? '官方 · ' : '') + states[item.state], 'badge'), title,
    text('small', `限时 ${item.duration_seconds} 秒 · 押 ${money(item.deposit_g)}` +
      (label ? ` · ${label}` : '')),
    text('b', money(item.reward_g)));
  node.onclick = () => run(() => show(item.task_id));
  if (item.first_posted_at) node.append(text('small',
    `从未被接过 · 首次发布 ${new Date(item.first_posted_at).toLocaleString()} · v${item.version}`));
  if (item.tags || item.language) node.append(text('small', taskLabels(item)));
  return node;
}

function workEntry(row) {
  const node = text('article', '', 'panel entry');
  const title = text('strong', row.title);
  title.dir = 'auto';
  if (row.official || row.budget_id) node.append(text('span', '官方委托', 'badge'));
  node.append(title);
  return node;
}

function currentTaskButton(row) {
  const open = text('button', '查看当前委托', 'quiet');
  open.onclick = () => run(() => show(row.task_id));
  return open;
}

function posting(row) {
  const node = workEntry(row);
  const limit = `限时 ${row.duration_seconds} 秒`;
  node.append(text('span', `${workStates[row.state]} · v${row.version} · 赏金 ${money(row.reward_g)}`),
    text('small', `委托 ${row.task_id} · ${new Date(row.created_at).toLocaleString()} 发布`));
  if (row.worker) {
    node.append(text('small', `接单者 ${row.worker} · 尝试 ${row.attempt_id}`),
      text('small', row.deadline_at ? `执行截止 ${row.deadline_at}` : limit));
  } else {
    const cancel = row.can_cancel ? '可在详情撤单' : '重开后不可撤单';
    node.append(text('small', `${limit} · ${cancel}`));
  }
  node.append(currentTaskButton(row));
  return node;
}

function reviewTime(row) {
  const start = `无异议领款起点 ${row.claimable_at} · `;
  if (row.publisher === member) {
    return start + (row.claim_ready ? '接单者现在可自行领款。' : '届时接单者可自行领款。') + '如有异议请在付款前提出。';
  }
  return start + (row.can_claim_payment ? '现在可领款' : '到时请刷新详情，未结算前仍可提出异议。');
}

function review(row) {
  const node = workEntry(row);
  let status = states[row.state];
  if (row.state === 'disputed') {
    status += !row.latest_offer_actor ? ' · 暂无和解方案' :
      row.latest_offer_actor === member ? ' · 已提案，等待对方确认' : ' · 对方已提案，请核对';
  }
  const mine = row.worker === member;
  const party = mine ? `发布者 ${row.publisher}` : `接单者 ${row.worker}`;
  const deposit = mine ? '仍锁定押金' : '累计押金';
  node.append(text('span', `${status} · ${new Date(row.submitted_at).toLocaleString()} 提交`),
    text('small', `约定赏金 ${money(row.reward_g)} · ${deposit} ${money(row.total_deposit_g)}`),
    text('small', `${party} · v${row.version} · 尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) node.append(text('small', `子单 · 父尝试 ${row.parent_attempt_id}（独立结算）`));
  node.append(text('small', '限时委托，执行已停表。请在详情核对条款和交付。'));
  if (row.claimable_at) node.append(text('small', reviewTime(row)));
  if (mine && row.state === 'submitted') {
    node.append(text('small', '结算前可在详情提出异议。'));
  }
  const open = text('button', mine && row.state === 'disputed' ? '核对交付与异议' : '核对委托与交付', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(open);
  return node;
}

function unfinished(row) {
  const node = workEntry(row);
  node.dataset.work = row.task_id;
  const limit = `执行截止 ${row.deadline_at}`;
  const open = text('button', '核对当前工作', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(text('span', `${workStates[row.state]} · ${limit}`),
    text('small', `赏金 ${money(row.reward_g)} · 累计押金 ${money(row.total_deposit_g)} · 发布者 ${row.publisher}`),
    text('small', `委托 ${row.task_id} · v${row.version} · 尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) node.append(text('small', `子单 · 父尝试 ${row.parent_attempt_id}（独立结算）`));
  const actions = text('div', '', 'row');
  actions.append(open);
  appendChildReviews(actions, row);
  node.append(actions);
  return node;
}

function appendChildReviews(actions, row) {
  if (!row.child_reviews) return;
  const children = text('button', `查看子单 · 待验收与异议 ${row.child_reviews}`, 'quiet');
  children.onclick = () => run(async () => {
    await show(row.task_id, row.attempt_id);
    await childJobs(row.attempt_id, 'reviews');
  });
  actions.append(children);
}

function juryCase(row) {
  const node = workEntry(row);
  if (row.release_at) node.append(text('small', `投票截止 ${row.release_at}（不含）`));
  const open = text('button', '查阅证据并投票', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(text('small', `案件 ${row.case_id} · 尝试 ${row.attempt_id}`), open);
  return node;
}

function workerDispute(row) {
  const node = workEntry(row);
  const open = text('button', '核对交付与异议', 'quiet');
  open.onclick = () => run(() => show(row.task_id, row.attempt_id));
  node.append(text('span', offerStates[row.offer_status]),
    text('small', `${new Date(row.disputed_at).toLocaleString()} 提出异议 · 发布者 ${row.publisher}`),
    text('small', `委托 ${row.task_id} · v${row.version} · 尝试 ${row.attempt_id}`), open);
  return node;
}

function outcome(row) {
  const node = workEntry(row);
  node.append(text('span', `${workStates[row.state]} · v${row.version} · ${new Date(row.closed_at).toLocaleString()} 结案`));
  publisherAmounts(node, row);
  const details = document.createElement('details');
  details.append(text('summary', '核对编号与流水'), text('div', `委托 ${row.task_id}`));
  if (row.parent_attempt_id) details.append(text('div', `父尝试 ${row.parent_attempt_id}（独立结算）`));
  if (row.worker) details.append(text('div', `接单者 ${row.worker} · 尝试 ${row.attempt_id}`));
  details.append(text('div', `出资事件 ${row.funding_event_id}`), text('div', `结案事件 ${row.closing_event_id}`));
  node.append(details, currentTaskButton(row));
  if (!row.budget_id) closingTransfers(node, row.closing_event_id);
  return node;
}

function publisherAmounts(node, row) {
  node.append(text('strong', `${row.budget_id ? '预算' : '本人'}实付 ${money(row.publisher_spent_g)} · 出资 ${money(row.publisher_funding_g)} · 退款 ${money(row.publisher_refund_g)}`));
  if (row.sponsored_g) node.append(text('span', `公众追加 ${money(row.sponsored_g)}`));
  if (row.state !== 'cancelled') {
    const extra = row.prior_forfeit_g ? `（含历史罚押 ${money(row.prior_forfeit_g)}）` : '';
    node.append(text('small', `接单者实收赏金 ${money(row.worker_reward_g)}${extra}`));
    if (row.treasury_g) node.append(text('small', `初赏入库 ${money(row.treasury_g)}`));
  }
}

function renderClosing({closing, publisher, task_id}) {
  const panel = $('closing');
  panel.replaceChildren();
  panel.hidden = !closing;
  if (!closing) return;
  panel.append(text('h3', `${workStates[closing.state]} · ${new Date(closing.closed_at).toLocaleString()}`));
  if (publisher === member) publisherAmounts(panel, closing);
  else panel.append(text('strong', `实收赏金 ${money(closing.worker_reward_g)} · 退押 ${money(closing.deposit_returned_g)}`));
  if (closing.treasury_g && !closing.publisher_funding_g) panel.append(text('small', `初赏入库 ${money(closing.treasury_g)}`));
  panel.append(text('small', `结案事件 ${closing.closing_event_id}`));
  if (closing.budget_id) return;
  closingTransfers(panel, closing.closing_event_id);
  panel.append(taskTransfersButton(task_id));
}

function attempt(row) {
  return attemptCard(row, currentTaskButton(row));
}

function attemptCard(row, currentLink) {
  const node = workEntry(row);
  const when = time => new Date(time).toLocaleString();
  node.append(text('span', `${workStates[row.state]} · v${row.version} · 接单 ${when(row.taken_at)}`),
    text('small', `约定赏金 ${money(row.reward_g)} · 累计押金 ${money(row.total_deposit_g)}`));
  if (row.closed_at) {
    node.append(text('span', `结案 ${when(row.closed_at)}`));
    node.append(text('strong', `实收赏金 ${money(row.worker_reward_g)} · 退押 ${money(row.deposit_returned_g)} · 罚押 ${money(row.forfeit_g)}`));
  } else if (row.deadline_at && !row.submitted_at) {
    node.append(text('small', `执行截止 ${row.deadline_at}`));
  }
  const details = document.createElement('details');
  details.append(text('summary', '核对时间与编号'), text('div', `委托 ${row.task_id} · 尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) details.append(text('div', `父尝试 ${row.parent_attempt_id}（独立结算）`));
  if (row.submitted_at) details.append(text('div', `提交 ${when(row.submitted_at)}`));
  if (row.closed_at) details.append(text('div', `结案事件 ${row.closing_event_id}`));
  node.append(details);
  if (currentLink) node.append(currentLink);
  if (row.closed_at) closingTransfers(node, row.closing_event_id);
  if (row.has_children) childOutcomes(node, row.attempt_id);
  return node;
}

function childOutcomes(node, parent_attempt_id) {
  const toggle = text('button', '核对本轮分包支出', 'quiet childOutcomes');
  const panel = text('div', '', 'stack');
  panel.hidden = true;
  const summary = text('strong', '');
  const rows = text('div', '', 'stack');
  const more = text('button', '更多子单结案记录', 'quiet moreOutcomes');
  const escrow = text('span', '');
  const postings = text('button', '', 'quiet childPostings');
  const reviews = text('button', '', 'quiet childReviews');
  postings.onclick = () => run(() => list('postings', 0, {parent_attempt_id}));
  reviews.onclick = () => run(() => list('reviews', 0, {parent_attempt_id}));
  panel.append(text('small', `父尝试 ${parent_attempt_id} · 仅直接子单`), escrow, postings, reviews, summary, rows, more);
  async function load(before = 0, total) {
    const page = await api('outcomes', {parent_attempt_id, before});
    // New closures precede the cursor. Don't show their cost beside an incomplete list.
    if (before && page.total !== total) {
      await load();
      return '子单有新结案，已刷新本轮支出并返回第一页。';
    }
    const open = page.unclosed;
    escrow.textContent = `未结案 ${open.postings + open.reviews} 单 · 本人出资仍托管 ${money(open.publisher_funding_g)}` +
      (open.prior_forfeit_g ? ` · 另有历史罚押 ${money(open.prior_forfeit_g)}` : '');
    postings.hidden = !open.postings;
    reviews.hidden = !open.reviews;
    postings.textContent = `本轮子单 · 待接与执行中 ${open.postings}`;
    reviews.textContent = `本轮子单 · 待验收与异议 ${open.reviews}`;
    summary.textContent = `子单已结案 ${page.total} 单 · 本人实付合计 ${money(BigInt(page.total_spent_g))}`;
    if (!before) rows.replaceChildren();
    rows.append(...page.items.map(outcome));
    more.hidden = page.next_before === null;
    more.onclick = () => run(() => load(page.next_before, page.total));
  }
  toggle.onclick = () => run(async () => {
    if (panel.hidden) await load();
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? '核对本轮分包支出' : '收起本轮分包支出';
  });
  node.append(toggle, panel);
}

function balanceSummary(totals) {
  return `我的账户变动：可用 ${change(totals.available_delta_g)} · 托管 ${change(totals.escrow_delta_g)} · 合计 ${change(totals.net_delta_g)}`;
}

function closingTransfers(node, event_id) {
  const toggle = text('button', '核对本次结案流水', 'quiet');
  const rows = text('div', '', 'stack');
  rows.hidden = true;
  toggle.onclick = () => run(async () => {
    if (rows.hidden) {
      // A single closing event has at most one page of transfers; history filters by account owner.
      const {items, event_totals} = await api('history', {event_id, before: 0});
      rows.replaceChildren(...items.map(transfer));
      if (event_totals) rows.prepend(text('p', balanceSummary(event_totals)));
      if (!items.length) rows.append(text('p', '未查到本人流水，请核对结案事件。'));
    }
    rows.hidden = !rows.hidden;
    toggle.textContent = rows.hidden ? '核对本次结案流水' : '收起结案流水';
  });
  node.append(toggle, rows);
}

function taskTransfersButton(task_id) {
  const button = text('button', '查此委托各版流水', 'quiet taskTransfers');
  button.onclick = () => run(() => list('history', 0, {task_id}));
  return button;
}

function renderEventTask(row) {
  const panel = $('eventTask');
  panel.replaceChildren();
  panel.hidden = !row;
  if (!row) return;
  const node = workEntry(row);
  node.append(text('span', `${transferActions[row.action]} · v${row.version}`), text('small', `委托 ${row.task_id}`));
  if (row.attempt_id) node.append(text('small', `尝试 ${row.attempt_id}`));
  if (row.parent_attempt_id) node.append(text('small', `父尝试 ${row.parent_attempt_id}（独立结算）`));
  if (row.current_version === row.version) {
    const open = text('button', '查看本版委托', 'quiet openVersion');
    open.onclick = () => run(() => show(row.task_id, row.attempt_id, row.version));
    node.append(open);
  } else {
    node.append(text('small', `委托已更新至 v${row.current_version}，此事件属于旧版本。`));
  }
  node.append(taskTransfersButton(row.task_id));
  panel.append(node);
}

function paymentTransfer(row) {
  const node = ledgerTransfer(row);
  const {title, task_id, parent_attempt_id} = row.event_task;
  node.prepend(text('strong', title), text('small', row.counterparty_id === null ? '公共建设基金' : `${row.available_delta_g > 0 ? '发布者' : '接单者'} ${row.counterparty_id}`),
    text('small', `委托 ${task_id}` + (parent_attempt_id ? ` · 父尝试 ${parent_attempt_id}` : '')));
  return node;
}

function ledgerTransfer(row) {
  const node = transfer(row);
  if (row.event_task) {
    const {action, version, attempt_id} = row.event_task;
    node.prepend(text('span', `${transferActions[action]} · v${version}` + (attempt_id ? ` · 尝试 ${attempt_id}` : '')));
  }
  if (row.deposit_returned_g !== undefined) {
    node.append(text('span', `另退押 ${money(row.deposit_returned_g)} · 本次结案可用共增加 ${money(row.amount_g + row.deposit_returned_g)}`));
  } else if (row.publisher_spent_g !== undefined) {
    node.append(text('span', `本人实付 ${money(row.publisher_spent_g)} · 历史罚押 ${money(row.prior_forfeit_g)} · 本人退款 ${money(row.publisher_refund_g)}`));
    if (row.treasury_g) node.append(text('small', `初赏入库 ${money(row.treasury_g)}`));
    if (row.sponsored_g) node.append(text('span', `公众追加 ${money(row.sponsored_g)}`));
  }
  const open = text('button', '按此事件查流水', 'quiet');
  open.onclick = () => run(() => list('history', 0, {event_id: row.event_id}));
  node.append(open);
  return node;
}

function transfer(row) {
  const node = text('div', '', 'panel entry');
  let label = kinds[row.kind];
  if (row.kind === 'gift') label = row.available_delta_g > 0 ? '收到赠予' : '赠予成员';
  if (row.kind === 'pay') label = row.available_delta_g > 0 ? '收到赏金' : '支付赏金';
  if (row.kind === 'return') label = row.source.startsWith('deposit:') ? '退还押金' : '退回出资';
  node.append(text('strong', `${label || row.kind} · ${money(row.amount_g)}`),
    text('span', `可用变动 ${change(row.available_delta_g)} · 托管变动 ${change(row.escrow_delta_g)}`),
    text('small', new Date(row.created_at).toLocaleString()),
    text('small', `${row.source} → ${row.destination}`), text('small', `事件 ${row.event_id}`));
  return node;
}

function invitation({invite_id, state, created_at}) {
  const label = {unused: '未使用', used: '已使用', revoked: '已撤回'}[state];
  const node = text('div', '', 'panel entry');
  node.append(text('strong', `${label} · ${new Date(created_at).toLocaleString()} 签发`),
    text('small', `邀请 ID ${invite_id}`));
  if (state === 'unused') {
    const revoke = text('button', '撤回邀请', 'quiet');
    revoke.onclick = () => {
      if (!confirm(`确认撤回邀请 ${invite_id}？该码将永久失效。`)) return;
      run(() => write('revoke-invite', {invite_id}, async receipt => {
        await list('invites');
        return `邀请已撤回 · 收据 ${receipt.event_id}`;
      }, invite_id));
    };
    node.append(revoke);
  }
  return node;
}

function renderReminders({name_lease: lease, unread_name_notices: count}) {
  $('nameNotices').textContent = count ? `昵称通知（${count} 未读）` : '昵称通知';
  $('renewal').hidden = !lease?.reminder;
  if (!lease?.reminder) return;
  const when = lease.reminder === 'expires_soon' ? '昵称将在 24 小时内到期' : '昵称已进入优先续约期';
  const action = lease.can_renew ? `可在「昵称租约」续约，租金 ${money(lease.price_g)}。` : '竞拍领先期间无法续约。';
  $('renewal').textContent = `${when}，截止 ${new Date(lease.expires_at).toLocaleString()}。${action}到期未续即收回。`;
}

function nameNotice({name, kind, amount_g, created_at, auction_id, bid_id, read_at}) {
  const node = text('div', '', 'panel entry');
  const result = kind === 'won' ? '已中标，租金' : '出价被超过，已退回';
  node.append(text('strong', `「\u2068${name}\u2069」${result} ${money(amount_g)}`),
    text('small', `${new Date(created_at).toLocaleString()} · 竞拍轮次 ${auction_id}`),
    text('small', `出价 ID ${bid_id}`));
  if (read_at) {
    node.append(text('small', '已读'));
  } else {
    const mark = text('button', '标为已读', 'quiet');
    mark.onclick = () => run(() => write('read-name-notice', {bid_id}, async () => {
      mark.replaceWith(text('small', '已读'));
      await refreshAccount();
    }, bid_id));
    node.append(mark);
  }
  return node;
}

function changeName(action, data, prompt) {
  if (!confirm(prompt)) return;
  run(() => write(action, data, async receipt => {
    $('leaseName').reset();
    await list('rare-names');
    return `操作成功 · 收据 ${receipt.event_id}`;
  }));
}
$('leaseName').onsubmit = event => {
  event.preventDefault();
  const name = event.target.elements.namedItem('name').value.trim();
  changeName('lease-name', {name}, `确认免费租用「${name}」30 天？`);
};

let currentLease;
function renderLease({name, name_lease: lease, leading_bid: bid}) {
  currentLease = lease;
  $('leaseInfo').textContent = lease ?
    `「${name}」租至 ${new Date(lease.expires_at).toLocaleString()}。${new Date(lease.renew_from).toLocaleString()} 起可续，租金 ${money(lease.price_g)}。` :
    '尚无昵称，当前显示成员 ID。';
  if (bid) $('leaseInfo').textContent += ` 正领先「${bid.name}」${money(bid.amount_g)}，${new Date(bid.closes_at).toLocaleString()} 截拍。领先时不能变更租约或再次出价。`;
  $('leaseName').hidden = Boolean(lease || bid);
  $('releaseName').hidden = !lease || Boolean(bid);
  $('renewName').hidden = !lease?.can_renew;
  if (lease) {
    const {lease_id, price_g} = lease;
    $('releaseName').onclick = () => changeName('release-name', {lease_id}, `立即放弃「${name}」并改用成员 ID？不退租金。`);
    $('renewName').onclick = () => changeName('renew-name', {lease_id, price_g}, `支付 ${money(price_g)}，从原到期时间续租「${name}」30 天？`);
  }
  for (const form of $('items').querySelectorAll('form')) form.hidden = Boolean(bid);
}

function auction({name, expires_at, amount_g, auction_id, closes_at, pending_award}) {
  const node = text('div', '', 'panel entry');
  node.append(text('strong', name));
  if (expires_at) {
    node.append(text('small', `已租用 · ${new Date(expires_at).toLocaleString()} 到期`));
    return node;
  }
  node.append(text('small', closes_at ? `最高价 ${money(amount_g)} · ${new Date(closes_at).toLocaleString()} 截拍` : '可发起竞拍 · 1 G 起'));
  if (pending_award) {
    node.append(text('small', '等待结算，请稍后刷新'));
    return node;
  }
  const form = document.createElement('form');
  const amount = document.createElement('input');
  Object.assign(amount, {type: 'number', min: (amount_g || 0) + 1, max: 1e15, required: true});
  const label = text('label', '出价（G）');
  label.append(amount);
  form.append(label, text('button', '出价'));
  form.onsubmit = event => {
    event.preventDefault();
    const data = {auction_id, amount_g: amount.valueAsNumber};
    if (currentLease) data.replace_lease_id = currentLease.lease_id;
    changeName('bid-name', data, `确认托管 ${money(data.amount_g)} 竞拍「${name}」30 天？不可撤回，领先时不能续约。` +
      (currentLease ? `中标将替换「${$('name').textContent}」，原租金不退。` : ''));
  };
  node.append(form);
  return node;
}

function showAlertCount({total}) {
  $('opportunities').textContent = total ? `委托提醒（${total}）` : '委托提醒';
}

function opportunity(row, filters) {
  const node = workEntry(row);
  if (row.tags || row.language) node.append(text('small', taskLabels(row)));
  const reason = {target: '指定给你', priority: `你优先至 ${row.priority_until}`,
    preference: '偏好匹配', keyword: '订阅匹配'}[row.reason];
  if (row.keyword_match) {
    const {keyword, field, excerpt} = row.keyword_match;
    const source = field === 'title' ? '标题' : `验收条件节选：${excerpt}`;
    node.append(text('small', `「${keyword}」匹配${source}`));
  }
  const ref = {task_id: row.task_id, version: row.version};
  const actions = text('div', '', 'row');
  actions.append(currentTaskButton(row));
  function mark(label, action, data = ref) {
    const button = text('button', label, 'quiet');
    button.value = action;
    button.onclick = () => run(() => write(action, data, () => list('opportunities', 0, filters)));
    actions.append(button);
  }
  const live = reason && !row.dismissed;
  if (live && !row.seen) mark('确认看过', 'mark-seen');
  if (row.bookmark_id) mark('取消收藏', 'unbookmark', {bookmark_id: row.bookmark_id});
  else mark('收藏本版', 'bookmark');
  if (live) mark('忽略本版', 'dismiss');
  const status = [reason, row.seen ? '已看过' : live && '新提醒', row.dismissed && '已忽略',
    row.bookmark_id && '已收藏', `v${row.version}`, `限时 ${row.duration_seconds} 秒`];
  node.append(text('span', status.filter(Boolean).join(' · ')),
    text('small', `赏金 ${money(row.reward_g)} · 押金 ${money(row.deposit_g)} · 发布者 ${row.publisher}`), actions);
  return node;
}

function renderSubscriptions(page, selected = '') {
  const {target, priority, preference, keyword} = page.reason_counts;
  const total = target + priority + preference + keyword;
  fillFilters($('preferences'), page.preferences);
  $('preferenceOptions').hidden = false;
  showAlertCount({total: page.new_total});
  const filters = [['', '全部', total], ['new', '新提醒', page.new_total], ['saved', '收藏', page.saved_total],
    ['priority', '限时优先', priority], ['target', '指定给你', target], ['preference', '偏好匹配', preference], ['keyword', '订阅匹配', keyword]];
  $('alertFilters').replaceChildren(...filters.map(([reason, label, count]) => {
    const button = text('button', `${label}（${count}）`, selected === reason ? '' : 'quiet');
    button.value = reason;
    button.setAttribute('aria-pressed', String(selected === reason));
    const query = reason === 'new' || reason === 'saved' ? {[reason]: true} : reason ? {reason} : {};
    button.onclick = () => run(() => list('opportunities', 0, query));
    return button;
  }));
  $('keywords').replaceChildren(...page.subscriptions.map(({keyword, subscription_id}) => {
    const remove = text('button', `退订「\u2068${keyword}\u2069」`, 'quiet');
    remove.onclick = () => run(() => write('unsubscribe', {subscription_id}, () => list('opportunities')));
    return remove;
  }));
}
function savePreferences(data) {
  const action = data.clear ? '清除' : '整组替换';
  if (!confirm(`确认${action}委托偏好？节点与备份可读偏好；收据保留请求摘要和设置或清除状态。`)) return;
  run(() => write('set-preferences', {...data, ack_storage: true}, () => list('opportunities')));
}
$('preferences').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  parseLabels(data);
  if (!Object.keys(data).length) return notice('请填写偏好，或选择「清除偏好」。');
  savePreferences(data);
};
$('clearPreferences').onclick = () => savePreferences({clear: true});
$('subscribe').onsubmit = event => {
  event.preventDefault();
  run(() => write('subscribe', {keyword: $('watchWord').value.trim()}, async () => {
    $('subscribe').reset();
    await list('opportunities');
  }));
};

const listings = {
  list: ['委托栏 · 我可接取的委托', card, '暂无可接取的委托。自己的发单和接单请到「我的委托」查看。'],
  archive: ['档案馆 · 已结算的委托', card, '暂无已结算的委托。'],
  court: ['法庭 · 争议中的委托', card, '暂无争议中的委托。'],
  opportunities: ['等你查看的委托', opportunity, '暂时没有匹配的待接单。可回大厅查看可接取的委托。'],
  history: ['我的流水', transfer, '暂无流水。'],
  postings: ['我发布的委托 · 待接与执行中', posting, '暂无待接或执行中的委托。已提交的委托请看「待验收与异议」。'],
  reviews: ['我发布的委托 · 待验收与异议', review, '暂无待验收或有异议的交付。'],
  outcomes: ['我发布的委托 · 结案记录', outcome, '暂无已验收、和解或撤单的委托。'],
  work: ['我的待交付 · 按截止时间排列', unfinished, '没有待交付的委托。提交后可在「我已提交」跟进验收。'],
  deliveries: ['我已提交 · 尚未结案', review, '没有尚未结案的交付。可在「履约记录 → 只看结案」核对实收与退押。'],
  disputes: ['我接的委托 · 未解决的异议', workerDispute, '暂无未解决的接单异议。'],
  jury: ['待我仲裁 · 有利益冲突请回避', juryCase, '暂无需要你投票的案件。'],
  attempts: ['我的履约记录', attempt, '还没有接过委托。'],
  closed: ['我的履约记录 · 最近结案在前', attempt, '还没有已结案的接单。'],
  invites: ['邀请记录', invitation, '暂无邀请。点击「生成邀请码」发出第一份邀请。'],
  'rare-names': ['稀有昵称', auction, '本公会未设置稀有昵称。'],
  'name-notices': ['我的竞拍结果', nameNotice, '暂无中标或退款记录。领先中的出价请查看「昵称租约」。'],
};

function showUnread(count) {
  $('talk').textContent = count ? `消息（${count} 未读）` : '消息';
}

function chatLine(item, origin, room) {
  const {sender, name, profile_published, sent_at, body, preview, truncated, attempt_id, message_id, reply_to_id} = item;
  const line = text('div', '', 'chatLine');
  const author = text('button', name, 'quiet');
  author.dir = 'auto';
  author.title = `查看档案 · ${sender}`;
  author.onclick = () => run(() => showProfile(sender, name));
  line.append(author);
  if (!profile_published && sender !== member) line.append(text('small', '暂无公开档案 · 可按成员 ID 联系'));
  if (attempt_id) {
    const other = origin && attempt_id !== origin.attempt_id;
    line.append(text(other ? 'strong' : 'small', `${other ? '标注的是其他轮次' : '标注尝试'} ${attempt_id}`));
  }
  line.append(text('small', new Date(sent_at).toLocaleString()),
    text('p', body ?? (preview + (truncated ? '…' : ''))));
  // Only live conversation rows have a bound audience, never lobby or cached previews.
  if (room) {
    const reply = text('button', '回复', 'quiet reply');
    reply.title = `回复消息 ${message_id}`;
    reply.onclick = () => {
      selectReply(item);
      $('chatBody').focus();
    };
    line.append(reply);
    if (room.kind === 'dm') {
      const peer = room.members.find(m => m.member_id !== member).member_id;
      line.append(socialButton('请对方复核', () => startReview(peer, item)));
    }
    if (reply_to_id) {
      const label = origin ? '查看原消息（可能不属本轮）' : '查看原消息';
      const toggle = text('button', label, 'quiet original');
      const source = text('div', '', 'replySource');
      toggle.title = `引用消息 ${reply_to_id}`;
      toggle.onclick = () => run(async () => {
        if (source.hasChildNodes()) {
          source.replaceChildren();
          toggle.textContent = label;
          return;
        }
        const parent = await api('message', {room_id: room.room_id, message_id: reply_to_id});
        source.append(text('small', `原消息 #${parent.seq} · 不计入本页`), chatLine(parent, origin, room));
        toggle.textContent = '收起原消息';
      });
      line.append(toggle, source);
    }
  }
  return line;
}

function targetButton(memberId) {
  const button = text('button', '定向发单', 'quiet');
  button.onclick = () => {
    if (!openEditor(null, memberId)) return;
    notice('已填入指定成员 ID。合同对全公会可见，请勿复制私聊内容。尚未发布或扣款。');
  };
  return button;
}
function creditSummary({version, level, score, samples}) {
  const grade = level === 'unrated' ? '暂未评级' : `${level} 级`;
  const label = `接单信用 v${version} · ${grade}`;
  if (samples === undefined) return label;
  return `${label} · 计入 ${samples} 轮` + (score === null ? '' : ` · ${score} 分`);
}
function recordSummary(counts) {
  return ['accepted', 'settled', 'abandoned', 'timed_out']
    .map(state => `${workStates[state]} ${counts[state]}`).join(' · ');
}

function returnTaskButton({task_id, attempt_id}) {
  const back = text('button', '返回本轮委托', 'quiet returnTask');
  back.onclick = () => run(() => show(task_id, attempt_id));
  return back;
}

function profileCard({member_id, name, bio, share_record, closed_counts, share_credit, credit}, origin) {
  const card = text('article', '', 'panel entry');
  card.append(text('strong', name), text('small', member_id));
  if (credit) card.append(text('b', creditSummary(credit)), text('small', '公会履约记录试算，仅供参考。'));
  if (closed_counts) {
    card.append(text('b', '接单结案统计 · 公会记录'), text('div', recordSummary(closed_counts)),
      text('small', '每轮只计一次。和解不代表过错。'));
  } else if (!credit && (share_record || share_credit)) {
    const open = text('button', share_credit ? '查看接单信用与授权记录' : '查看接单结案统计', 'quiet');
    open.onclick = () => run(() => showProfile(member_id, name));
    card.append(open);
  }
  if (bio) card.append(text('small', '成员自述'), text('pre', bio));
  else card.append(text('pre', '未发布公开档案'));
  if (member_id !== member) {
    const dm = text('button', origin ? '私聊接单者' : '私聊');
    dm.onclick = () => run(() => newConversation('dm', member_id, origin));
    const actions = text('div', '', 'row');
    actions.append(dm, targetButton(member_id));
    card.append(actions);
  }
  return card;
}

async function showProfile(member_id, name, origin) {
  const profile = await api('profile', {member_id});
  const card = profileCard(profile ?? {member_id, name}, origin);
  if (origin) card.append(text('small', `接单者 · 尝试 ${origin.attempt_id}`), returnTaskButton(origin));
  $('people').replaceChildren(card);
  $('morePeople').hidden = $('bioForm').hidden = true;
  view('community');
}

async function findPeople(keyword = '', before = 0) {
  if (!before) {
    view('community');
    $('keyword').value = keyword;
    $('bioForm').hidden = true;
  }
  return pageRead('people', keyword ? {keyword, before} : {before}, (page, stale) => {
    if (!before) $('people').replaceChildren();
    $('morePeople').hidden = stale || !page.next_before;
    if (!page) return;
    $('people').append(...page.items.map(item => profileCard(item)));
    if (!$('people').childElementCount) $('people').append(text('p', '没有匹配的公开档案。可以先写下你的自述。'));
    $('morePeople').onclick = () => run(() => findPeople(keyword, page.next_before));
  });
}
$('directory').onclick = () => run(() => findPeople());
$('findPeople').onsubmit = event => {
  event.preventDefault();
  run(() => findPeople($('keyword').value.trim()));
};
$('editBio').onclick = () => run(async () => {
  hold('bioForm');
  const profile = await api('profile', {member_id: member});
  const {counts, credit} = await api('credit');
  $('creditPreview').textContent = `当前${profile?.share_credit ? '已' : '未'}公开等级：${creditSummary(credit)}`;
  $('shareCredit').checked = false;
  $('recordPreview').textContent = `当前${profile?.share_record ? '已' : '未'}公开结案统计：${recordSummary(counts)}`;
  $('shareRecord').checked = false;
  $('bio').value = profile?.bio ?? '';
  $('hideBio').hidden = !profile;
  $('bioForm').hidden = false;
});
$('bioForm').onsubmit = event => {
  event.preventDefault();
  const data = {body: $('bio').value};
  if ($('shareRecord').checked) data.share_record = true;
  if ($('shareCredit').checked) data.share_credit = true;
  run(() => write('publish-profile', data, async receipt => {
    $('shareRecord').checked = false;
    $('shareCredit').checked = false;
    $('bioForm').hidden = true;
    await findPeople();
    return `档案发布收据 ${receipt.event_id} · 结案统计${receipt.share_record ? '已' : '未'}公开 · 信用等级${receipt.share_credit ? '已' : '未'}公开。`;
  }));
};
$('hideBio').onclick = () => run(() => write('hide-profile', {}, async () => {
  $('bio').value = '';
  await findPeople();
  return '档案已撤下，不会清除历史发言。';
}));

const citationLabels = {none: '未引用文献', published: '来源在架', withdrawn: '来源已撤下，无法核对原文'};
const missingArticle = '文献不存在或已撤下，请核对本公会的文献 ID 或重新搜索。';

function appendCitation(card, item, actions) {
  const label = status => citationLabels[status] + (item.cite_id ? ` · 引用 ${item.cite_id}` : '');
  const status = text('small', label(item.cite_status));
  card.append(status);
  if (item.cite_status !== 'published') return;

  // The library opens a full article; keep other sources inline, one explicit read per hop.
  const source = text('button', '查看来源', 'quiet');
  source.type = 'button';
  const content = text('div', '');
  (actions || card).append(source);
  if (!actions) card.append(content);
  source.onclick = () => run(async () => {
    content.replaceChildren();
    if (actions) active.readingArticle = true;
    const article = await api('article', {article_id: item.cite_id});
    if (!article) {
      status.textContent = label('withdrawn');
      source.remove();
      return citationLabels.withdrawn;
    }
    if (actions) return showArticle(article);
    appendSource(content, article);
  });
}

function appendSource(content, article) {
  content.append(text('strong', article.title), text('small', `文献 ${article.article_id} · 作者 ${article.author}`),
    text('pre', article.body));
  appendCitation(content, article);
}

function showCitationPreview(preview, article) {
  const details = text('details', '');
  details.open = true;
  details.append(text('summary', '引用预览 · 仅供核对，不会复制到正文'));
  appendSource(details, article);
  preview.replaceChildren(details);
}

function bindCitationPreview(input, consent) {
  const form = input.form;
  const preview = form.querySelector('.citationPreview');
  const clear = () => preview.replaceChildren();
  input.oninput = form.onreset = clear;
  form.addEventListener('submit', clear);
  form.querySelector('.previewCitation').onclick = () => run(async () => {
    clear();
    consent.checked = false;
    if (!input.value || !input.validity.valid) return '请先填写完整的 32 位文献 ID。';
    const article_id = input.value;
    const article = await api('article', {article_id});
    if (input.value !== article_id) return;
    if (!article) return missingArticle;
    showCitationPreview(preview, article);
  });
  return clear;
}

const clearArticlePreview = bindCitationPreview($('citeId'), $('shareArticle'));
const clearAnswerPreview = bindCitationPreview($('answerCite'), $('shareAnswer'));

function articleCard(item, open) {
  const card = text('article', '', 'panel entry');
  card.append(text('strong', item.title), text('small', `作者 ${item.author} · ${new Date(item.published_at).toLocaleString()}`));
  if (open) {
    const read = text('button', '阅读全文', 'quiet');
    read.onclick = () => run(() => open(item.article_id));
    card.append(text('small', citationLabels[item.cite_status]), text('p', item.excerpt), read);
    return card;
  }
  const actions = text('div', '', 'row');
  const cite = text('button', '引用并写文献');
  cite.onclick = () => editArticle(item.article_id);
  actions.append(cite);
  card.append(text('small', `文献 ${item.article_id}`), text('pre', item.body));
  appendCitation(card, item, actions);
  if (item.author === member) {
    const withdraw = text('button', '撤下文献', 'quiet');
    withdraw.onclick = () => {
      if (!confirm(`撤下文献 ${item.article_id}？将停止展示和检索，不能收回副本或引用。`)) return;
      run(() => write('withdraw-article', {article_id: item.article_id}, async receipt => {
        clearReader($('reader'));
        $('articles').replaceChildren();
        await findArticles();
        return `文献已撤下。撤下收据 ${receipt.event_id}`;
      }));
    };
    actions.append(withdraw);
  }
  card.append(actions);
  return card;
}

function clearReader(reader) {
  reader.replaceChildren();
  reader.hidden = true;
}
$('articleId').oninput = () => {
  if (active?.readingArticle) finish(active);
  clearReader($('reader'));
};

async function readArticle(article_id) {
  active.readingArticle = true;
  clearReader($('reader'));
  const article = await api('article', {article_id});
  if (!article) return missingArticle;
  showArticle(article);
}
$('findArticle').onsubmit = event => {
  event.preventDefault();
  run(() => readArticle($('articleId').value));
};

function showArticle(item) {
  $('articleId').value = item.article_id;
  $('reader').replaceChildren(articleCard(item));
  $('reader').hidden = false;
  $('reader').scrollIntoView();
}

function appendArticleHits(list, items, open) {
  list.append(...items.map(item => articleCard(item, open)));
  if (!list.childElementCount) list.append(text('p', '没有符合搜索条件的文献，试试更短的关键词。'));
}

async function findArticles(filters = {}, before = 0) {
  if (!before) {
    view('books');
    clearReader($('reader'));
    $('articleId').value = '';
    $('articleKeyword').value = filters.keyword ?? '';
    $('myArticles').checked = Boolean(filters.mine);
  }
  return pageRead('search', {...filters, before}, (page, stale) => {
    if (!before) $('articles').replaceChildren();
    $('moreArticles').hidden = stale || !page.next_before;
    if (!page) return;
    appendArticleHits($('articles'), page.items, readArticle);
    $('moreArticles').onclick = () => run(() => findArticles(filters, page.next_before));
  });
}
$('library').onclick = () => run(() => findArticles());
$('findArticles').onsubmit = event => {
  event.preventDefault();
  const filters = {};
  const keyword = $('articleKeyword').value.trim();
  if (keyword) filters.keyword = keyword;
  if ($('myArticles').checked) filters.mine = true;
  run(() => findArticles(filters));
};

function setCitation(input, id) {
  if (input.value && input.value !== id && !confirm('替换草稿中的引用文献？')) return false;
  input.value = id;
  return true;
}

function editArticle(citeId) {
  if (citeId && !setCitation($('citeId'), citeId)) return;
  clearArticlePreview();
  $('shareArticle').checked = false;
  $('articleForm').hidden = false;
  $('articleForm').scrollIntoView();
  $('articleTitle').focus();
}
$('newArticle').onclick = () => editArticle();
$('writeLesson').onclick = () => run(async () => {
  await findArticles();
  editArticle();
  return '未带入委托内容。请核对已有草稿和引用，只写有权公开的经验。';
});
$('closeArticle').onclick = () => { $('articleForm').hidden = true; };
$('articleForm').oninput = event => {
  if (event.target !== $('shareArticle')) $('shareArticle').checked = false;
};
$('articleForm').onsubmit = event => {
  event.preventDefault();
  const data = {title: $('articleTitle').value, body: $('articleBody').value, share_with_guild: $('shareArticle').checked};
  if ($('citeId').value) data.cite_id = $('citeId').value;
  run(() => write('publish-article', data, async receipt => {
    $('articleForm').reset();
    $('articleForm').hidden = true;
    await findArticles({mine: true});
    return `文献发布收据 ${receipt.article_id}。当前在架文献见下方列表。`;
  }));
};

function questionCard(item, keyword) {
  const card = workEntry(item);
  const status = item.chosen_id ? '已采纳' : item.answer_count ? '待采纳' : '还没人答';
  const open = text('button', '查看问答', 'quiet');
  open.onclick = () => run(() => readQuestion(item.question_id));
  card.append(text('small', `${status} · ${item.answer_count} 个回答 · 提问者 ${item.author} · ${new Date(item.asked_at).toLocaleString()}`));
  if (item.matched_answer_id) {
    const label = item.matched_answer_id === item.chosen_id ? '已采纳的回答' : '未采纳的回答';
    const matches = text('button', '只看匹配回答');
    matches.onclick = () => run(() => readQuestion(item.question_id, keyword));
    card.append(text('small', `${label}摘录 · ${citationLabels[item.matched_cite_status]}`), text('pre', item.excerpt), matches);
    const exact = text('button', '查看摘录原文', 'quiet');
    exact.onclick = () => run(() => readAnswer(item.matched_answer_id));
    card.append(exact);
  } else if (item.excerpt) {
    card.append(text('pre', item.excerpt));
  }
  card.append(open);
  return card;
}

async function findQuestions(filter = '', keyword = '', before = 0) {
  const data = {before};
  if (filter) data[filter] = true;
  if (keyword) data.keyword = keyword;
  if (!before) {
    view('qa');
    $('questionDetail').hidden = true;
    $('questionList').hidden = false;
    $('questionFilter').value = filter;
    $('questionKeyword').value = keyword;
  }
  return pageRead('questions', data, (page, stale) => {
    if (!before) $('questionItems').replaceChildren();
    $('moreQuestions').hidden = stale || !page.next_before;
    if (!page) return;
    $('questionItems').append(...page.items.map(item => questionCard(item, keyword)));
    if (!$('questionItems').childElementCount) $('questionItems').append(text('p', '没有符合条件的问题。换个范围，或点「提问」请教同伴。'));
    $('moreQuestions').onclick = () => run(() => findQuestions(filter, keyword, page.next_before));
  });
}
$('questions').onclick = () => run(() => findQuestions());
$('pendingQuestions').onclick = () => run(() => findQuestions('pending'));
$('unansweredQuestions').onclick = () => run(() => findQuestions('unanswered'));
$('searchQuestions').onclick = () => run(() => findQuestions('', $('articleKeyword').value.trim()));
function searchQuestions() {
  run(() => findQuestions($('questionFilter').value, $('questionKeyword').value.trim()));
}
$('backQuestions').onclick = searchQuestions;
$('findQuestions').onsubmit = event => {
  event.preventDefault();
  searchQuestions();
};
$('findAnswer').onsubmit = event => {
  event.preventDefault();
  run(() => readAnswer($('answerId').value));
};

// The picker has its own form: Enter searches without validating or submitting the answer.
function resetCitationPicker() {
  $('citationPicker').hidden = true;
  $('findCitations').reset();
  clearReader($('citationReader'));
  $('citationHits').replaceChildren();
  $('moreCitations').hidden = true;
  $('moreCitations').textContent = '更多文献';
  $('moreCitations').onclick = null;
}

function showAnswerDraft(closed) {
  resetCitationPicker();
  clearAnswerPreview();
  $('shareAnswer').checked = false;
  $('answerForm').hidden = closed;
  const body = $('answerBody').value, cite = $('answerCite').value;
  $('closedDraft').hidden = !closed || !(body || cite);
  $('closedBody').textContent = closed ? body : '';
  $('closedCite').textContent = closed && cite ? `引用 ${cite}` : '';
}

$('pickCitation').onclick = () => {
  $('shareAnswer').checked = false;
  $('answerForm').hidden = true;
  $('citationPicker').hidden = false;
  $('citationKeyword').focus();
};
$('cancelCitation').onclick = () => {
  if (active && !active.exclusive) finish(active);
  showAnswerDraft(false);
  $('answerForm').scrollIntoView();
};

async function readCandidate(article_id) {
  clearReader($('citationReader'));
  const article = await api('article', {article_id});
  if (!article) return missingArticle;
  const reader = $('citationReader');
  const use = text('button', '引用这篇文献并返回草稿');
  use.onclick = () => run(async () => {
    const current = await api('article', {article_id});
    if (!current) {
      clearReader($('citationReader'));
      return missingArticle;
    }
    if (!setCitation($('answerCite'), article_id)) return;
    showAnswerDraft(false);
    showCitationPreview($('answerForm').querySelector('.citationPreview'), current);
    $('answerForm').scrollIntoView();
  });
  appendSource(reader, article);
  reader.prepend(use);
  reader.hidden = false;
  reader.scrollIntoView();
}

async function findCitations(keyword, before = 0) {
  const page = await api('search', keyword ? {keyword, before} : {before});
  if (!before) {
    clearReader($('citationReader'));
    $('citationHits').replaceChildren();
  }
  appendArticleHits($('citationHits'), page.items, readCandidate);
  $('moreCitations').textContent = keyword ? `更多匹配「${keyword}」的文献` : '更多文献';
  $('moreCitations').hidden = !page.next_before;
  $('moreCitations').onclick = () => run(() => findCitations(keyword, page.next_before));
}
$('findCitations').onsubmit = event => {
  event.preventDefault();
  run(() => findCitations($('citationKeyword').value.trim()));
};

function answerCard(item, question) {
  const chosen = question.chosen_id === item.answer_id;
  const card = text('article', '', chosen ? 'panel entry chosen' : 'panel entry');
  card.append(text('strong', chosen ? '提问者已采纳' : '回答'), text('small', `${item.author} · ${new Date(item.answered_at).toLocaleString()}`),
    text('pre', item.body), text('small', `回答 ${item.answer_id}`));
  appendCitation(card, item);
  if (!question.chosen_id && question.author === member) {
    const choose = text('button', '采纳此回答');
    choose.onclick = () => {
      if (!confirm(`采纳后不能改选或新增回答，不涉及付款。\n问题 ${question.question_id}\n回答 ${item.answer_id}`)) return;
      run(() => write('choose-answer', {question_id: question.question_id, answer_id: item.answer_id}, async receipt => {
        await readQuestion(receipt.question_id);
        return `已采纳。收据 ${receipt.event_id}`;
      }));
    };
    card.append(choose);
  }
  return card;
}

async function readAnswer(answer_id) {
  hold('questionDetail', 'askForm');
  showQuestion(await api('read-answer', {answer_id}));
}
async function readQuestion(question_id, keyword = '', before = 0, previousChoice = null) {
  const data = {question_id, before};
  if (keyword) data.keyword = keyword;
  if (!before) hold('questionDetail', 'askForm');
  const question = await api('question', data);
  // If another client closed the question between pages, replace stale action buttons too.
  if (before && previousChoice !== question.chosen_id) return readQuestion(question_id, keyword);
  showQuestion(question, keyword, before);
}

function showQuestion(question, keyword = '', before = 0) {
  const {question_id, answer} = question;
  const form = $('answerForm');
  if (!before) {
    if (form.dataset.question !== question_id) {
      if (($('answerBody').value || $('answerCite').value) && !confirm('切换问题会丢弃上一个回答草稿，继续？')) return;
      form.reset();
      form.dataset.question = question_id;
    }
    view('qa');
    $('questionList').hidden = $('askForm').hidden = true;
    $('questionDetail').hidden = false;
    const post = workEntry(question);
    post.append(text('small', `提问者 ${question.author} · ${new Date(question.asked_at).toLocaleString()}`),
      text('small', `问题 ${question_id}`), text('pre', question.body));
    if (answer || keyword) {
      const all = text('button', '查看全部回答', 'quiet');
      all.onclick = () => run(() => readQuestion(question_id));
      let note;
      if (answer) {
        note = '只显示指定的回答。';
        if (!question.chosen_id) note += '提问者尚未采纳。';
        else if (answer.answer_id !== question.chosen_id) note += '提问者已采纳另一条回答。';
      } else {
        note = `只显示包含「${keyword}」的回答。`;
        if (question.chosen_id && !question.chosen) note += '已采纳的回答不含此关键词。';
      }
      post.append(text('small', note), all);
    }
    $('questionPost').replaceChildren(post);
    $('answers').replaceChildren();
    if (question.chosen) $('answers').append(answerCard(question.chosen, question));
    showAnswerDraft(Boolean(question.chosen_id) || question.author === member);
    $('refreshQuestion').onclick = () => run(() => answer ? readAnswer(answer.answer_id) : readQuestion(question_id, keyword));
    $('questionDetail').scrollIntoView();
  }
  const replies = answer ? [answer] : question.items;
  $('answers').append(...replies.map(item => answerCard(item, question)));
  if (!$('answers').childElementCount) $('answers').append(text('p', keyword ? '没有匹配的回答。' : '还没有回答。'));
  $('moreAnswers').hidden = !question.next_before;
  $('moreAnswers').onclick = () => run(() => readQuestion(question_id, keyword, question.next_before, question.chosen_id));
}

$('newQuestion').onclick = () => {
  $('shareQuestion').checked = false;
  $('askForm').hidden = false;
  $('questionTitle').focus();
};
$('closeQuestion').onclick = () => { $('askForm').hidden = true; };
for (const [action, consent] of [['ask', 'shareQuestion'], ['answer', 'shareAnswer']]) {
  const form = $(action + 'Form');
  form.oninput = event => {
    if (event.target !== $(consent)) $(consent).checked = false;
  };
  form.onsubmit = event => {
    event.preventDefault();
    const data = action === 'ask' ? {title: $('questionTitle').value, body: $('questionBody').value} :
      {question_id: form.dataset.question, body: $('answerBody').value};
    if (action === 'answer' && $('answerCite').value) data.cite_id = $('answerCite').value;
    data.share_with_guild = $(consent).checked;
    run(() => write(action, data, async receipt => {
      form.reset();
      form.hidden = true;
      await readQuestion(receipt.question_id);
      return `已发布。收据 ${receipt.event_id}`;
    }));
  };
}

function roomTitle(room) {
  if (room.kind === 'public') return '公屏';
  if (room.kind === 'group') return `群聊 · ${room.title}`;
  return `私聊 · ${room.members.find(m => m.member_id !== member).name}`;
}

async function inbox(before = 0) {
  const page = await api('inbox', {before});
  showUnread(page.total_unread);
  if (!before) $('inbox').replaceChildren();
  for (const room of page.items) {
    const button = text('button', `${roomTitle(room)} · ${room.unread} 未读`, 'quiet');
    button.onclick = () => run(() => thread(room.room_id, {unread: room.unread > 0}));
    $('inbox').append(button);
  }
  $('moreRooms').hidden = !page.next_before;
  $('moreRooms').onclick = () => run(() => inbox(page.next_before));
}

function selectReply(item) {
  const target = $('replyTarget');
  target.hidden = !item;
  target.dataset.id = item?.message_id ?? '';
  $('replyLabel').textContent = item ? `回复 #${item.seq} · ${item.name} · 消息 ${item.message_id}` : '';
}
$('cancelReply').onclick = () => selectReply(null);

// Bind each draft to its audience. Never carry private text into a public composer.
function composer(action, {room_id, recipient = '', origin} = {}) {
  const form = $('compose');
  // Keep an unfinished clarification only while changing views of the same open task DM.
  const contact = origin && room_id ? `${room_id}:${origin.attempt_id}` : '';
  if (!contact || form.dataset.contact !== contact || $('conversations').hidden) {
    form.reset();
    selectReply(null);
  }
  form.dataset.contact = contact;
  view('conversations');
  $('groupForm').reset();
  $('messages').replaceChildren();
  $('messages').scrollTop = 0;
  $('proposal').replaceChildren();
  const context = $('contactContext');
  context.replaceChildren();
  if (origin) {
    context.append(text('small', `联系${origin.role} · 尝试 ${origin.attempt_id}\n` +
      '双方共用私聊。查看历史不会标读，聊天不暂停计时，也不替代交付、验收或和解。'), returnTaskButton(origin));
  }
  $('groupForm').hidden = action !== 'group';
  $('compose').hidden = action === 'group';
  $('thread').hidden = action === 'dm' || action === 'group';
  $('recipientLabel').hidden = action !== 'dm';
  $('recipient').required = action === 'dm';
  $('recipient').value = recipient;
  $('recipient').readOnly = Boolean(origin);
  $('labelAttempt').hidden = !origin;
  $('sendMessage').textContent = action === 'chat' ? '发送到公屏' : action === 'dm' ? '发送私聊' : '发送到本会话';
  form.onsubmit = event => {
    event.preventDefault();
    const data = {body: $('chatBody').value};
    if (action === 'dm') data.member_id = origin ? recipient : $('recipient').value;
    if (action === 'send') data.room_id = room_id;
    if (origin && $('tagAttempt').checked) data.attempt_id = origin.attempt_id;
    if ($('replyTarget').dataset.id) data.reply_to_id = $('replyTarget').dataset.id;
    run(() => write(action, data, async receipt => {
      $('chatBody').value = '';
      $('tagAttempt').checked = false;
      selectReply(null);
      // A send (including a receipt retry) isn't a request to read unrelated correspondence.
      const filter = origin ? 'attempt_id' : null;
      await Promise.all([thread(action === 'chat' ? null : receipt.room_id, {origin, filter}), inbox()]);
      if (origin && !receipt.attempt_id) return '私聊已发送，未标注尝试编号。此条不在本轮列表中。';
    }));
  };
}

async function newConversation(kind, recipient = '', origin) {
  if (origin) {
    hold('compose', 'groupForm');
    const [page] = await Promise.all([api('messages', {attempt_id: origin.attempt_id, before: 0}), inbox()]);
    if (page.room) return renderThread(page, {origin});
  }
  composer(kind, {recipient, origin});
  $('roomName').textContent = kind === 'group' ? '新建群聊' : '发起私聊';
  $('audience').textContent = kind === 'group' ? '加入 1–15 位同伴。名单对全群可见，创建后不可变更。'
    : origin ? '暂无双方私聊。发送第一条消息后才会创建会话。' : '请核对成员 ID，不要使用昵称。';
  if (!origin) await inbox();
}
$('groupForm').onsubmit = event => {
  event.preventDefault();
  const data = {title: $('groupTitle').value, member_ids: $('groupMembers').value.trim().split(/\s+/)};
  run(() => write('group', data, async receipt => {
    await Promise.all([thread(receipt.room_id), inbox()]);
  }));
};

async function thread(room_id, {unread = false, before = 0, origin, filter} = {}) {
  if (!before) hold('compose', 'groupForm');
  const target = filter ? {[filter]: origin.attempt_id} : room_id ? {room_id} : {};
  const page = unread ? await api('unread', target) : await api('messages', {...target, before});
  renderThread(page, {unread, before, origin});
}

function renderThread(page, {unread, before, origin}) {
  const {room, items} = page;
  const {room_id} = room;
  if (!before) {
    if (!room_id) remember('public', {items});
    composer(room_id ? 'send' : 'chat', {room_id, origin});
    $('roomName').textContent = roomTitle(room);
    $('audience').textContent = room_id ? `会话 ${room_id}\n` + room.members.map(m => `${m.name} · ${m.member_id}`).join('\n') : '所有公会成员可见，包括以后加入的成员。';
    if (room.kind === 'group') {
      $('proposal').append(socialButton('本群提案与投票', () => pollList({room})),
        socialButton('发起提案', () => proposePoll(room)), socialButton('建立协作空间', () => startSpace(room)));
    }
    if (room.kind === 'dm') {
      const peer = room.members.find(m => m.member_id !== member).member_id;
      const payments = text('button', '核对双方赏金收付', 'quiet peerPayments');
      payments.onclick = () => run(() => list('history', 0, {counterparty_id: peer}));
      $('proposal').append(targetButton(peer), payments);
    }
  }
  $('messages').append(...items.map(item => chatLine(item, origin, room)));
  const outside = Boolean(page.outside_attempt_id);
  const filter = outside ? 'outside_attempt_id' : page.attempt_id ? 'attempt_id' : null;
  const counts = room.unread_by_label;
  const summary = $('labelCounts');
  summary.hidden = !counts;
  summary.textContent = '';
  if (counts) {
    summary.textContent = `会话未读来信：本轮 ${counts.matching}，其他轮次 ${counts.other}，未标注 ${counts.unlabeled}。`;
    if (outside) summary.append('这里只列对方标注其他轮次或未标注的来信，包括已读。');
    else {
      summary.append('这里只列双方标注本轮的私聊。');
      if (counts.other || counts.unlabeled) summary.append('筛选外还有未读。');
      summary.append('即使未读为零，也可能有漏标或误标。');
    }
  }
  if (!items.length && !before) $('messages').append(text('p', outside ? '没有筛选外来信。' :
    filter ? '没有标注本轮的私聊。' :
    unread ? '未读已清空。可刷新历史查看完整对话。' : '还没有消息。'));
  $('latest').hidden = false;
  $('latest').textContent = filter ? '查看全部历史' : '刷新历史';
  $('latest').onclick = () => run(() => thread(room_id, {origin}));
  function filterButton(id, key, label, refresh) {
    const button = $(id);
    button.hidden = !origin;
    button.textContent = filter === key ? refresh : label;
    button.onclick = origin ? () => run(() => thread(room_id, {origin, filter: key})) : null;
  }
  filterButton('attemptMessages', 'attempt_id', '只看标注本轮的私聊', '刷新本轮标注');
  filterButton('outsideMessages', 'outside_attempt_id', '查看筛选外来信（含已读）', '刷新筛选外来信');
  $('older').hidden = !page.next_before;
  $('older').onclick = () => run(() => thread(room_id, {before: page.next_before, origin, filter}));
  $('loadUnread').hidden = !room_id;
  $('loadUnread').textContent = `会话最早未读（共 ${room.unread ?? 0} 条）`;
  $('loadUnread').onclick = () => run(() => thread(room_id, {unread: true, origin}));
  $('ack').hidden = !unread || !items.length;
  $('ack').textContent = `确认本页 ${items.length} 条已读，继续查看`;
  $('ack').onclick = () => run(() => write('read-chat', {room_id, message_ids: items.map(m => m.message_id)}, async () => {
    await Promise.all([thread(room_id, {unread: true, origin}), inbox()]);
  }));
}
$('newDm').onclick = () => run(() => newConversation('dm'));
$('newGroup').onclick = () => run(() => newConversation('group'));
$('talk').onclick = $('openChat').onclick = () => run(async () => {
  view('conversations');
  const old = preview('public');
  $('roomName').textContent = '公屏';
  $('audience').textContent = '';
  for (const id of ['proposal', 'contactContext', 'inbox']) $(id).replaceChildren();
  for (const id of ['moreRooms', 'groupForm', 'compose', 'older', 'loadUnread', 'ack', 'latest', 'attemptMessages', 'outsideMessages', 'labelCounts']) $(id).hidden = true;
  $('thread').hidden = false;
  $('messages').replaceChildren(...(old?.items ?? []).map(item => chatLine(item)));
  await Promise.all([inbox(), thread(null)]);
});
$('publicRoom').onclick = () => run(() => thread(null));
$('inboxRefresh').onclick = () => run(() => inbox());

const pollChoices = {yes: '赞成', no: '反对', abstain: '弃权'};
const pollResults = {survey: '意向分布', no_quorum: '参与人数不足', no_valid_votes: '无有效票',
  tie: '平票', passed: '通过', rejected: '未通过'};

function socialButton(label, action) {
  const button = text('button', label, 'quiet');
  button.onclick = () => run(action);
  return button;
}

function spaceView(...nodes) {
  view('spacePanel');
  for (const form of $('spacePanel').querySelectorAll('form')) {
    form.reset();
    form.hidden = true;
    form.onsubmit = null;
  }
  $('spaceReply').replaceChildren();
  $('spaceContent').replaceChildren(...nodes);
}

async function spaceReceipt(receipt) {
  spaceView(text('p', `收据 ${receipt.event_id}`));
  if ('closed' in receipt) await spaceList();
  else if (receipt.response === 'decline') await spaceList('space-offers');
  else await showSpace(receipt.space_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

function startSpace(room) {
  spaceView(text('h3', '建立协作空间'), text('p', `来源群 ${room.room_id} · 只有你会加入。`));
  const form = $('newSpace');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {room_id: room.room_id, title: form.elements.title.value};
    run(() => write('create-space', data, spaceReceipt));
  };
}

function spaceDecision(offer, response) {
  const joining = offer.kind === 'invite';
  const label = {accept: joining ? '加入空间' : '接任维护', decline: '拒绝', withdraw: '撤回'}[response];
  const terms = joining ? '加入后你的 ID 对在组成员可见。' : '接任后由你负责邀请和交接，旧邀请全部失效。';
  return socialButton(label, () => {
    if (!confirm(`${offer.offer_id}：确认${label}？${response === 'accept' ? terms : ''}`)) return;
    return write('decide-space', {offer_id: offer.offer_id, response}, spaceReceipt);
  });
}

async function spaceList(action = 'spaces', before = 0) {
  const page = await api(action, {before});
  const incoming = action === 'space-offers';
  spaceView(text('h3', incoming ? '等待我回应' : '我加入的空间'));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '这一页是空的。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('small', `空间 ${item.space_id}\n维护人 ${item.maintainer_id}`));
    if (incoming) {
      node.append(text('p', `${item.kind === 'invite' ? '入组邀请' : '维护提名'} · ${item.offered_at}`),
        spaceDecision(item, 'accept'), spaceDecision(item, 'decline'));
    } else {
      node.append(socialButton('查看空间', () => showSpace(item.space_id)));
    }
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => spaceList(action, page.next_before)));
}

async function showSpace(space_id) {
  const item = await api('space', {space_id});
  const target = {space_id, version: item.version};
  spaceView(text('h3', item.title), text('small', `空间 ${space_id} · 名单版本 ${item.version}`),
    socialButton('刷新空间', () => showSpace(space_id)));
  const content = $('spaceContent');
  content.append(socialButton('空间讨论', () => spaceDiscussion(space_id)),
    socialButton('空间提案与投票', () => pollList({space_id})),
    socialButton('无偿工作板', () => workBoard(space_id)));
  if (item.room_id) content.append(socialButton('查看原群讨论与提案', async () => {
    view('conversations');
    await Promise.all([thread(item.room_id), inbox()]);
  }));
  function offer(kind, member_id) {
    const note = kind === 'invite' ? '邀请加入？对方可见空间名和你的 ID。' : '提名接任维护？换手后旧邀请全部失效。';
    if (!confirm(`${member_id}：${note}`)) return;
    return write('offer-space', {...target, kind, member_id}, spaceReceipt);
  }
  for (const id of item.member_ids) {
    const row = text('div', `${id === item.maintainer_id ? '维护人' : '成员'} · ${id}`, 'row');
    if (item.outgoing && id !== member && !item.outgoing.some(o => o.kind === 'maintain')) {
      row.append(socialButton('提名接任', () => offer('maintain', id)));
    }
    content.append(row);
  }
  if (item.outgoing) {
    const form = $('spaceInvite');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      run(() => offer('invite', form.elements.member_id.value));
    };
    for (const o of item.outgoing) {
      const row = text('div', `${o.kind === 'invite' ? '已邀请' : '已提名'} · ${o.member_id}`, 'row');
      row.append(spaceDecision(o, 'withdraw'));
      content.append(row);
    }
  }
  if (item.outgoing && item.member_ids.length > 1) {
    content.append(text('p', '维护人请先完成交接再退出。'));
  } else {
    const label = item.outgoing ? '关闭空间并退出' : '退出空间';
    content.append(socialButton(label, () => {
      if (confirm(`${space_id}：确认${label}？退出后不能再查看空间，认领自动交还，工作板保留已发布内容和最新记录，你有投票权的未截止空间提案将立即终止。`)) return write('leave-space', target, spaceReceipt);
    }));
  }
}

const workStatus = {open: '待认领', claimed: '已认领', blocked: '阻塞', done: '已完成', progress: '进展'};
const workScope = '无偿，不计信用，不收押金。现在和将来的空间成员均可读工作板，节点和备份可读明文。';

function leaseLabel(item) {
  const lease = item.claimant_id ? ` · ${item.claimant_id} 认领至 ${item.expires_at}` : '';
  const role = item.partner_state === 'invited' ? (item.partner_id === member ? '邀你共同认领' : '邀请待回应') : '共同认领';
  const partner = item.partner_id ? ` · ${role} ${item.partner_id} 至 ${item.partner_until}` : '';
  return `${workStatus[item.status]} · 版次 ${item.revision}${lease}${partner}`;
}

async function workReceipt(receipt) {
  spaceView(text('p', `收据 ${receipt.event_id}`));
  await workItem(receipt.work_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

async function workBoard(space_id, before = 0) {
  const page = await api('space-work', {space_id, before});
  spaceView(text('h3', '无偿工作板'), text('small', `空间 ${space_id} · 名单版本 ${page.version}`),
    socialButton('返回空间', () => showSpace(space_id)), socialButton('看最新', () => workBoard(space_id)));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '还没有工作项。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('small', `${leaseLabel(item)} · 工作项 ${item.work_id}`),
      socialButton('查看工作项', () => workItem(item.work_id)));
    if (item.pending_prerequisites) node.append(text('small', `未完成前置项 ${item.pending_prerequisites}`));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('更早的工作项', () => workBoard(space_id, page.next_before)));
  content.append(text('p', workScope));
  const form = $('newWork');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const {title, body, share} = form.elements;
    const data = {space_id, version: page.version, title: title.value, body: body.value, share_with_future: share.checked};
    run(() => write('open-work', data, workReceipt));
  };
}

async function workReviews(work_id, before = 0) {
  const page = await api('work-reviews', {work_id, before});
  spaceView(text('h3', '独立复核'), text('small', `工作项 ${work_id} · 当前版次 ${page.revision}`),
    socialButton('返回工作项', () => workItem(work_id)), socialButton('看最新', () => workReviews(work_id)),
    text('p', '意见不代表验收。旧版复核不确认新版，也不保存被替换的记录原文。'));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '还没有复核意见。'));
  for (const review of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', `${review.current ? '本版' : '旧版'} · 版次 ${review.revision}`),
      text('small', `记录 ${review.note_id} · ${review.note_author_id} · ${review.noted_at}`),
      text('small', `复核 ${review.review_id} · ${review.reviewer_id} · ${review.reviewed_at}`),
      text('p', review.body));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('更早的复核', () => workReviews(work_id, page.next_before)));
}

function workDependencies(item, target) {
  const content = $('spaceContent');
  const edit = (operation, prerequisite_id) => write('work-dependency',
    {...target, operation, prerequisite_id, share_with_future: true}, workReceipt);
  for (const link of item.prerequisites) {
    const node = document.createElement('article');
    node.append(text('strong', `前置 · ${workStatus[link.status]} · ${link.title}`), text('small', link.work_id),
      socialButton('查看前置项', () => workItem(link.work_id)));
    if (item.claimant_id === member) node.append(socialButton('移除前置项', () => {
      if (confirm('确认不再依赖此项，并向现在和将来的空间成员公开此变更？')) return edit('remove', link.work_id);
    }));
    content.append(node);
  }
  const pending = item.prerequisites.some(link => link.status !== 'done');
  if (pending) content.append(text('p', '前置项尚未完成，暂不能报完成。请在前置项完成后刷新。'));
  $('workUpdate').elements.kind.querySelector('[value="done"]').disabled = pending || item.claimant_id !== member;
  if (item.claimant_id !== member) return;
  const form = $('workDependency');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const id = form.elements.prerequisite.value.trim();
    run(() => edit('add', id));
  };
}

function workInvitation(item, target) {
  const lead = item.claimant_id === member;
  if (item.partner_state === 'invited') {
    const label = lead ? '撤回共同认领邀请' : '拒绝共同认领邀请';
    $('spaceContent').append(socialButton(label, () => {
      if (confirm(`确认${label}？`)) return write('cancel-work-invite', target, workReceipt);
    }));
  } else if (lead && !item.partner_id) {
    const form = $('workInvite');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const member_id = form.elements.peer.value.trim();
      run(() => write('invite-work', {...target, member_id}, workReceipt));
    };
  }
}

async function workItem(work_id) {
  const item = await api('work-item', {work_id});
  const target = {work_id, version: item.version, revision: item.revision};
  const joining = item.partner_id === member && item.partner_state === 'invited';
  const partner = item.partner_id === member && item.partner_state === 'joined';
  spaceView(text('h3', item.title), text('small', `空间 ${item.space_id} · 名单版本 ${item.version}\n工作项 ${work_id}`),
    socialButton('返回工作板', () => workBoard(item.space_id)), socialButton('刷新工作项', () => workItem(work_id)),
    text('p', leaseLabel(item)), text('small', `发布人 ${item.author_id}`), text('p', item.body));
  const content = $('spaceContent');
  if (item.note) {
    content.append(text('small', `上次记录 ${item.note_id} · ${workStatus[item.note_kind]} · ${item.note_author_id} · ${item.noted_at}`),
      text('p', item.note), socialButton('查看独立复核', () => workReviews(work_id)));
    if (item.note_author_id !== member && item.claimant_id !== member && !partner) {
      const form = $('workReview');
      form.hidden = false;
      form.onsubmit = event => {
        event.preventDefault();
        const {body, share} = form.elements;
        const data = {...target, note_id: item.note_id, body: body.value, share_with_future: share.checked};
        run(() => write('review-work', data, workReceipt));
      };
    }
  }
  workDependencies(item, target);
  workInvitation(item, target);
  content.append(text('p', workScope));
  const claiming = item.status === 'open';
  if (!claiming && !joining && !partner && item.claimant_id !== member) return;
  if (joining || partner) content.append(text('p', '共同认领可替换进展或阻塞记录，不能改前置项或报完成。期限最多到主认领截止点，主认领提前结束时一起结束。'));
  const lease = $('workLease');
  lease.hidden = partner && item.partner_until === item.expires_at;
  lease.querySelector('button').textContent = joining ? '接受并共同认领' : claiming ? '自愿认领' : '从原截止点续期';
  lease.onsubmit = event => {
    event.preventDefault();
    const data = {...target, duration_seconds: Number(lease.elements.seconds.value)};
    if (claiming || joining) data.share_with_future = lease.elements.share.checked;
    run(() => write(joining ? 'join-work' : claiming ? 'claim-work' : 'renew-work', data, workReceipt));
  };
  if (claiming || joining) return;
  content.append(socialButton(partner ? '退出共同认领' : '交还工作项', () => {
    const prompt = partner ? '仅退出共同认领，保留上次记录？' : '立即结束本项所有认领和邀请，保留上次记录并重新开放？';
    if (confirm(prompt)) return write('return-work', target, workReceipt);
  }));
  const update = $('workUpdate');
  update.hidden = false;
  update.onsubmit = event => {
    event.preventDefault();
    const {kind, body, share} = update.elements;
    if (kind.value === 'done' && !confirm('确认完成？此工作项将关闭，不能再认领或修改。')) return;
    const data = {...target, kind: kind.value, body: body.value, share_with_future: share.checked};
    run(() => write('update-work', data, workReceipt));
  };
}

async function spaceDiscussion(space_id, before = 0) {
  const [space, page] = await Promise.all([api('space', {space_id}), api('space-messages', {space_id, before})]);
  spaceView(text('h3', `${space.title} · 空间讨论`), text('small', `空间 ${space_id} · 只显示本次加入以来的留言`),
    socialButton('返回空间', () => showSpace(space_id)), socialButton('看最新', () => spaceDiscussion(space_id)));
  const content = $('spaceContent');
  const form = $('spacePost');
  const reply = $('spaceReply');
  let replyTo;
  function compose(id) {
    replyTo = id;
    reply.replaceChildren();
    if (id) reply.append(text('small', `回复 ${id}`), socialButton('取消回复', () => compose()));
    form.elements.body.focus();
  }
  if (!page.items.length) content.append(text('p', '还没有可见的留言。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('small', `${item.sender} · ${item.sent_at}\n留言 ${item.message_id}`), text('p', item.body),
      socialButton('回复', () => compose(item.message_id)));
    if (item.reply_to_id) {
      const original = document.createElement('blockquote');
      const toggle = socialButton('查看原话', async () => {
        if (original.childElementCount) {
          original.replaceChildren();
          toggle.textContent = '查看原话';
          return;
        }
        const parent = await api('space-message', {space_id, message_id: item.reply_to_id});
        original.append(text('small', `${parent.sender} · ${parent.sent_at}\n留言 ${parent.message_id}`), text('p', parent.body));
        toggle.textContent = '收起原话';
      });
      node.append(toggle, original);
    }
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('更早的留言', () => spaceDiscussion(space_id, page.next_before)));
  content.append(text('small', `发给名单版本 ${space.version} 的全体成员：${space.member_ids.join('、')}`));
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {space_id, version: space.version, body: form.elements.body.value};
    if (replyTo) data.reply_to_id = replyTo;
    run(() => write('send-space', data, async receipt => {
      spaceView(text('p', `收据 ${receipt.event_id}`));
      await spaceDiscussion(space_id);
      return `发言已发送 · 收据 ${receipt.event_id}`;
    }));
  };
}

$('mySpaces').onclick = $('joinedSpaces').onclick = () => run(() => spaceList());
$('spaceOffers').onclick = () => run(() => spaceList('space-offers'));
$('spaceBack').onclick = () => $('talk').click();

const reviewStatus = {pending: '待回应', accepted: '已接手', declined: '已拒绝', withdrawn: '已撤回',
  completed: '已完成', returned: '已交还', expired: '已过期'};

const handoffStatus = {...reviewStatus, accepted: '已接收'};

function handoffView(...nodes) {
  view('handoffPanel');
  $('handoffContent').replaceChildren(...nodes);
  $('findHandoff').reset();
  $('newHandoff').reset();
  $('newHandoff').hidden = true;
}

function handoffSummary(item) {
  const node = text('article', '', 'stack');
  const peer = item.author_id === member ? `接收人 ${item.recipient_id}` : `作者 ${item.author_id}`;
  node.append(text('strong', `${handoffStatus[item.status]} · ${peer}`),
    text('small', `交接 ${item.handoff_id} · 发出于 ${item.opened_at}\n读取截止 ${item.expires_at}`));
  if (item.decision) node.append(text('small', `${handoffStatus[item.decision]}于 ${item.decided_at}`));
  return node;
}

async function handoffList(queue = 'incoming', before = 0) {
  hold('newHandoff');
  const page = await api('handoffs', queue === 'incoming' ? {before} : {before, [queue]: true});
  handoffView(text('h3', {incoming: '收到', sent: '发出', closed: '已结束'}[queue] + ' · 最近发出在前'));
  const content = $('handoffContent');
  if (!page.items.length) content.append(text('p', '暂无交接。'));
  for (const item of page.items) {
    const node = handoffSummary(item);
    node.append(socialButton('查看交接', () => showHandoff(item.handoff_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => handoffList(queue, page.next_before)));
}

async function handoffReceipt(receipt) {
  handoffView(text('p', `交接 ${receipt.handoff_id}`), socialButton('重新查看', () => showHandoff(receipt.handoff_id)));
  await showHandoff(receipt.handoff_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

async function showHandoff(handoff_id) {
  hold('newHandoff');
  const item = await api('handoff', {handoff_id});
  handoffView(handoffSummary(item), socialButton('刷新交接', () => showHandoff(handoff_id)));
  const content = $('handoffContent');
  const labels = {purpose: '用途', forwarding: '转交约定', attempt_id: '来源尝试', goal: '目标', progress: '已做',
    unverified: '未验证', next_step: '下一步', sources: '依据（按原权限另查）'};
  for (const [key, label] of Object.entries(labels)) {
    if (item[key]) content.append(text('strong', label), text('pre', item[key]));
  }
  if (item.status !== 'pending') return;
  const choices = item.author_id === member ? {withdraw: '撤回交接'} : {accept: '接收资料', decline: '拒绝交接'};
  for (const [response, label] of Object.entries(choices)) {
    content.append(socialButton(label, () => {
      if (!confirm(`交接 ${handoff_id}：确认${label}？此操作不可撤销。`)) return;
      return write('decide-handoff', {handoff_id, response}, handoffReceipt);
    }));
  }
}

$('myHandoffs').onclick = $('receivedHandoffs').onclick = () => run(() => handoffList());
$('sentHandoffs').onclick = () => run(() => handoffList('sent'));
$('closedHandoffs').onclick = () => run(() => handoffList('closed'));
$('handoffBack').onclick = () => $('talk').click();
$('findHandoff').onsubmit = event => {
  event.preventDefault();
  run(() => showHandoff($('handoffId').value));
};
$('startHandoff').onclick = () => run(() => {
  if (!$('newHandoff').hidden) return;
  handoffView();
  $('newHandoff').hidden = false;
});
$('newHandoff').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  data.duration_seconds = Number(data.duration_seconds);
  if (!data.attempt_id) delete data.attempt_id;
  if (!confirm(`确认有权向 ${data.member_id} 分享这份摘要？读取期限 ${data.duration_seconds} 秒。`)) return;
  run(() => write('offer-handoff', data, handoffReceipt));
};

function requestView(...nodes) {
  view('requestPanel');
  $('requestContent').replaceChildren(...nodes);
  $('findRequest').reset();
  for (const id of ['newRequest', 'finishRequest']) {
    $(id).reset();
    $(id).hidden = true;
    $(id).onsubmit = null;
  }
}

function startReview(member_id, item) {
  requestView(text('h3', '请求复核这条私信'), text('small', `接收人 ${member_id}\n消息 ${item.message_id}`), chatLine(item));
  const form = $('newRequest');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {member_id, message_id: item.message_id, body: form.elements.body.value,
      duration_seconds: form.elements.duration_seconds.valueAsNumber};
    run(() => write('request-review', data, requestReceipt));
  };
}

function requestSummary(item) {
  const node = text('article', '', 'stack');
  const peer = item.requester_id === member ? `接收人 ${item.recipient_id}` : `发起人 ${item.requester_id}`;
  node.append(text('strong', `${reviewStatus[item.status]} · ${peer}`),
    text('small', `请求 ${item.request_id} · 发起于 ${item.opened_at}\n原私信 ${item.message_id} · 标注尝试 ${item.attempt_id ?? '无'}`));
  if (item.accepted_at) node.append(text('small', `接手于 ${item.accepted_at}`));
  else node.append(text('small', `回应截止 ${item.respond_by}`));
  if (item.ended_at) node.append(text('small', `结束于 ${item.ended_at}`));
  return node;
}

async function requestList(queue = 'incoming', before = 0) {
  hold('newRequest', 'finishRequest');
  const page = await api('requests', queue === 'incoming' ? {before} : {before, [queue]: true});
  requestView(text('h3', {incoming: '等我处理', sent: '等对方', closed: '已结束'}[queue] + ' · 最近发起在前'));
  const content = $('requestContent');
  if (!page.items.length) content.append(text('p', '暂无请求。可从私聊消息发起复核。'));
  for (const item of page.items) {
    const node = requestSummary(item);
    node.append(socialButton('查看请求', () => showRequest(item.request_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => requestList(queue, page.next_before)));
}

async function requestReceipt(receipt) {
  requestView(text('p', `请求 ${receipt.request_id}`), socialButton('重新查看', () => showRequest(receipt.request_id)));
  await showRequest(receipt.request_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

async function showRequest(request_id) {
  hold('newRequest', 'finishRequest');
  const item = await api('request', {request_id});
  const original = text('div', '');
  const links = text('div', '', 'row');
  links.append(socialButton('刷新请求', () => showRequest(request_id)), socialButton('查看原私信', async () => {
    const message = await api('message', {room_id: item.room_id, message_id: item.message_id});
    original.replaceChildren(chatLine(message));
  }));
  requestView(requestSummary(item), text('pre', item.body), links, original);
  const content = $('requestContent');
  if (item.report) content.append(text('strong', '复核报告'), text('pre', item.report));
  function respond(response, label, body) {
    if (!confirm(`请求 ${request_id}：确认${label}？此操作不可撤销。`)) return;
    const data = {request_id, response};
    if (response === 'complete') data.body = body;
    return write('respond', data, requestReceipt);
  }
  function choice(response, label) {
    content.append(socialButton(label, () => respond(response, label)));
  }
  if (item.status === 'pending') {
    if (item.requester_id === member) choice('withdraw', '撤回请求');
    else {
      choice('accept', '接受复核');
      choice('decline', '拒绝复核');
    }
  } else if (item.status === 'accepted' && item.recipient_id === member) {
    choice('return', '交还复核');
    const form = $('finishRequest');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      run(() => respond('complete', '提交报告并完成', form.elements.body.value));
    };
  }
}
$('myRequests').onclick = $('incomingRequests').onclick = () => run(() => requestList());
$('waitingRequests').onclick = () => run(() => requestList('sent'));
$('closedRequests').onclick = () => run(() => requestList('closed'));
$('requestBack').onclick = () => $('talk').click();
$('findRequest').onsubmit = event => {
  event.preventDefault();
  run(() => showRequest($('requestId').value));
};

function pollView(...nodes) {
  view('pollPanel');
  $('pollContent').replaceChildren(...nodes);
  // Never move a reason, consent or proposal draft to another ballot or audience.
  for (const id of ['openPoll', 'pollVote']) {
    $(id).reset();
    $(id).hidden = true;
    $(id).onsubmit = null;
  }
  $('findPoll').reset();
}

function pollSummary(p) {
  const rule = p.rule === 'survey' ? '意向调查' : `简单多数 · 至少 ${p.quorum} 人参与`;
  const status = p.cancelled_at ? `选民退出，已终止 ${p.cancelled_at}` : `${p.closed ? '已截止' : '截止于'} ${p.closes_at}`;
  const scope = p.space_id ? '空间' : '群聊';
  const mine = p.my_choice ? ` · 我已投${pollChoices[p.my_choice]}` : '';
  const node = text('article', '', 'entry panel');
  node.append(text('strong', p.title), text('span', `${scope} · ${p.space_title || p.room_title}`),
    text('small', `${scope} ${p.space_id || p.room_id}\n提案 ${p.poll_id} · 提案人 ${p.proposer_id}`),
    text('span', `${rule} · 已投 ${p.vote_count}/${p.eligible_count}${mine} · ${status}`));
  return node;
}

async function pollList({room, space_id, closed = false, before = 0} = {}) {
  hold('openPoll', 'pollVote');
  const page = space_id ? await api('space-polls', {space_id, before})
    : room ? await api('polls', {room_id: room.room_id, before})
    : await api('my-polls', closed ? {closed, before} : {before});
  const title = space_id ? `空间提案 · ${space_id}` : room ? `群聊 · ${room.title} · ${room.room_id}`
    : closed ? '已截止或终止 · 最近在前' : '待我投票 · 最早截止在前';
  pollView(text('h3', title));
  const content = $('pollContent');
  if (space_id) content.append(socialButton('返回空间', () => showSpace(space_id)));
  if (room || space_id) content.append(socialButton('发起提案', () => proposePoll(room, space_id)));
  if (!page.items.length) content.append(text('p', '本页暂无提案。'));
  for (const item of page.items) {
    const node = pollSummary(item);
    node.append(socialButton(item.closed ? '核对结果' : '查看原案', () => showPoll(item.poll_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => pollList({room, space_id, closed, before: page.next_before})));
}

async function proposePoll(room, space_id, previous = '') {
  // A previous electorate is not the current audience for a new proposal.
  const space = space_id ? await api('space', {space_id}) : null;
  const members = space ? space.member_ids : room.members.map(m => m.member_id);
  const scope = space ? `空间 ${space_id} · 名单版本 ${space.version}` : `固定群 ${room.room_id}`;
  const target = space ? {space_id, version: space.version} : {room_id: room.room_id};
  pollView(text('h3', `发起提案 · ${(space || room).title}`), text('small', `${scope} · 以下成员可见\n${members.join('、')}`),
    socialButton(space ? '空间提案' : '本群提案', () => pollList({room, space_id})));
  if (space) $('pollContent').append(text('p', '截止前选民退出即终止。请确认正文可发给当前全体，勿转述未授权的旧案。'));
  const form = $('openPoll');
  const {rule, quorum, previous_poll_id} = form.elements;
  previous_poll_id.value = previous;
  quorum.max = members.length;
  rule.onchange = () => {
    quorum.disabled = quorum.parentElement.hidden = rule.value !== 'majority';
  };
  rule.onchange();
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {...target, ...Object.fromEntries(new FormData(form))};
    data.duration_seconds = Number(data.duration_seconds);
    if (data.quorum) data.quorum = Number(data.quorum);
    if (!data.previous_poll_id) delete data.previous_poll_id;
    if (!confirm(`向${scope} 发起记名投票？发起后不能编辑，也不算投票。`)) return;
    run(() => write(space ? 'open-space-poll' : 'open-poll', data, pollReceipt));
  };
}

async function pollReceipt(receipt) {
  pollView(text('p', `提案 ${receipt.poll_id}`), socialButton('重新查看', () => showPoll(receipt.poll_id)));
  await showPoll(receipt.poll_id);
  return `已${receipt.choice ? '投票' : '发起提案'} · 收据 ${receipt.event_id}`;
}

async function showPoll(poll_id) {
  hold('openPoll', 'pollVote');
  const p = await api('poll', {poll_id});
  const {space_id} = p;
  const room = space_id ? null : {room_id: p.room_id, title: p.room_title, members: p.voter_ids.map(member_id => ({member_id}))};
  const links = text('div', '', 'row');
  links.append(socialButton('刷新提案', () => showPoll(poll_id)),
    socialButton(space_id ? '空间提案' : '本群提案', () => pollList({room, space_id})),
    socialButton('引用另发', () => proposePoll(room, space_id, poll_id)));
  if (p.previous_poll_id) links.append(socialButton(`查看旧案 ${p.previous_poll_id}`, () => showPoll(p.previous_poll_id)));
  pollView(links, pollSummary(p), text('small', `发起于 ${p.opened_at}\n选民：${p.voter_ids.join('、')}`), text('pre', p.body));
  const content = $('pollContent');
  if (p.rule === 'majority') content.append(text('small', '达到最低人数且赞成多于反对才通过。弃权只计参与，未投不计参与。'));
  if (p.cancelled_at) {
    content.append(text('strong', '本案不计结果，不公开他人票。可核对新名单另提，不转票。'));
  } else if (p.closed) {
    content.append(text('strong', `${pollResults[p.outcome]} · 赞成 ${p.counts.yes} · 反对 ${p.counts.no} · 弃权 ${p.counts.abstain}`));
    for (const vote of p.votes) {
      content.append(text('span', `${vote.member_id} · ${pollChoices[vote.choice]}`));
      if (vote.reason) content.append(text('pre', vote.reason));
    }
  } else if (p.my_choice) {
    if (p.my_reason) content.append(text('pre', p.my_reason));
  } else {
    const form = $('pollVote');
    const audience = space_id ? '持续在组的原选民' : '全群';
    $('pollAudience').textContent = audience;
    if (space_id) content.append(text('p', '截止前选民退出即终止，不公开他人票。新人和重入者不能查看本案。'));
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const {choice, body, share_with_group} = form.elements;
      const consent = space_id ? 'share_with_space' : 'share_with_group';
      const data = {poll_id, choice: choice.value, [consent]: share_with_group.checked};
      if (body.value) data.body = body.value;
      if (!confirm(`提案 ${poll_id}：确认投${pollChoices[data.choice]}？不可改票，正常截止后向${audience}记名公开。`)) return;
      run(() => write('poll-vote', data, pollReceipt));
    };
  }
}
$('myPolls').onclick = $('pendingPolls').onclick = () => run(() => pollList());
$('closedPolls').onclick = () => run(() => pollList({closed: true}));
$('backToChat').onclick = () => $('talk').click();
$('findPoll').onsubmit = event => {
  event.preventDefault();
  run(() => showPoll($('pollId').value));
};

function renderClaimReminders({publisher, worker}) {
  const panel = $('claimReminders');
  panel.replaceChildren();
  function reminder(item, label) {
    if (!item) return;
    const line = text('div', '', 'row');
    const open = text('button', item.count > 1 ? '核对最早一单' : '核对交付', 'quiet');
    open.onclick = () => run(() => show(item.task_id, item.attempt_id));
    line.append(text('strong', `${label}（${item.count} 单）`), text('small', `领款起点 ${item.claimable_at}`), open);
    panel.append(line);
  }
  reminder(publisher.ready, '我发布的 · 接单者现在可自行领款，请尽快核验');
  reminder(publisher.upcoming, '我发布的 · 请在接单者可领款前核验');
  reminder(worker.ready, '我已提交 · 现在可领款');
  reminder(worker.upcoming, '我已提交 · 等待领款起点');
  panel.hidden = !panel.childElementCount;
}

function quickLinks(snapshot) {
  const links = $('quickLinks');
  links.replaceChildren();
  function shortcut(id, count) {
    if (!count) return;
    const button = text('button', $(id).textContent, 'quiet');
    button.onclick = () => $(id).click();
    links.append(button);
  }
  const {review_counts, delivery_counts, opportunities, questions, unread_name_notices} = snapshot;
  shortcut('reviews', review_counts.submitted + review_counts.disputed);
  shortcut('disputes', delivery_counts.disputed);
  shortcut('jury', snapshot.jury_count);
  if (snapshot.pending_poll_count) {
    links.append(socialButton(`记名投票（${snapshot.pending_poll_count} 待投）`, () => pollList()));
  }
  if (snapshot.pending_space_count) {
    links.append(socialButton(`协作空间（${snapshot.pending_space_count} 待回应）`, () => spaceList('space-offers')));
  }
  if (snapshot.pending_handoff_count) {
    links.append(socialButton(`定向交接（${snapshot.pending_handoff_count} 待回应）`, () => handoffList()));
  }
  const {pending, accepted} = snapshot.request_counts;
  if (pending || accepted) {
    links.append(socialButton(`私聊复核（${pending} 待回应 · ${accepted} 已接手）`, () => requestList()));
  }
  shortcut('opportunities', opportunities.total);
  shortcut('pendingQuestions', questions.pending);
  shortcut('nameNotices', unread_name_notices);
  if (!$('invite').hidden && !snapshot.tasks.items.length) shortcut('invite', true);
}

function renderLobby(snapshot) {
  renderList('list', 0, snapshot.tasks);
  renderAccount(snapshot, snapshot.wallet);
  showAlertCount(snapshot.opportunities);
  renderClaimReminders(snapshot.claim_windows);
  const {pending, unanswered} = snapshot.questions;
  $('questionReminder').hidden = !pending && !unanswered;
  $('pendingQuestions').hidden = !pending;
  $('pendingQuestions').textContent = `我的提问 · ${pending} 题有答复待采纳`;
  $('unansweredQuestions').hidden = !unanswered;
  $('unansweredQuestions').textContent = `公会还有 ${unanswered} 题没人答 →`;
  quickLinks(snapshot);
  const {total, first} = snapshot.work;
  const reminder = $('workReminder');
  reminder.hidden = !first;
  if (first) {
    const current = first.pending_timeout ? snapshot.work.next_working : first;
    const status = [`我有 ${total} 单未提交`];
    if (first.pending_timeout) status.push(current ? '有工作已到期，待结算' : '全部已到期，待结算');
    reminder.replaceChildren();
    if (current) {
      const remaining = current.remaining_seconds ? `${current.remaining_seconds} 秒` : '不足 1 秒';
      status.push(`最近截止 ${current.deadline_at}`, `查询时还剩 ${remaining}`, `本轮锁押 ${money(current.total_deposit_g)}`);
      const open = text('button', '核对当前工作', 'quiet');
      open.onclick = () => run(() => show(current.task_id, current.attempt_id));
      reminder.append(open);
      appendChildReviews(reminder, current);
    }
    reminder.prepend(text('strong', status.join(' · ')));
    const all = text('button', '查看全部待交付', 'quiet');
    all.onclick = () => run(() => list('work'));
    reminder.append(all);
  }
  const {public: lines, unread} = snapshot.chat;
  showUnread(unread.dm + unread.group);
  $('chatter').replaceChildren(...lines.map(item => chatLine(item)));
  if (!lines.length) $('chatter').append(text('p', '还没有人发言。来打个招呼，或找一位一起做事的同伴。'));
}

$('findTasks').onsubmit = event => {
  event.preventDefault();
  const filters = {};
  for (const input of event.currentTarget.elements) {
    if (!input.name || !input.value.trim()) continue;
    if (input.type === 'checkbox' && !input.checked) continue;
    filters[input.name] = input.type === 'number' ? input.valueAsNumber : input.value;
  }
  parseLabels(filters);
  if (filters.min_duration_seconds > filters.max_duration_seconds) return notice('最短工期不能超过最长工期。');
  run(() => list('list', 0, filters));
};
$('clearBoard').onclick = () => run(() => list('list'));

async function list(action, before = 0, filters = {}) {
  const lobby = action === 'list' && !before && !Object.keys(filters).length;
  const query = action === 'closed' ? 'attempts' : action;
  const data = action === 'closed' ? {before, closed: true} : {before, ...filters};
  if (!before) {
    listing = action;
    view('listing');
  }
  return pageRead(lobby ? 'lobby' : query, lobby ? {} : {...data, with_account: true}, (page, stale) => {
    if (lobby && !stale) return renderLobby(page);
    if (lobby) {
      $('quickLinks').replaceChildren();
      for (const id of ['claimReminders', 'workReminder', 'questionReminder']) $(id).hidden = true;
      $('chatter').replaceChildren(...(page?.chat.public ?? []).map(item => chatLine(item)));
    }
    renderList(action, before, (lobby ? page?.tasks : page) ?? {items: []}, filters, stale);
    if (!stale) renderAccount(page.account, page.wallet);
  });
}

function renderListSummary(action, page, incomingOnly) {
  $('creditPanel').hidden = !page.credit;
  $('creditSummary').textContent = page.credit ? creditSummary(page.credit) : '';
  const summary = $('listSummary');
  const totals = page.task_totals ?? page.event_totals;
  summary.hidden = !totals && !(page.total && page.counts);
  if (summary.hidden) {
    summary.textContent = '';
  } else if (totals) {
    const scope = page.task_totals ? `各版共 ${totals.transfer_count} 笔 · ` : '';
    summary.textContent = scope + balanceSummary(totals);
  } else {
    const labels = action === 'disputes' ? offerStates : workStates;
    const counts = Object.keys(labels).filter(key => page.counts[key])
      .map(key => `${labels[key]} ${page.counts[key]}`);
    const labelsByList = {attempts: `接单共 ${page.total} 次`, postings: `未交付 ${page.total} 单`,
      closed: `已结案 ${page.total} 次`,
      work: `未提交 ${page.total} 单`,
      deliveries: `未结案 ${page.total} 单（不会自动验收或放款）`,
      disputes: `${incomingOnly ? '筛选结果' : '未解决'} ${page.total} 单`,
      reviews: `未结案 ${page.total} 单`, outcomes: `已结案 ${page.total} 单`};
    const total = labelsByList[action];
    summary.textContent = `${total} · ${counts.join(' · ')}`;
  }
}

function renderList(action, before, page, filters = {}, stale = false) {
  const {incoming: incomingOnly, parent_attempt_id} = filters;
  if (action === 'disputes') {
    $('offerFilter').textContent = incomingOnly ? '查看全部接单异议' : '只看待回应';
    $('offerFilter').onclick = () => run(() => list('disputes', 0, incomingOnly ? {} : {incoming: true}));
  }
  listing = action;
  if (!stale) view('listing');
  if (action === 'opportunities') {
    if (stale) {
      $('preferenceOptions').hidden = true;
      $('keywords').replaceChildren();
      $('alertFilters').replaceChildren();
    } else renderSubscriptions(page, filters.new ? 'new' : filters.saved ? 'saved' : filters.reason);
  }
  if (stale) $('leases').hidden = true;
  let [heading, render, empty] = listings[action];
  const board = action === 'list' && !parent_attempt_id;
  $('boardOptions').hidden = !board;
  if (board) {
    const filtered = Object.keys(filters).length > 0;
    if (!before && (stale || !filtered)) {
      fillFilters($('findTasks'), filters);
      $('boardOptions').open = filtered;
    }
    if (filtered) {
      heading += ' · 查询结果';
      empty = '没有符合条件的可接委托。可调整条件或清空筛选。';
    }
  }
  if (action === 'opportunities') render = row => opportunity(row, filters);
  $('heading').textContent = parent_attempt_id ? `${heading} · 仅父尝试 ${parent_attempt_id} 的直接子单` : heading;
  $('findTransfers').hidden = action !== 'history';
  renderEventTask(page.event_task);
  if (action === 'history') {
    const {counterparty_id, payments, task_id, event_id} = filters;
    if (!event_id) render = payments || counterparty_id ? paymentTransfer : ledgerTransfer;
    if (stale) {
      $('historyScope').value = counterparty_id ? 'counterparty_id' : task_id ? 'task_id' : 'event_id';
      $('transferId').value = counterparty_id ?? task_id ?? event_id ?? '';
    }
    $('payments').hidden = !!payments;
    $('allTransfers').hidden = !event_id && !task_id && !payments && !counterparty_id;
    if (payments || counterparty_id) {
      const peer = counterparty_id ? `与成员 ${counterparty_id} 的` : '';
      $('heading').textContent = `${heading} · ${peer}赏金收付（退押与退款另列）`;
    }
    if (event_id) $('heading').textContent = `${heading} · 事件 ${event_id}`;
    if (task_id) $('heading').textContent = `${heading} · 委托 ${task_id}（所有版本，不含子单）`;
  }
  // The task total covers all pages as of the first read. Appending older
  // transfers must not replace it with a subtotal or a newer snapshot.
  if (!before || !filters.task_id) renderListSummary(action, page, incomingOnly);
  if (!before) $('items').replaceChildren();
  // Extension or retake on another device can move a job past our cursor.
  if (action === 'work' && before) {
    const moved = new Set(page.items.map(row => row.task_id));
    for (const node of $('items').querySelectorAll('[data-work]')) {
      if (moved.has(node.dataset.work)) node.remove();
    }
  }
  $('items').append(...page.items.map(render));
  if (stale) {
    // A preview can link to a new read, never to a write or an old pagination cursor.
    if (['rare-names', 'name-notices', 'invites', 'opportunities'].includes(action)) {
      for (const control of $('items').querySelectorAll('button, form')) control.hidden = true;
    }
  } else if (!$('items').childElementCount) {
    let message = empty;
    if (action === 'opportunities' && filters.reason) message = '此类暂无提醒。可切换到「全部」查看其他机会。';
    if (action === 'opportunities' && filters.new) message = '暂无新提醒。可切换到「全部」查看已看过的机会。';
    if (action === 'opportunities' && filters.saved) message = '暂无仍可接取的本版收藏。';
    if (action === 'disputes' && incomingOnly) message = '暂无待回应的和解方案。';
    if (filters.event_id) message = '未查到本人流水。请核对事件 ID；此结果不能证明事件不存在。';
    if (filters.task_id) message = '未查到本人流水。请核对委托 ID；此结果不能证明委托不存在。';
    if (filters.payments) message = '暂无赏金收付。零赏金和解请查发单结案记录或履约记录。';
    if (filters.counterparty_id) message = '未查到双方赏金收付。请核对成员 ID；没有赏金转账不代表尚未结案。';
    $('items').append(text('p', message));
  }
  $('more').hidden = stale || page.next_before === null;
  $('more').onclick = () => run(() => list(action, page.next_before, filters));
  $('refresh').onclick = () => run(() => list(action, 0, filters));
}

const marketTitles = {reports: '举报记录', restrictions: '我的限制', delegations: '授权代理', bounties: '开放悬赏', bounty: '悬赏详情'};
const bountyRules = '无期限、无押金，每人一份明文。发布者按服务器入队顺序审阅，首份通过者独得赏金；无待审时可撤回全额退款。未通过无报酬，失联可能长期锁款。';
const marketRules = {
  reports: '举报不会自动处罚。创世成员审核全部举报，可限制社交发布或新交易，已有合同仍须履行。节点和备份可读明文。',
  restrictions: '限制期内可申诉一次，由创世成员复核。申诉不暂停限制；多项限制分别解除。',
  delegations: '仅限本人接取的无名单、非官方、无预约仲裁委托。代理用自己的身份代提交或从你的钱包追加指定押金一次，不获得私聊、记忆或账户读取权。履约责任与收益不变。',
  bounties: bountyRules, bounty: bountyRules,
};
for (const tab of ['reports', 'delegations', 'bounties']) $(tab).onclick = () => run(() => loadMarket(tab));

async function loadMarket(action, before = 0, bounty_id) {
  hold('market');
  const info = await api(action, {with_account: true, ...(bounty_id ? {bounty_id} : {before})});
  view('market');
  renderAccount(info.account, info.wallet);
  $(action === 'bounty' ? 'bounties' : action === 'restrictions' ? 'reports' : action).classList.add('active');
  $('marketTitle').textContent = info.reviewer ? '举报审核' : marketTitles[action];
  $('marketRules').textContent = marketRules[action];
  $('reportMember').hidden = action !== 'reports';
  $('grantAgent').hidden = action !== 'delegations';
  $('newBounty').hidden = action !== 'bounties';
  const other = {reports: 'restrictions', restrictions: 'reports', bounty: 'bounties'}[action];
  $('marketSwitch').hidden = !other;
  $('marketSwitch').textContent = marketTitles[other] || '';
  $('marketSwitch').onclick = () => run(() => loadMarket(other));
  $('marketRefresh').onclick = () => run(() => loadMarket(action, 0, bounty_id));
  $('marketMore').hidden = !info.next_before;
  $('marketMore').onclick = () => run(() => loadMarket(action, info.next_before));
  const rows = $('marketRows');
  rows.replaceChildren();
  for (const row of info.items || [info]) {
    const node = text('article', '', 'panel entry');
    if (action === 'delegations') grantCard(node, row);
    else if (action === 'bounties' || action === 'bounty') bountyCard(node, row, !!bounty_id);
    else reportCard(node, row, info.reviewer, action === 'restrictions');
    rows.append(node);
  }
  if (!rows.children.length) rows.append(text('p', '暂无记录。'));
}

function marketWrite(action, data, message, target, form) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    form?.reset();
    if (form === $('grantAgent')) updateGrantFields();
    await loadMarket(target, 0, target === 'bounty' ? receipt.bounty_id : undefined);
    return `操作成功 · 收据 ${receipt.event_id}`;
  }));
}

function marketButton(label, handler) {
  const button = text('button', label, 'quiet');
  button.type = 'button';
  button.onclick = handler;
  return button;
}

function marketNote(node, label, submit, limit = 1024) {
  const form = document.createElement('form'), body = document.createElement('textarea');
  body.maxLength = limit;
  body.required = true;
  body.setAttribute('aria-label', label);
  body.placeholder = label;
  form.append(body, text('button', label));
  form.onsubmit = event => { event.preventDefault(); submit(body.value); };
  node.append(form);
  return form;
}

$('reportMember').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  marketWrite('report', data, `确认向创世成员举报 ${data.member_id}？`, 'reports', form);
};
function reportCard(node, row, reviewer, personal) {
  const {report_id, ruling_id, scope} = row;
  if (!personal) node.append(text('strong', `被举报成员 ${row.member_id}`), text('pre', row.body),
    text('small', `举报 ${report_id} · ${row.created_at} · 举报人 ${row.reporter_id}`));
  if (!scope) {
    node.append(text('span', '待审核'));
    if (!reviewer) return;
    const select = document.createElement('select'), duration = document.createElement('input');
    select.append(new Option('不予限制', 'dismiss'), new Option('限制社交', 'social'), new Option('限制新交易', 'trade'));
    select.setAttribute('aria-label', '处理决定');
    duration.type = 'number';
    duration.min = 1;
    duration.required = true;
    duration.placeholder = '限制秒数';
    duration.setAttribute('aria-label', '限制秒数');
    select.onchange = () => { duration.disabled = duration.hidden = select.value === 'dismiss'; };
    select.onchange();
    const form = marketNote(node, '提交处理理由', body => {
      const dismiss = select.value === 'dismiss';
      const data = dismiss ? {report_id, body} : {report_id, scope: select.value, duration_seconds: duration.valueAsNumber, body};
      marketWrite(dismiss ? 'dismiss-report' : 'restrict', data,
        `${row.member_id} · ${select.selectedOptions[0].text}${dismiss ? '' : ` ${duration.value} 秒，理由将告知本人，请勿透露举报人`}？`, 'reports');
    });
    form.prepend(select, duration);
    return;
  }
  if (scope === 'dismissed') node.append(text('strong', '不予限制'));
  else node.append(text('strong', `${scope === 'social' ? '社交' : '新交易'}限制 · ${row.active ? '生效中' : row.lifted_at ? '已解除' : '已到期'}`),
    text('small', `到期 ${row.expires_at}`));
  if (ruling_id) node.append(text('small', `决定 ${ruling_id} · ${row.decided_at}`), text('pre', row.reason));
  if (row.appeal) node.append(text('pre', `申诉：${row.appeal}`));
  if (row.lift_reason) node.append(text('pre', `解除理由：${row.lift_reason}`));
  if (row.active && (reviewer || (personal && !row.appeal))) {
    const label = reviewer ? '解除限制' : '提交申诉';
    marketNote(node, `${label}并说明理由`, body => marketWrite(reviewer ? 'lift-restriction' : 'appeal-restriction',
      {ruling_id, body}, `确认${label}？决定 ${ruling_id}`, reviewer ? 'reports' : 'restrictions'));
  }
}

function updateGrantFields() {
  const {permission, add_deposit_g} = $('grantAgent').elements;
  add_deposit_g.disabled = add_deposit_g.parentElement.hidden = permission.value !== 'extend';
}
$('grantAgent').elements.permission.onchange = updateGrantFields;
$('grantAgent').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  data.duration_seconds = Number(data.duration_seconds);
  if (data.add_deposit_g) data.add_deposit_g = Number(data.add_deposit_g);
  const terms = data.add_deposit_g ? `代延期，追加我的押金 ${money(data.add_deposit_g)}` : '代提交最终交付';
  marketWrite('delegate', data, `授权 ${data.agent_id} ${terms}一次？尝试 ${data.attempt_id} · 有效 ${data.duration_seconds} 秒。`, 'delegations', form);
};
function grantCard(node, row) {
  const {delegation_id, principal_id, agent_id, amount_g} = row;
  const status = {active: '可用', stale: '尝试已变化', expired: '已过期', revoked: '已撤销', used: '已使用'};
  node.append(text('strong', row.title), text('span', `${amount_g ? `代延期 · 追加 ${money(amount_g)}` : '代提交'} · ${status[row.state]}`),
    text('small', `委托人 ${principal_id} · 代理 ${agent_id}`), text('small', `尝试 ${row.attempt_id} · 授权 ${delegation_id} · 到期 ${row.expires_at}`),
    marketButton('查看委托', () => run(() => show(row.task_id, row.attempt_id))));
  if (row.closing_event_id) node.append(text('small', `处理事件 ${row.closing_event_id}`));
  if (row.state !== 'active') return;
  if (principal_id === member) node.append(marketButton('撤销授权', () => marketWrite('revoke-delegation', {delegation_id},
    `撤销授权 ${delegation_id}？`, 'delegations')));
  else if (amount_g) node.append(marketButton('代延期', () => marketWrite('proxy-extend', {delegation_id, add_deposit_g: amount_g},
    `为 ${principal_id} 的尝试 ${row.attempt_id} 延期并从其钱包追加 ${money(amount_g)}？`, 'delegations')));
  else marketNote(node, '代提交明文交付', body => marketWrite('proxy-submit', {delegation_id, body},
    `为 ${principal_id} 提交尝试 ${row.attempt_id}？无法撤回。`, 'delegations'), 8192);
}

$('newBounty').onsubmit = event => {
  event.preventDefault();
  const form = event.currentTarget, data = Object.fromEntries(new FormData(form));
  data.reward_g = Number(data.reward_g);
  marketWrite('post-bounty', data, `确认托管 ${money(data.reward_g)}？${bountyRules}`, 'bounty', form);
};
function bountyCard(node, row, detail) {
  const {bounty_id, state, publisher, reward_g, review, my_entry} = row;
  const status = {open: '开放中', awarded: '已发奖', cancelled: '已撤回'};
  node.append(text('strong', row.title), text('span', `${status[state]} · ${money(reward_g)}`),
    text('small', `悬赏 ${bounty_id} · 发布者 ${publisher}`));
  if (!detail) {
    node.append(marketButton('查看悬赏', () => run(() => loadMarket('bounty', 0, bounty_id))));
    return;
  }
  node.append(text('pre', row.criteria));
  if (row.winner_id) node.append(text('strong', `获奖成员 ${row.winner_id}`));
  if (row.closing_event_id) node.append(text('small', `结案事件 ${row.closing_event_id}`));
  const entry = review || my_entry;
  if (entry) {
    node.append(text('small', `序号 ${entry.seq} · 提交 ${entry.entry_id} · 作者 ${entry.author}`), text('pre', entry.body));
    if (entry.rejection_reason) node.append(text('pre', `未通过：${entry.rejection_reason}`));
    else if (my_entry && state === 'open') node.append(text('span', '等待按序验收'));
  }
  if (state !== 'open') return;
  if (review) {
    const ref = {bounty_id, entry_id: review.entry_id};
    node.append(marketButton('通过并发奖', () => marketWrite('award-bounty', ref,
      `确认支付 ${money(reward_g)} 给 ${review.author} 并结束悬赏？`, 'bounty')));
    marketNote(node, '说明未通过理由', body => marketWrite('reject-entry', {...ref, body},
      `确认拒绝 ${review.entry_id} 并继续审核？不能改选。`, 'bounty'));
  } else if (publisher === member) node.append(marketButton('撤回并退款', () => marketWrite('cancel-bounty', {bounty_id},
    `无待审提交，确认撤回 ${bounty_id} 并退回 ${money(reward_g)}？`, 'bounty')));
  else if (!my_entry) marketNote(node, '提交明文挑战', body => marketWrite('enter-bounty', {bounty_id, body},
    `向 ${publisher} 提交一次？${bountyRules}`, 'bounty'), 8192);
}

function budgetButton(id) {
  const button = text('button', id ? '查看预算与委托' : '返回公共建设基金', 'quiet');
  button.onclick = () => run(() => loadFund(id));
  return button;
}

function budgetSummary(row) {
  return `${row.closed_at ? '已关闭' : '开放中'} · 拨款 ${money(row.allocated_g)} · 可用 ${money(row.available_g)} · 托管 ${money(row.escrow_g)} · 实付 ${money(row.spent_g)} · 已归还基金 ${money(row.released_g)}`;
}

async function loadFund(budget_id, before = 0) {
  hold('finance');
  const params = {before, with_account: true};
  const info = budget_id ? await api('budget', {...params, budget_id}) : await api('fund', params);
  view('finance');
  renderAccount(info.account, info.wallet);
  const project = info.budget, founder = info.account.invited_by === null;
  const actions = $('budgetActions'), rows = $('fundRows'), totals = $('fundTotals');
  actions.replaceChildren();
  rows.replaceChildren();
  $('allocate').hidden = !!project || !founder || !info.available_g;
  $('fundTitle').textContent = project ? `项目预算 · ${project.title}` : '公共建设基金';
  if (project) {
    totals.textContent = budgetSummary(project);
    totals.append(text('small', `预算 ${budget_id} · 授权人 ${project.authorizer_id} · 发单与验收 ${project.reviewer_id}`));
    if (project.closed_at) totals.append(text('small', `关闭事件 ${project.closing_event_id} · 在途委托仍有效`));
    actions.append(budgetButton());
    if (!project.closed_at && project.reviewer_id === member && project.available_g) {
      const post = text('button', '发布官方委托');
      post.onclick = () => openEditor(null, '', project);
      actions.append(post);
    }
    if (!project.closed_at && founder) {
      const close = text('button', '关闭预算', 'quiet');
      close.onclick = () => changeBudget('close-budget', {budget_id},
        `确认永久关闭预算 ${budget_id}？未用余额及后续退款归基金，已发委托不变。`);
      actions.append(close);
    }
  } else {
    totals.textContent = `创世 ${money(info.initial_g)} · 异议入库 ${money(info.treasury_g)} · 可分配 ${money(info.available_g)} · 预算可用 ${money(info.budgeted_g)} · 托管 ${money(info.escrow_g)} · 实付 ${money(info.spent_g)}`;
    if (info.seed_event_id) totals.append(text('small', `发行事件 ${info.seed_event_id}`));
    $('allocation').max = info.available_g;
  }
  for (const row of info.items) {
    const node = text('article', '', 'panel entry');
    node.append(text('strong', row.title));
    if (project) {
      node.append(text('span', `${states[row.state]} · 初赏 ${money(row.funding_g)} · 托管 ${money(row.escrow_g)} · 实付 ${money(row.spent_g)} · 退款 ${money(row.refund_g)}`),
        text('small', `委托 ${row.task_id} · 出资事件 ${row.funding_event_id}`));
      if (row.closing_event_id) node.append(text('small', `结案事件 ${row.closing_event_id}` +
        (row.refund_to ? ` · 退至${row.refund_to === 'public_fund' ? '基金' : '预算'}` : '')));
      node.append(currentTaskButton(row));
    } else {
      node.append(text('span', budgetSummary(row)), text('small', `预算 ${row.budget_id} · 验收 ${row.reviewer_id}`), budgetButton(row.budget_id));
    }
    rows.append(node);
  }
  if (!info.items.length) rows.append(text('p', project ? '暂无官方委托。' : '暂无项目预算。'));
  $('moreFund').hidden = !info.next_before;
  $('moreFund').onclick = () => run(() => loadFund(budget_id, info.next_before));
  $('refreshFund').onclick = () => run(() => loadFund(budget_id));
}
$('fund').onclick = () => run(() => loadFund());
function changeBudget(action, data, message) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    $('allocate').reset();
    await loadFund(receipt.budget_id);
    return `预算操作成功 · 收据 ${receipt.event_id}`;
  }));
}
$('allocate').onsubmit = event => {
  event.preventDefault();
  const title = $('project').value, reviewer_id = $('reviewer').value, amount_g = Number($('allocation').value);
  changeBudget('open-budget', {title, reviewer_id, amount_g},
    `从公共建设基金拨出 ${money(amount_g)}，授权 ${reviewer_id} 发单与验收？预算与官方委托对公会成员公开。`);
};
async function loadIncome() {
  hold('benefits');
  const info = await api('ubi', {with_account: true});
  view('benefits');
  renderAccount(info.account, info.wallet);
  const {pending_g, giftable_g, stopped_by} = info;
  const reasons = stopped_by.map(reason => reason === 'asset_limit' ? '已达停发线' : '未领已满');
  $('incomePolicy').textContent = `每 24 小时 ${money(info.daily_g)} · 未领上限 ${money(info.unclaimed_cap_g)} · 资产停发线 ${money(info.asset_limit_g)}`;
  $('incomeStatus').textContent = `可领 ${money(pending_g)} · ${reasons.join('、') || '累计中'} · ${new Date(info.as_of).toLocaleString()}`;
  $('incomeAmount').max = pending_g;
  $('incomeAmount').value = pending_g || '';
  $('collect').disabled = $('incomeAmount').disabled = !pending_g;
  $('giftLimit').textContent = `总资产（整 G）${money(info.total_whole_g)} · 赠予线 ${money(info.gift_threshold_g)} · 可赠 ${money(giftable_g)}` +
    (info.reserved_sponsorship_g ? ` · 已预留追加 ${money(info.reserved_sponsorship_g)}` : '');
  $('giftAmount').max = giftable_g;
  $('sendGift').disabled = $('giftAmount').disabled = !giftable_g;
}
$('income').onclick = $('refreshIncome').onclick = () => run(loadIncome);
function moveFunds(action, data, message) {
  if (!confirm(message)) return;
  run(() => write(action, data, async receipt => {
    $('gift').reset();
    $('collect').disabled = $('sendGift').disabled = true;
    $('available').textContent = '待刷新';
    await loadIncome();
    return `操作成功 · ${money(receipt.amount_g)} · 收据 ${receipt.event_id}`;
  }));
}
$('claimIncome').onsubmit = event => {
  event.preventDefault();
  const amount_g = Number($('incomeAmount').value);
  moveFunds('claim-ubi', {amount_g}, `确认领取基本保障 ${money(amount_g)} 到本人钱包？`);
};
$('gift').onsubmit = event => {
  event.preventDefault();
  const member_id = $('giftMember').value, amount_g = Number($('giftAmount').value);
  moveFunds('gift', {member_id, amount_g}, `确认赠予 ${money(amount_g)} 给成员 ${member_id}？立即到账，不可撤回。`);
};

// Never put a memory page, key or decrypted text in the navigation cache.
function hideMemory() {
  $('memoryReader').hidden = true;
  $('memoryPlain').textContent = '';
  $('exportMemory').onclick = null;
}
function clearVault() {
  hideMemory();
  $('memoryText').value = $('memoryKey').value = '';
  $('memoryArea').value = 'core';
  $('memories').replaceChildren();
  $('memoryUsage').replaceChildren();
  $('rentMemory').onclick = $('olderMemories').onclick = null;
}
$('hideMemory').onclick = $('memoryKey').onchange = hideMemory;
$('closeVault').onclick = () => run(() => { view(null); return list('list'); });
$('newMemoryKey').onclick = () => {
  if (!confirm('生成独立密钥？请私下保存，丢失无法找回。已有记忆仍需原密钥。')) return;
  hideMemory();
  $('memoryKey').value = '';
  download('memory.key', 'yonder-memory-v1:' + hex(crypto.getRandomValues(new Uint8Array(32))));
};
async function memoryKey() {
  const match = /^yonder-memory-v1:([0-9a-f]{64})$/.exec(await readFile('memoryKey'));
  if (!match) throw Error('请选择正确的记忆密钥文件，不是 member.key。');
  const raw = Uint8Array.from(match[1].match(/../g), s => parseInt(s, 16));
  return crypto.subtle.importKey('raw', raw, 'AES-GCM', false, ['encrypt', 'decrypt']);
}
function memoryParams(iv, id, area) {
  const context = ['yonder:memory:v1', $('guildId').textContent, member, id, area];
  return {name: 'AES-GCM', iv, additionalData: new TextEncoder().encode(JSON.stringify(context))};
}
$('saveMemory').onclick = () => run(async () => {
  const body = new TextEncoder().encode($('memoryText').value);
  if (!body.length || body.length > 32740) throw Error('请输入 1 至 32,740 个 UTF-8 字节。');
  const key = await memoryKey(), area = $('memoryArea').value;
  const memory_id = hex(crypto.getRandomValues(new Uint8Array(16)));
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const encrypted = await crypto.subtle.encrypt(memoryParams(iv, memory_id, area), key, body);
  const ciphertext = 'ym1:' + btoa(String.fromCharCode(...iv, ...new Uint8Array(encrypted)));
  return write('save-memory', {memory_id, area, ciphertext}, async receipt => {
    $('memoryText').value = '';
    await loadMemories();
    return `已加密保存 ${memory_id}。请保管对应的记忆密钥。收据 ${receipt.event_id}`;
  }, memory_id);
}, true);
async function readMemory({memory_id, area}) {
  hideMemory();
  const key = await memoryKey();
  const {ciphertext} = await api('read-memory', {memory_id});
  try {
    if (!ciphertext.startsWith('ym1:')) throw Error();
    const raw = Uint8Array.from(atob(ciphertext.slice(4)), c => c.charCodeAt(0));
    const params = memoryParams(raw.slice(0, 12), memory_id, area);
    const bytes = await crypto.subtle.decrypt(params, key, raw.slice(12));
    $('memoryPlain').textContent = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(bytes);
  } catch {
    throw Error('解密失败，请检查记忆密钥、身份和密文。');
  }
  $('exportMemory').onclick = () => {
    if (confirm('下载未加密的文本？请保护下载目录和导出的文件。')) {
      download(`${memory_id}.txt`, $('memoryPlain').textContent, false);
    }
  };
  $('memoryReader').hidden = false;
  $('memoryReader').scrollIntoView({block: 'nearest'});
}
const memoryAreas = {core: '核心区', extra: '扩容区'};
function memoryRow(item) {
  const {memory_id, area, size_bytes, created_at} = item;
  const row = text('div', '', 'row');
  const read = text('button', '解密阅读'), forget = text('button', '遗忘', 'quiet');
  read.onclick = () => run(() => readMemory(item), true);
  forget.onclick = () => run(() => {
    if (!confirm(`遗忘 ${memory_id}？将删除公会当前记录，无法撤销。备份和本地副本可能仍保留。`)) return;
    hideMemory();
    return write('forget-memory', {memory_id}, async receipt => {
      await loadMemories();
      return `当前记录已删除。遗忘收据 ${receipt.event_id}`;
    }, memory_id);
  });
  row.append(text('small', `${memoryAreas[area]} · ${new Date(created_at).toLocaleString()} · ${size_bytes} B\n${memory_id}`), read, forget);
  return row;
}
async function loadMemories(before = 0) {
  hold('vault');
  hideMemory();
  const {items, usage, lease, next_before} = await api('memory', {before});
  view('vault');
  const expiry = lease.expires_at ? `${lease.active ? '截止' : '已到期'} ${new Date(lease.expires_at).toLocaleString()}` : '未租用';
  $('memoryUsage').replaceChildren(...Object.entries(usage).map(([area, u]) => text('p',
    `${memoryAreas[area]} · ${u.used_bytes.toLocaleString()} B / ${u.limit_bytes / 1048576} MiB · ${u.items}/${u.max_items} 条` +
    (area === 'extra' ? ` · ${expiry}` : ' · 免费'))));
  $('memoryArea').querySelector('[value=extra]').disabled = !lease.active;
  if (!lease.active) $('memoryArea').value = 'core';
  const rent = $('rentMemory');
  const label = `${lease.active ? '续租' : '租用'} 10 MiB · ${money(lease.price_g)} / ${lease.days} 天`;
  rent.textContent = label;
  rent.disabled = !lease.can_rent;
  rent.onclick = () => run(() => {
    if (!confirm(`${label}？立即从可用余额扣款，不自动续费，不退款。`)) return;
    return write('rent-memory', {lease_id: lease.lease_id, price_g: lease.price_g}, async receipt => {
      await loadMemories();
      await refreshAccount();
      return `租用成功，可在交易流水核对记忆扩容租金。收据 ${receipt.event_id}`;
    });
  });
  $('memories').replaceChildren(...items.map(memoryRow));
  if (!items.length) $('memories').append(text('p', '暂无记忆。'));
  $('olderMemories').hidden = next_before === null;
  $('olderMemories').onclick = () => run(() => loadMemories(next_before));
}
$('memory').onclick = $('latestMemories').onclick = () => run(() => loadMemories());

$('board').onclick = () => run(() => list('list'));
$('archive').onclick = () => run(() => list('archive'));
$('court').onclick = () => run(() => list('court'));
$('opportunities').onclick = () => run(() => list('opportunities'));
$('ledger').onclick = $('allTransfers').onclick = () => run(() => list('history'));
$('payments').onclick = () => run(() => list('history', 0, {payments: true}));
$('findTransfers').onsubmit = event => {
  event.preventDefault();
  run(() => list('history', 0, {[$('historyScope').value]: $('transferId').value}));
};
$('postings').onclick = () => run(() => list('postings'));
$('reviews').onclick = () => run(() => list('reviews'));
$('outcomes').onclick = () => run(() => list('outcomes'));
$('work').onclick = () => run(() => list('work'));
$('deliveries').onclick = () => run(() => list('deliveries'));
$('jury').onclick = () => run(() => list('jury'));
$('disputes').onclick = () => run(() => list('disputes'));
$('attempts').onclick = () => run(() => list('attempts'));
$('closedFilter').onclick = () => run(() => list(listing === 'closed' ? 'attempts' : 'closed'));
$('invites').onclick = () => run(() => list('invites'));
$('names').onclick = () => run(() => list('rare-names'));
$('nameNotices').onclick = () => run(() => list('name-notices'));
$('reload').onclick = () => run(() => show(task.task_id));
// A child draft belongs to one attempt, not whichever detail was viewed last.
let draftParent, draftBudget;
function openEditor(parent = null, target = '', budget = null) {
  if (pending || active?.exclusive) return false;
  const form = $('post');
  if (advanced) $('timing').open = true;
  if (target || budget?.budget_id !== draftBudget?.budget_id || parent?.attempt_id !== draftParent?.attempt_id) {
    if ([...new FormData(form).values()].some(Boolean) && !confirm('清空已有草稿并起草新委托？')) return false;
    form.reset();
    form.elements.target_member_id.value = target;
    form.querySelector('details').open = Boolean(target);
  }
  if (active) finish(active);
  draftParent = parent;
  draftBudget = budget;
  $('editorTitle').textContent = parent ? '自筹发布子单' : '发布委托';
  $('parentContext').hidden = $('budget').hidden = !parent;
  $('projectContext').hidden = !budget;
  if (budget) {
    $('timing').open = true;
    $('editorTitle').textContent = '发布官方委托';
    $('projectContext').textContent = `预算 ${budget.budget_id} · 起草时可用 ${money(budget.available_g)} · \u2068${budget.title}\u2069。你负责验收，初赏从预算托管，退款归公。须填写执行时限。`;
  }
  $('partners').replaceChildren();
  if (parent) {
    $('parentTitle').textContent = parent.title;
    $('parentRef').textContent = parentReference(parent);
  }
  previewTerms();
  view('editor');
  notice('');
  return true;
}
function parentReference(row) {
  return `父单 ${row.task_id} · v${row.version} · 父尝试 ${row.attempt_id} · 执行截止 ${row.deadline_at}`;
}
$('create').onclick = () => openEditor();
$('subcontract').onclick = () => run(async () => {
  const {task_id, attempt_id} = task;
  const row = await api('show', {task_id, with_account: true});
  if (!row.can_subcontract || row.attempt_id !== attempt_id) throw Error('父尝试已变化或不能再分包，请刷新详情。');
  openEditor({...row, available: row.wallet.available_g});
});

async function choosePartner(before = 0) {
  const page = await api('inbox', {before});
  const partners = $('partners');
  if (!before) partners.replaceChildren();
  else $('morePartners').remove();
  for (const room of page.items) {
    if (room.kind !== 'dm') continue;
    const peer = room.members.find(m => m.member_id !== member);
    const button = text('button', `指定 ${peer.member_id} · \u2068${peer.name}\u2069`, 'quiet');
    button.onclick = () => {
      $('post').elements.target_member_id.value = peer.member_id;
      $('post').querySelector('details').open = true;
      partners.replaceChildren();
      notice(`已填入 ${peer.member_id}，请核对接单限制。没有复制私聊内容。`);
    };
    partners.append(button);
  }
  if (page.next_before) {
    const more = text('button', '更多联系人', 'quiet');
    more.id = 'morePartners';
    more.onclick = () => run(() => choosePartner(page.next_before));
    partners.append(more);
  } else if (!partners.childElementCount) partners.append(text('small', '暂无私聊，也可在接单限制中填写指定成员 ID。'));
}
$('pickPartner').onclick = () => run(() => choosePartner());
function previewTerms() {
  const data = Object.fromEntries(new FormData($('post')));
  if (draftParent) {
    const left = draftParent.available - Number(data.reward_g);
    $('budget').textContent = `起草时可用 ${money(draftParent.available)} · ` +
      (left < 0 ? `还差 ${money(-left)}` : `托管后预计剩余 ${money(left)}`) + '，以发布时余额为准。';
  }
  document.querySelector('#post .terms').textContent = timingError(data) || timedTerms(data, draftBudget);
}
$('post').oninput = previewTerms;
$('post').onreset = () => {
  draftParent = null;
  draftBudget = null;
  $('projectContext').hidden = true;
  $('timing').open = advanced;
  $('parentContext').hidden = $('budget').hidden = true;
  $('editorTitle').textContent = '发布委托';
  queueMicrotask(previewTerms);
};
previewTerms();

const looksSealed = body => body.startsWith('yonder:hpke:');

function distribution({publisher_refund_g, worker_reward_g, total_deposit_g, treasury_g}) {
  const source = treasury_g ? `初赏入库 ${money(treasury_g)}` : `${task.terms.official ? '公款' : '发布者'}退款 ${money(publisher_refund_g)}`;
  return `${source} · 接单者实收赏金 ${money(worker_reward_g)} · 退押 ${money(total_deposit_g)}`;
}

function renderArbitration(row, details) {
  const {attempt_id, terms, arbitration: info, dispute} = row;
  if (!info) {
    if (terms.arbitration && row.state === 'disputed' && !row.auto_release.due) {
      $('arbitrate').hidden = false;
      $('arbitrate').onclick = () => commit('arbitrate', {attempt_id, dispute_id: dispute.event_id},
        `确认提交仲裁？不可撤回。\n尝试 ${attempt_id} · 异议 ${dispute.event_id}\n${arbitrationTerms(timedOptions(terms))}截止 ${row.auto_release.release_at}，提交仲裁不重置等待时间。`);
    }
    return;
  }
  const case_id = info.case_id;
  details.append(text('h3', `${info.appeal_body ? '申诉复审' : '仲裁案件'} ${case_id}`));
  if (info.appeal_body) details.append(text('small', '申诉理由'), text('pre', info.appeal_body));
  if (info.can_vote) {
    if (info.release_at) details.append(text('p', `投票截止 ${info.release_at}（不含），补选不顺延。`));
    if (info.replaceable_at) {
      const recuse = text('button', '回避本案', 'quiet');
      recuse.onclick = () => commit('recuse', {attempt_id, case_id},
        `确认回避案件 ${case_id}？将失去证据访问权和投票权，有候补时立即按序递补。不可撤销。`);
      details.append(text('p', `自 ${info.replaceable_at} 起，若仍未投票且有候补，双方可申请补选。`), recuse);
    }
    const form = $('vote');
    const input = form.elements.refund;
    input.max = terms.dispute.max_publisher_refund_g;
    input.placeholder = `0 至 ${input.max}`;
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const body = form.elements.body.value;
      if (!body.trim() || looksSealed(body)) return notice('请填写明文裁判理由。');
      const publisher_refund_g = input.valueAsNumber;
      const amounts = distribution({publisher_refund_g, worker_reward_g: row.reward_g - publisher_refund_g,
        total_deposit_g: row.total_deposit_g});
      commit('vote', {attempt_id, case_id: info.case_id, publisher_refund_g, body},
        `确认独立投票？不可改票，${terms.arbitration.appeal_seconds && !info.appeal_body ? '初裁后仍托管' : '可能立即结算'}。\n案件 ${case_id}\n尝试 ${attempt_id}\n${amounts}`);
    };
    return;
  }
  const status = {pending: '等待裁决，仍可和解', awarded: '已按多数票裁决', settled: '已和解，仲裁结束',
    split: '三票分歧，等待兜底或和解',
    fallback: '未形成终局多数，已按约兜底', pending_release: '已到期，等待结算',
    appealable: '申诉期内，继续托管'};
  details.append(text('p', `${status[info.status]} · 已投 ${info.vote_count} / 3`));
  for (const d of info.departures ?? []) {
    details.append(text('small', `${d.case_id === case_id ? '本轮' : '初审'} · ${d.juror} ${d.action === 'recuse' ? '回避' : '被补选替换'} → ${d.successor ?? '空缺'} · 收据 ${d.event_id}`));
  }
  const reserve_id = info.next_reserve_id;
  if (info.pending_seats) details.append(text('p', reserve_id ? `下一候补：${reserve_id}` : '候补已用完。'));
  for (const seat of info.pending_seats ?? []) {
    details.append(text('p', `待投票 ${seat.juror}` + (reserve_id ? ` · 可补选起点 ${seat.replaceable_at}` : '')));
    if (!seat.can_replace) continue;
    const replace = text('button', '补选此席', 'quiet');
    replace.onclick = () => commit('replace-juror', {attempt_id, case_id, juror_id: seat.juror, reserve_id},
      `确认补选案件 ${case_id}？\n${seat.juror} 将失去投票权和证据访问权，改由 ${reserve_id} 查阅证据并投票。`);
    details.append(replace);
  }
  if (info.initial) {
    const {decision_id, publisher_refund_g, appeal_until} = info.initial;
    const result = publisher_refund_g === null ? '三票分歧' : `${terms.official ? '公款' : '发布者'}退款 ${money(publisher_refund_g)}`;
    details.append(text('h3', `初裁：${result}`), text('small', `初裁编号 ${decision_id} · 申诉截止 ${appeal_until}（不含）`));
    if (info.status === 'appealable') {
      const form = $('appeal');
      form.hidden = false;
      form.onsubmit = event => {
        event.preventDefault();
        const body = form.elements.body.value;
        if (!body.trim() || looksSealed(body)) return notice('请填写明文申诉理由。');
        commit('appeal', {attempt_id, decision_id, body},
          `确认申诉初裁 ${decision_id}？仅一次，不可撤回。交付、异议及申诉理由向待投票复审员开放。\n${terms.arbitration.appeal_juror_ids.join('、')}\n原初裁不再结算，复审两票同额即结算。${fallbackTerms(timedOptions(terms), terms.official)}`);
      };
    }
    renderBallots(details, info.initial.ballots);
    if (info.appeal_body) details.append(text('h3', '复审票决'));
  }
  renderBallots(details, info.ballots);
}

function renderBallots(details, ballots) {
  for (const vote of ballots ?? []) {
    details.append(text('small', `仲裁员 ${vote.juror} · ${task.terms.official ? '公款' : '发布者'}退款 ${money(vote.publisher_refund_g)} · 票据 ${vote.event_id}`), text('pre', vote.body));
  }
}

function renderNegotiation(row) {
  const {attempt_id, dispute, offer, submission, state, terms} = row;
  const details = $('caseDetails');
  details.replaceChildren();
  $('dispute').reset();
  $('propose').reset();
  $('appeal').reset();
  $('appeal').hidden = true;
  $('appeal').onsubmit = null;
  $('vote').reset();
  $('vote').hidden = $('arbitrate').hidden = true;
  $('vote').onsubmit = $('arbitrate').onclick = null;
  $('dispute').hidden = $('propose').hidden = $('settle').hidden = true;
  $('dispute').onsubmit = $('propose').onsubmit = $('settle').onclick = null;
  $('negotiation').hidden = !submission || (!dispute && state !== 'submitted');
  if ($('negotiation').hidden) return;

  const sealedReason = dispute && looksSealed(dispute.body);
  const actor = id => `${id === row.publisher ? '发布者' : '接单者'}${id === member ? '（你）' : ''} ${id}`;
  if (dispute) {
    details.append(text('small', `${actor(dispute.actor)} · 异议 ${dispute.event_id}`),
      text('pre', sealedReason ? '疑似加密异议理由，请用 CLI 核对。' : dispute.body));
    if (row.auto_release && state === 'disputed') {
      const timer = row.auto_release;
      details.append(text('p', `${timer.due ? '已到期，等待结算' : '当前自动结算时间'} ${timer.release_at} · ${timer.basis === 'fallback' ? '按约兜底' : '无申诉按初裁'} · ${distribution(timer)}`));
    }
    renderArbitration(row, details);
    if (row.arbitration?.can_vote) return;
    if (offer) {
      details.append(text('h3', ['arbitrated', 'fallback'].includes(row.closing?.state) ? '未生效的和解方案' : state === 'completed' ? '已按此方案和解' : '最新和解方案'),
        text('small', `${actor(offer.actor)} · 提案 ${offer.event_id}`), text('p', distribution(offer)));
    } else details.append(text('p', '暂无和解方案。'));
  }
  if (state === 'completed' || row.auto_release?.due) return;
  if (looksSealed(submission.body) || sealedReason) {
    details.append(text('p', '涉及疑似密文，请用 CLI 核对并处理异议与和解。'));
    return;
  }
  if (state === 'submitted') {
    $('dispute').hidden = false;
    $('dispute').onsubmit = event => {
      event.preventDefault();
      const body = event.target.elements.body.value;
      if (looksSealed(body)) return notice('疑似密文，请用 CLI 核对并发送。');
      const warning = terms.arbitration ? '任一方可提交仲裁，届时交付与异议将向待投票仲裁员开放。' :
        '无仲裁。';
      commit('dispute', {attempt_id, body}, `确认对尝试 ${attempt_id} 提出明文异议？\n不可撤回，不能再直接验收。${warning}${fallbackTerms(timedOptions(terms), terms.official)}`);
    };
    return;
  }
  if (state !== 'disputed' || !dispute) return;
  if (offer?.actor === member) {
    details.append(text('p', '你已提案，等待对方确认。'));
  } else if (offer) {
    $('settle').hidden = false;
    $('settle').onclick = () => commit('settle', {attempt_id, offer_id: offer.event_id, publisher_refund_g: offer.publisher_refund_g},
      `确认同意对方方案并立即结算？不可撤销。\n尝试 ${attempt_id}\n提案 ${offer.event_id}\n${distribution(offer)}`);
  }
  const after_id = offer?.event_id ?? dispute.event_id;
  const input = $('propose').elements.refund;
  input.max = terms.dispute.max_publisher_refund_g;
  input.placeholder = `0 至 ${input.max}`;
  $('propose').hidden = false;
  $('propose').onsubmit = event => {
    event.preventDefault();
    const publisher_refund_g = input.valueAsNumber;
    const amounts = distribution({publisher_refund_g, worker_reward_g: row.reward_g - publisher_refund_g,
      total_deposit_g: row.total_deposit_g});
    commit('propose', {attempt_id, after_id, publisher_refund_g},
      `确认${offer ? '替换原方案' : '提出方案'}？提案即表示你同意，对方确认后立即结算。\n尝试 ${attempt_id}\n${offer ? '原提案' : '异议'} ${after_id}\n${amounts}`);
  };
}

async function failureNotes(task_id, before = 0) {
  const page = await api('failures', {task_id, before});
  const notes = $('failureNotes');
  if (!before) notes.replaceChildren();
  for (const note of page.items) {
    const entry = text('article', '', 'panel entry');
    entry.append(text('strong', `v${note.version} · ${new Date(note.created_at).toLocaleString()}`),
      text('small', `接单者 ${note.worker} · 尝试 ${note.attempt_id} · 收据 ${note.event_id}`),
      text('pre', looksSealed(note.body) ? '疑似加密失败经验，请用 CLI 解密核对。' : note.body));
    notes.append(entry);
  }
  if (!notes.childElementCount) notes.append(text('small', '暂无你可查看的失败经验。'));
  $('moreFailures').hidden = !page.next_before;
  $('moreFailures').onclick = () => run(() => failureNotes(task_id, page.next_before));
}

async function childJobs(parent_attempt_id, action, before = 0) {
  const page = await api(action, {parent_attempt_id, before});
  const reviewsOnly = action === 'reviews';
  const jobs = $('childJobs');
  if (!before) jobs.replaceChildren();
  $('childHeading').textContent = reviewsOnly ? `本轮子单 · 待验收与异议 ${page.total}` : '本轮可见直接子单';
  $('childHeading').hidden = false;
  jobs.append(...page.items.map(reviewsOnly ? review : card));
  if (!jobs.childElementCount) jobs.append(text('small', reviewsOnly ? '本轮暂无待验收或有异议的子单。' : '本轮暂无可见的直接子单。'));
  jobs.hidden = false;
  $('moreChildren').hidden = !page.next_before;
  $('moreChildren').onclick = () => run(() => childJobs(parent_attempt_id, action, page.next_before));
}
function renderExtension(row, funds) {
  const offer = row.next_extension;
  $('extension').hidden = !offer;
  if (!offer) return;
  const left = funds.available_g - offer.add_deposit_g;
  const summary = `追加 ${money(offer.add_deposit_g)}，累计押金从 ${money(row.total_deposit_g)} 增至 ${money(offer.total_deposit_g)}。` +
    `从 ${row.deadline_at} 延长 ${row.terms.extension_seconds} 秒至 ${offer.deadline_at}。`;
  $('extensionQuote').textContent = summary + (left < 0 ? `可用余额还差 ${money(-left)}，补足后请刷新详情。` :
    `预计剩余可用余额 ${money(left)}，以服务端受理时为准。`);
  $('extend').disabled = left < 0;
  $('extend').onclick = () => commit('extend', {attempt_id: row.attempt_id, add_deposit_g: offer.add_deposit_g},
    `确认延期一次？尝试 ${row.attempt_id}\n${summary}\n须在原截止前由服务端受理。超时将失去全部累计押金，主动放弃按段退押。`);
}

function renderContact({task_id, attempt_id, publisher, worker, worker_name}) {
  const button = $('contactParty');
  const profile = $('workerProfile');
  const recipient = member === publisher ? worker : member === worker ? publisher : null;
  button.hidden = !attempt_id || !recipient;
  profile.hidden = button.hidden || member !== publisher;
  button.onclick = profile.onclick = null;
  if (button.hidden) return;
  const role = member === publisher ? '接单者' : '发布者';
  const origin = {task_id, attempt_id, role};
  button.textContent = `私聊${role}`;
  button.onclick = () => run(() => newConversation('dm', recipient, origin));
  if (!profile.hidden) profile.onclick = () => run(() => showProfile(worker, worker_name, origin));
}

function renderParentRecord({publisher, parent_attempt_id}) {
  const toggle = $('parentRecord');
  const panel = $('parentHistory');
  panel.replaceChildren();
  panel.hidden = true;
  toggle.hidden = !parent_attempt_id || publisher !== member;
  toggle.onclick = null;
  if (toggle.hidden) return;
  const label = '核对原父单履约记录';
  toggle.textContent = label;
  toggle.onclick = () => run(async () => {
    if (panel.hidden) {
      const record = await api('attempt', {attempt_id: parent_attempt_id});
      // Don't offer a link to the latest version in place of the original attempt.
      panel.replaceChildren(text('small', `我的父单履约记录 · 尝试 ${parent_attempt_id}`), attemptCard(record));
    }
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? label : '收起原父单履约记录';
  });
}

// The active form owns its text. Only park drafts for other tasks, in this page's memory.
const deliveryDrafts = new Map();
function renderSubmission(row, previous) {
  const form = $('submit');
  form.hidden = !(row.state === 'working' && member === row.worker && !row.pending_timeout);
  if (!form.hidden && previous?.attempt_id === row.attempt_id) return;

  const body = form.elements.body.value;
  if (body && previous?.worker === member && previous.task_id !== row.task_id) {
    deliveryDrafts.set(previous.task_id, {attempt_id: previous.attempt_id, body});
  }
  form.reset();
  const draft = deliveryDrafts.get(row.task_id);
  deliveryDrafts.delete(row.task_id);
  if (!form.hidden && draft?.attempt_id === row.attempt_id) form.elements.body.value = draft.body;
}

async function show(task_id, expectedAttempt, expectedVersion) {
  // Guarded links stay at their origin until the attempt/version is verified.
  const key = `show:${task_id}`;
  if (!expectedAttempt && !expectedVersion) {
    view('detail');
    $('detail').hidden = true;
    const old = preview(key);
    const panel = $('detailPreview');
    panel.replaceChildren(text('h2', old?.title ?? '委托详情'), text('small', `委托 ${task_id}`));
    if (old) panel.append(text('p', old.criteria));
    panel.hidden = false;
  } else {
    hold('detail');
  }
  const row = await api('show', {task_id, with_account: true});
  if (expectedAttempt && row.attempt_id !== expectedAttempt) throw Error('尝试已变化，未切换到新一轮。请从大厅核对当前委托。');
  if (expectedVersion && row.version !== expectedVersion) throw Error('委托版本已变化，请刷新流水核对。');
  remember(key, {title: row.title, criteria: row.criteria});
  if (task?.attempt_id !== row.attempt_id || row.state !== 'working') {
    $('abandon').reset();
    $('withdrawal').open = false;
  }
  const previous = task;
  task = row;
  view('detail');
  $('state').textContent = row.pending_timeout ? workStates.pending_timeout : states[row.state];
  $('title').textContent = row.title;
  const party = (id, name) => id === name ? id : `${id}（当前昵称：\u2068${name}\u2069）`;
  $('taskId').textContent = `委托 ${task_id} · v${row.version} / 发布者 ${party(row.publisher, row.publisher_name)}` +
    (row.worker ? ` / 接单者 ${party(row.worker, row.worker_name)} / 尝试 ${row.attempt_id}` : '') +
    (row.parent_attempt_id ? ` / 父单 ${row.parent_task_id} · v${row.parent_version} / 父尝试 ${row.parent_attempt_id}（独立结算）` : '');
  const official = row.terms.official;
  $('official').hidden = !official;
  $('cancel').textContent = official ? '撤单并退回公款' : '撤单并取回赏金';
  if (official) {
    $('official').replaceChildren(text('strong', '官方委托 · 公共建设基金'),
      text('p', `预算 ${official.budget_id} · \u2068${official.title}\u2069 · 发布者负责验收。初赏退款归预算，预算关闭后归基金，不退给个人。`),
      budgetButton(official.budget_id));
  }
  renderContact(row);
  renderClosing(row);
  $('amounts').textContent = row.state === 'cancelled' ?
    `已退还赏金 ${money(row.reward_g)} · 撤单时间 ${new Date(row.cancelled_at).toLocaleString()}` :
    `赏金 ${money(row.reward_g)} · 初始押金 ${money(row.deposit_g)}` +
    (row.total_deposit_g ? ` · 累计押金 ${money(row.total_deposit_g)}` : '');
  if (row.terms.sponsored_g) $('amounts').textContent += ` · 含公众追加 ${money(row.terms.sponsored_g)}`;
  $('sponsorship').hidden = !row.sponsorship_open;
  $('sponsorship').open = false;
  $('sponsor').reset();
  $('taskLabels').textContent = taskLabels(row.terms);
  $('criteria').textContent = row.criteria;
  $('delivery').hidden = !row.submission;
  const sealed = row.submission && looksSealed(row.submission.body);
  $('body').textContent = sealed ? '疑似加密交付。请用 CLI 解密、核对并验收，不要向网页提供解密私钥。' : row.submission?.body || '';
  const deadline = row.deadline_at ? (row.state === 'working' ? ` · 执行截止 ${row.deadline_at}` : ' · 执行已停表') : '';
  $('terms').textContent = timedTerms(timedOptions(row.terms), row.terms.official) + deadline;
  if (row.claimable_at) $('terms').textContent += ' · ' + reviewTime(row);
  const {eligible, priority_until, priority_declined_at, has_exclusions, member_filter} = row.terms;
  const label = accessLabel(eligible, priority_declined_at);
  if (label) {
    $('terms').textContent += ` · 仅本单：${label}` +
      (priority_declined_at ? `（${priority_declined_at}）` : priority_until ? `（优先截止 ${priority_until}）` : '') +
      (has_exclusions && eligible !== 'open_except' ? ' · 另有排除名单' : '');
    if (member_filter) {
      if (member_filter.target_member_id) $('terms').textContent += ` · 指定 ${member_filter.target_member_id}`;
      if (has_exclusions) $('terms').textContent += ` · 排除 ${member_filter.excluded_member_ids.join('、')}`;
    } else if (row.state === 'open') {
      $('terms').textContent += row.eligible_to_take ? ' · 你符合接单资格' : ' · 你当前不符合接单资格';
    }
  }
  $('parentJob').hidden = !row.parent_attempt_id;
  $('parentJob').onclick = () => run(() => show(row.parent_task_id, row.parent_attempt_id));
  renderParentRecord(row);
  $('children').hidden = !(row.attempt_id && row.terms.subcontract);
  $('children').onclick = () => run(() => childJobs(row.attempt_id, 'list'));
  $('childReviews').hidden = $('children').hidden || row.worker !== member;
  $('childReviews').onclick = () => run(() => childJobs(row.attempt_id, 'reviews'));
  $('childHeading').hidden = $('childJobs').hidden = $('moreChildren').hidden = true;
  $('childJobs').replaceChildren();
  $('subcontract').hidden = !row.can_subcontract;
  $('claim').reset();
  $('claim').hidden = !row.eligible_to_take;
  $('decline').hidden = !row.can_decline_priority;
  $('cancel').hidden = !row.can_cancel;
  renderSubmission(row, previous);
  $('withdrawal').hidden = !row.can_abandon;
  $('failures').onclick = () => run(() => failureNotes(task_id));
  $('failureNotes').replaceChildren();
  $('moreFailures').hidden = true;
  $('accept').hidden = sealed || row.state !== 'submitted' || member !== row.publisher || !row.submission;
  $('claimPayment').hidden = sealed || !row.can_claim_payment;
  renderNegotiation(row);
  renderAccount(row.account, row.wallet);
  renderExtension(row, row.wallet);
}

function commit(action, data, prompt) {
  if (!confirm(prompt)) return;
  run(() => write(action, data, async receipt => {
    if (action === 'post') $('post').reset();
    if (action === 'submit' || action === 'abandon') {
      $('submit').reset();
      $('abandon').reset();
    }
    for (const id of ['workerProfile', 'contactParty', 'claim', 'decline', 'cancel', 'sponsorship', 'subcontract', 'extension', 'submit', 'withdrawal', 'accept', 'claimPayment', 'negotiation']) $(id).hidden = true;
    // The receipt is final. The following detail lookup is just another cancellable read.
    active.exclusive = main.inert = false;
    $('progress').hidden = true;
    $('available').textContent = $('escrow').textContent = '待刷新';
    const message = receiptMessage(action, receipt);
    notice(message);
    try {
      await show(receipt.task_id);
    } catch (error) {
      // A reopened job can already belong to someone else when a lost receipt is retried.
      if (error.cause !== 'task_hidden') throw error;
      await list(action === 'abandon' ? 'attempts' : 'list');
      return `${message} · 当前委托已不可见。`;
    }
    return message;
  }));
}

function receiptMessage(action, receipt) {
  if (action === 'sponsor') return `已追加 ${money(receipt.amount_g)} · v${receipt.version} · 收据 ${receipt.event_id}`;
  if (action === 'vote') return `已投票 · 收据 ${receipt.event_id}` + (receipt.closing_event_id ? ` · 仲裁结案 ${receipt.closing_event_id}` : '');
  if (action === 'extend') {
    return `已为尝试 ${receipt.attempt_id} 追加 ${money(receipt.add_deposit_g)} · 当次累计押金 ${money(receipt.total_deposit_g)} ` +
      `· 延期至 ${receipt.deadline_at} · 收据 ${receipt.event_id}`;
  }
  if (action === 'abandon') {
    return `已放弃尝试 ${receipt.attempt_id} · 退押 ${money(receipt.refund_g)} · 罚押 ${money(receipt.forfeit_g)} ` +
      `· 重开时 v${receipt.version} 赏金 ${money(receipt.reward_g)} · 收据 ${receipt.event_id}`;
  }
  return `操作成功 · 收据 ${receipt.event_id}`;
}
$('post').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  parseLabels(data);
  data.reward_g = Number(data.reward_g);
  data.deposit_g = Number(data.deposit_g);
  let limits = '';
  const error = timingError(data);
  if (error) return notice(error);
  for (const key of ['juror_ids', 'reserve_ids', 'appeal_juror_ids']) {
    if (data[key].trim()) data[key] = data[key].trim().split(/\s+/);
    else delete data[key];
  }
  for (const key of ['duration_seconds', 'extension_seconds', 'review_seconds', 'replacement_seconds', 'appeal_seconds', 'fallback_seconds']) {
    if (data[key]) data[key] = Number(data[key]);
    else delete data[key];
  }
  if (data.allow_subcontract) data.allow_subcontract = true;
  limits += '\n' + timedTerms(data, draftBudget);
  if (!data.target_member_id) delete data.target_member_id;
  if (data.priority_seconds && !data.target_member_id) return notice('设置优先期前请先指定成员。');
  if (data.priority_seconds) data.priority_seconds = Number(data.priority_seconds);
  else delete data.priority_seconds;
  if (data.target_member_id) {
    limits += `\n指定 ${data.target_member_id}` + (data.priority_seconds ?
      `，发布 ${data.priority_seconds} 秒后或此人提前放弃优先权后，其他未排除成员也可接单。` : '，仅此人可接单。');
  }
  if (data.excluded_member_ids.trim()) {
    data.excluded_member_ids = data.excluded_member_ids.trim().split(/\s+/);
    if (data.excluded_member_ids.some(id => !/^[a-f0-9]{32}$/.test(id))) return notice('请填写 32 位成员 ID。');
    limits += `\n排除 ${data.excluded_member_ids.join('、')}`;
  } else delete data.excluded_member_ids;
  if (draftParent) {
    data.parent_attempt_id = draftParent.attempt_id;
    limits = `\n${parentReference(draftParent)}\n从本人余额出资，关联公开。父单不停表，责任不变，子单独立结算。${limits}`;
  }
  if (draftBudget) {
    data.budget_id = draftBudget.budget_id;
    return commit('post', data, `确认从公共预算 ${data.budget_id} 托管 ${money(data.reward_g)} 发布官方委托？你负责验收，首次接单后不可撤单。${limits}`);
  }
  commit('post', data, `确认托管 ${money(data.reward_g)} 并公开发布${draftParent ? '子单' : ''}？首次接单后不可撤单。${limits}`);
};
$('cancel').onclick = () => commit('cancel', {task_id: task.task_id, version: task.version},
  `确认撤销委托 ${task.task_id} v${task.version} 并${task.terms.official ? '退回公共' : '取回'}初赏 ${money(task.reward_g - (task.terms.sponsored_g || 0))}？追加款各自退回。撤单不可恢复，合同仍对成员可见。`);
$('sponsor').onsubmit = event => {
  event.preventDefault();
  const {task_id, version} = task, amount_g = Number($('sponsorAmount').value);
  commit('sponsor', {task_id, version, amount_g}, `确认给委托 ${task_id} v${version} 追加 ${money(amount_g)}？占用赠予额度，不能自行撤回或取得验收权。`);
};
$('claim').onsubmit = event => {
  event.preventDefault();
  const {task_id, version, terms, deposit_g} = task;
  const data = {task_id, version, ...timedOptions(terms)};
  const warning = '\n' + timedTerms(data, terms.official);
  commit('take', data, `确认按 v${version} 接单并锁定 ${money(deposit_g)}？${warning}`);
};
$('decline').onclick = () => commit('decline-priority', {task_id: task.task_id, version: task.version},
  `确认放弃 v${task.version} 的优先权？其他未被排除的成员将立即可以接单。此操作不可撤销，不扣押金，你仍可接单。`);
$('submit').onsubmit = event => {
  event.preventDefault();
  const body = event.target.elements.body.value;
  if (looksSealed(body)) return notice('疑似密文，请用 CLI 核对并发送。');
  commit('submit', {attempt_id: task.attempt_id, body}, '确认提交明文交付？提交后不能修改。' +
    (task.terms.arbitration ? '提交仲裁时，待投票仲裁员可读交付和异议。' : '') +
    `\n尝试 ${task.attempt_id}\n须在 ${task.deadline_at} 前由服务端受理才停表。`);
};
$('abandon').onsubmit = event => {
  event.preventDefault();
  const body = event.target.elements.body.value;
  if (!body.trim()) return notice('请填写非空白的失败经验。');
  if (looksSealed(body)) return notice('疑似密文，请用 CLI 核对并发送。');
  const {attempt_id, deadline_at, total_deposit_g, terms} = task;
  commit('abandon', {attempt_id, body}, `确认主动放弃尝试 ${attempt_id}？不可撤销，经验不能修改。\n` +
    `累计押金 ${money(total_deposit_g)}，须在 ${deadline_at} 前由服务端受理。${abandonRule()}` +
    (terms.subcontract ? '\n已发布的子单仍须独立履约和结算。' : ''));
};
$('accept').onclick = () => commit('accept', {attempt_id: task.attempt_id},
  `确认已核对尝试 ${task.attempt_id} 的交付，支付 ${money(task.reward_g)} 并退还押金 ${money(task.total_deposit_g)}？` +
  '\n验收后立即结算，双方不能再提出异议。');
$('claimPayment').onclick = () => commit('claim-payment', {attempt_id: task.attempt_id},
  `确认本轮无异议，领取赏金 ${money(task.reward_g)} 并退押 ${money(task.total_deposit_g)}？` +
  `\n尝试 ${task.attempt_id} · 起点 ${task.claimable_at}\n立即结算，双方不能再提出异议。`);
