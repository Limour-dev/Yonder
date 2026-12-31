// Shared formatting and DOM helpers. No account or navigation state.
export {$, text, money, change, hex, download, readFile};

const hex = bytes => Array.from(bytes, n => n.toString(16).padStart(2, '0')).join('');
const money = n => `${n.toLocaleString('zh-CN')} G`;
const change = n => (n > 0 ? '+' : '') + money(n);
const $ = id => document.getElementById(id);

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

export const objects = {D: '文献', U: '居民', I: '事项', V: '承诺', H: '条款', M: '消息', K: '关系', A: '声明', Q: '问题', Z: '自由标记', z: '唯一物标记'};
const frame = /\0\{([DUIVHCPMKAQZz]):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15}):([0-7][0-9a-f]{15})(?::([^{}:\0]+))?\}/g;
let inspect;
export function bindObjects(open) { inspect = open; }

// Escape literal brackets before turning the original's frames into editable addresses.
export function editable(value) {
  return value.replace(/[⟬⟭]/g, '$&$&').replace(frame, (raw, kind) =>
    objects[kind] ? `⟬${raw.slice(2, -1)}⟭` : raw.slice(1));
}

export function position(kind, part) {
  if (!part) return '';
  if (kind === 'Q') return ` · ${part}`;
  if (/^L/.test(part)) return ` · 第 ${part.slice(1)} 行`;
  if (/^I/.test(part)) return ` · 第 ${part.slice(1)} 项`;
  return ` · 第 ${part} 段`;
}

export function prose(node, value, attachments = []) {
  if (value?.faded) value = '〔原文已消逝〕';
  const live = new Set(attachments.filter(obj => !obj.taken).map(obj => obj.mark));
  node.replaceChildren();
  let start = 0;
  for (const match of value.matchAll(frame)) {
    const [raw, kind, source, guild, id, paragraph] = match;
    const place = position(kind, paragraph);
    const open = inspect && objects[kind];
    const label = kind === 'z' && live.delete(raw.slice(2, -1)) ? '随信唯一物' : objects[kind] ?? '存档';
    const badge = text(open ? 'button' : 'span', `${label} · ${id}${place}`, 'objectRef');
    badge.title = editable(raw);
    if (open) {
      badge.type = 'button';
      badge.onclick = () => inspect(kind, source, guild, id, badge, paragraph);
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
  else node.textContent = value?.faded ? '〔原文已消逝〕' : value;
  return node;
}

export function avatar(id, name = id) {
  const tone = parseInt(id.slice(-4), 16) % 6;
  const face = text('span', '', `avatar tone${tone}`);
  face.dataset.initial = name === id ? id.slice(-2) : [...name.trim()][0] ?? '';
  face.setAttribute('aria-hidden', 'true');
  return face;
}
