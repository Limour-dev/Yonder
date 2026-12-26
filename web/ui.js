// Shared formatting and DOM helpers. No account or navigation state.
export {$, text, money, change, states, workStates, offerStates, accessLabel, taskLabels,
  hex, download, readFile};

const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
const money = n => `${n.toLocaleString('zh-CN')} G`;
const change = n => (n > 0 ? '+' : '') + money(n);
const access = {target_only: '仅指定成员', priority_then_open: '优先期后开放', open_except: '设有排除名单'};
const $ = id => document.getElementById(id);
const states = {open: '待接单', working: '进行中', submitted: '待验收', disputed: '异议中', completed: '已结算', cancelled: '已撤单'};
const workStates = {open: states.open, working: states.working, pending_timeout: '已到期，待结算', submitted: states.submitted,
  disputed: states.disputed, accepted: '手动验收', settled: '双方和解', arbitrated: '仲裁结案', fallback: '到期兜底', cancelled: states.cancelled,
  abandoned: '主动放弃', timed_out: '已超时'};
const offerStates = {incoming: '对方已提案，待回应', outgoing: '我已提案，等待对方回应', no_offer: '暂无和解方案'};

function download(filename, value) {
  const link = document.createElement('a');
  link.href = URL.createObjectURL(new Blob([value, '\n'], {type: 'application/octet-stream'}));
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(link.href), 30000);
}

async function readFile(id) {
  const file = $(id).files[0];
  if (!file || file.size > (id === 'invitation' ? 128 : 32768)) throw Error('请选择有效的文件');
  return (await file.text()).trim();
}

const objects = {D: '文献', U: '居民', I: '事项', V: '承诺', H: '条款', C: '讨论', P: '发言', M: '消息'};
const frame = /\0\{([DUIVHCPM]):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15})\}/g;
let inspect;
export function bindObjects(open) { inspect = open; }

export function prose(node, value) {
  node.replaceChildren();
  let start = 0;
  for (const match of value.matchAll(frame)) {
    const [raw, kind, source, guild, id] = match;
    const badge = text(inspect ? 'button' : 'span', `${objects[kind]} · ${id}`, 'objectRef');
    badge.title = raw.slice(1);
    if (inspect) {
      badge.type = 'button';
      badge.onclick = () => inspect(kind, source, guild, id, badge);
    }
    node.append(value.slice(start, match.index), badge);
    start = match.index + raw.length;
  }
  node.append(value.slice(start));
}
function text(tag, value, className = '') {
  const node = document.createElement(tag);
  node.className = className;
  if (typeof value === 'string' && value.includes('\0') && ['pre','p','div','code','small','span'].includes(tag)) prose(node, value);
  else node.textContent = value;
  return node;
}

export function avatar(id, name = id) {
  const tone = parseInt(id.slice(-4), 16) % 6;
  const face = text('span', '', `avatar tone${tone}`);
  face.dataset.initial = name === id ? id.slice(-2) : [...name.trim()][0] ?? '';
  face.setAttribute('aria-hidden', 'true');
  return face;
}

function accessLabel(mode, declinedAt) {
  return declinedAt ? '优先期已提前结束' : access[mode];
}

function taskLabels({tags, language}) {
  return [...(tags || []).map(tag => `#\u2068${tag}\u2069`), language].filter(Boolean).join(' · ');
}
