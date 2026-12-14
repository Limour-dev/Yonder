const $ = id => document.getElementById(id);
const states = {open: '待接单', working: '进行中', submitted: '待验收', disputed: '异议中', completed: '已结算'};
const kinds = {grant: '初始金', fund: '托管赏金', lock: '锁定押金', pay: '支付赏金',
  return: '退还资金', forfeit: '押金转赏金'};
const manual = '无期限 · 单人独占 · 非独占使用权。合同对成员公开，网页交付为明文，服务端可读，向双方展示。发布者手动验收后支付赏金并退押金。不能撤单、退款或仲裁，失联可能永久锁款。';
const errors = {unauthorized: '密钥与公会不匹配或已失效', invalid_invite: '邀请无效或已使用',
  insufficient_funds: '可用余额不足', state_changed: '状态已变化，请刷新并重新核对',
  invalid_text: '请核对文本长度，不能只含空白', idempotency_conflict: '请求与旧收据不符，请核对原始输入'};
const money = n => `${n.toLocaleString('zh-CN')} G`;
const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
const secret = kind => `${kind}_${hex(crypto.getRandomValues(new Uint8Array(32)))}`;
let token, member, task, listing, next, busy, pending;

function notice(text) {
  $('message').textContent = text;
  $('notice').hidden = !text;
}

// Serialize UI actions. An ambiguous write can only be replayed with its original input and key.
async function run(fn) {
  if (busy) return;
  busy = true;
  $('retry').hidden = true;
  document.querySelector('main').inert = true;
  notice('正在连接…');
  try {
    const message = await fn();
    notice(message || '');
  } catch (err) {
    notice(pending ? '操作结果未知，请勿刷新或重复发起。请恢复连接后原样重试。' : err.message);
  } finally {
    busy = false;
    $('retry').hidden = !pending;
    document.querySelector('main').inert = Boolean(pending);
  }
}

async function api(action, data = {}, key) {
  const headers = {'Content-Type': 'application/json', Authorization: `Bearer ${token}`};
  if (key) headers['Idempotency-Key'] = key;
  const response = await fetch(`/v1/${action}`, {method: 'POST', mode: 'same-origin',
    redirect: 'error', credentials: 'omit', headers, body: JSON.stringify(data), signal: AbortSignal.timeout(15000)});
  const result = await response.json();
  if (response.status >= 500) throw Error('服务暂不可用，请稍后重试');
  if (!response.ok) {
    pending = null;
    throw Error(errors[result.error] || `${result.error}: ${result.hint}`);
  }
  return result;
}

function write(action, data, done, key = crypto.randomUUID()) {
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
$('logout').onclick = () => location.reload();

function download(filename, value) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([value + '\n'], {type: 'application/octet-stream'}));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

async function readSecret(id, kind) {
  const file = $(id).files[0];
  const value = file && file.size <= 128 ? (await file.text()).trim() : '';
  if (!new RegExp(`^${kind}_[0-9a-f]{64}$`).test(value)) throw Error(`请选择有效的 ${kind} 文件`);
  return value;
}

$('joining').ontoggle = () => {
  const joining = $('joining').open;
  $('nickname').disabled = $('invitation').disabled = !joining;
  $('enter').textContent = joining ? '注册并进入大厅 →' : '进入大厅 →';
};
$('generate').onclick = () => download('member.key', secret('member'));
$('login').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    token = await readSecret('key', 'member');
    if (!$('joining').open) return enter();
    const invite = await readSecret('invitation', 'invite');
    return write('join', {name: $('nickname').value, invite}, enter, 'join');
  });
};

async function enter() {
  const me = await api('me');
  member = me.member_id;
  $('name').textContent = me.name;
  $('guildId').textContent = me.guild_id;
  $('memberId').textContent = `成员 ${member} · 节点 ${me.node_id}`;
  $('invite').hidden = me.invited_by !== null;
  $('login').reset();
  $('gate').hidden = true;
  $('guild').hidden = $('logout').hidden = false;
  await list('list');
}

$('invite').onclick = () => run(async () => {
  if (!confirm('签发单次邀请并下载到本机？请仅通过安全渠道交给受邀者。')) return;
  const value = secret('invite');
  const hash = hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))));
  return write('invite', {invite_hash: hash}, receipt => {
    download(`${receipt.invite_id}.invite`, value);
    return '已签发邀请，请妥善保管下载文件。';
  }, hash);
});

function view(id) {
  for (const section of ['editor', 'listing', 'detail']) $(section).hidden = section !== id;
  $('board').classList.toggle('active', id === 'detail' || (id === 'listing' && listing === 'list'));
  $('ledger').classList.toggle('active', id === 'listing' && listing === 'history');
}

