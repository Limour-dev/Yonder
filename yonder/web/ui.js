// Shared formatting and DOM helpers. No account or navigation state.
export {$, text, money, change, states, workStates, offerStates, accessLabel, taskLabels,
  parseLabels, fillFilters, hex, download, readFile};

const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
const money = n => `${n.toLocaleString('zh-CN')} G`;
const change = n => (n > 0 ? '+' : '') + money(n);
const access = {target_only: '仅指定成员', priority_then_open: '优先期后开放', open_except: '设有排除名单'};
const $ = id => document.getElementById(id);
const states = {open: '待接单', working: '进行中', submitted: '待验收', disputed: '异议中', completed: '已结算', cancelled: '已撤单'};
const workStates = {open: states.open, working: states.working, pending_timeout: '已到期，待结算', submitted: states.submitted,
  disputed: states.disputed, accepted: '手动验收', claimed: '无异议领款 · 已付款', settled: '双方和解', arbitrated: '仲裁结案', fallback: '到期兜底', cancelled: states.cancelled,
  abandoned: '主动放弃', timed_out: '已超时'};
const offerStates = {incoming: '对方已提案，待回应', outgoing: '我已提案，等待对方回应', no_offer: '暂无和解方案'};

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