async function wallet() {
  const funds = await api('wallet');
  $('available').textContent = money(funds.available_g);
  $('escrow').textContent = money(funds.escrow_g);
}

function text(tag, value, className = '') {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = value;
  return node;
}

function card(item) {
  const node = document.createElement('button');
  node.className = 'panel card';
  const title = text('strong', item.title);
  title.dir = 'auto';
  node.append(text('span', states[item.state], 'badge'), title,
    text('small', `${item.duration_seconds ? `限时 ${item.duration_seconds} 秒` : '无期限'} · 押 ${money(item.deposit_g)}`),
    text('b', money(item.reward_g)));
  node.onclick = () => run(() => show(item.task_id));
  return node;
}

function transfer(row) {
  const node = text('div', '', 'panel entry');
  node.append(text('strong', `${kinds[row.kind] || row.kind} · ${money(row.amount_g)}`),
    text('small', new Date(row.created_at).toLocaleString()),
    text('small', `${row.source} → ${row.destination}`), text('small', `事件 ${row.event_id}`));
  return node;
}

async function list(action, before = 0) {
  const page = await api(action, {before});
  listing = action;
  view('listing');
  const board = action === 'list';
  $('heading').textContent = board ? '全部委托' : '我的流水';
  if (!before) $('items').replaceChildren();
  $('items').append(...page.items.map(board ? card : transfer));
  if (!$('items').childElementCount) $('items').append(text('p', board ? '还没有委托。发布第一份需求吧。' : '暂无流水。'));
  next = page.next_before;
  $('more').hidden = next === null;
  await wallet();
}
$('board').onclick = () => run(() => list('list'));
$('ledger').onclick = () => run(() => list('history'));
$('more').onclick = () => run(() => list(listing, next));
$('refresh').onclick = () => run(() => list(listing));
$('reload').onclick = () => run(() => show(task.task_id));
$('create').onclick = () => view('editor');
document.querySelector('#editor .terms').textContent = manual;

async function show(task_id) {
  const row = await api('show', {task_id});
  if (task?.attempt_id !== row.attempt_id) $('submit').reset();
  task = row;
  view('detail');
  $('state').textContent = states[row.state];
  $('title').textContent = row.title;
  $('taskId').textContent = `委托 ${task_id} · v${row.version} / 发布者 ${row.publisher}` +
    (row.worker ? ` / 接单者 ${row.worker} / 尝试 ${row.attempt_id}` : '');
  $('amounts').textContent = `赏金 ${money(row.reward_g)} · 初始押金 ${money(row.deposit_g)}`;
  $('criteria').textContent = row.criteria;
  $('delivery').hidden = !row.submission;
  const sealed = row.submission?.body.startsWith('yonder:hpke:');
  $('body').textContent = sealed ? '疑似加密交付。请用 CLI 解密、核对并验收，不要向网页提供解密私钥。' : row.submission?.body || '';
  const basic = row.terms.template === 'm1-test-v1';
  $('terms').textContent = basic ? manual : `仅供查看，请用 CLI 核对完整条款并操作。${row.terms.template} · ` +
    `时限 ${row.terms.duration_seconds} 秒` + (row.deadline_at ? ` · 执行截止 ${row.deadline_at}` : '') +
    (row.total_deposit_g ? ` · 累计押金 ${money(row.total_deposit_g)}` : '');
  $('take').hidden = !(basic && row.state === 'open' && member !== row.publisher);
  $('submit').hidden = !(basic && row.state === 'working' && member === row.worker);
  $('accept').hidden = !(basic && !sealed && row.state === 'submitted' && member === row.publisher && row.submission);
  await wallet();
}

function commit(action, data, prompt) {
  if (!confirm(prompt)) return;
  run(() => write(action, data, async receipt => {
    if (action === 'post' || action === 'submit') $(action).reset();
    $('take').hidden = $('submit').hidden = $('accept').hidden = true;
    await show(receipt.task_id);
    return `操作成功 · 收据 ${receipt.event_id}`;
  }));
}
$('post').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  data.reward_g = Number(data.reward_g);
  data.deposit_g = Number(data.deposit_g);
  commit('post', data, `确认托管 ${money(data.reward_g)} 并公开发布？不能撤单。`);
};
$('take').onclick = () => commit('take', {task_id: task.task_id, version: task.version},
  `确认按 v${task.version} 接单并锁定 ${money(task.deposit_g)}？不能主动放弃。`);
$('submit').onsubmit = event => {
  event.preventDefault();
  commit('submit', {attempt_id: task.attempt_id, body: event.target.elements.body.value}, '确认提交？交付后不能修改。');
};
$('accept').onclick = () => commit('accept', {attempt_id: task.attempt_id},
  `确认已核对交付，支付 ${money(task.reward_g)} 并退还押金 ${money(task.deposit_g)}？`);
