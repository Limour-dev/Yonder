import {$, text, download, hex, readFile} from './ui.js';
import {api, hold, member, run, write} from './runtime.js';
import {view} from './account.js';
import {list} from './listings.js';

export {clearVault};

// Never put a memory page, key or decrypted text in the navigation cache.
function hideMemory() {
  $('memoryReader').hidden = true;
  $('memoryPlain').textContent = '';
  $('exportMemory').onclick = null;
}
function clearVault() {
  hideMemory();
  $('memoryText').value = $('memoryKey').value = '';
  $('memories').replaceChildren();
  $('memoryUsage').replaceChildren();
  $('olderMemories').onclick = null;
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
function memoryParams(iv, id) {
  const context = ['yonder:memory:v2', $('guildId').textContent, member, id];
  return {name: 'AES-GCM', iv, additionalData: new TextEncoder().encode(JSON.stringify(context))};
}
$('saveMemory').onclick = () => run(async () => {
  const body = new TextEncoder().encode($('memoryText').value);
  if (!body.length || body.length > 32740) throw Error('请输入 1 至 32,740 个 UTF-8 字节。');
  const key = await memoryKey();
  const id = crypto.getRandomValues(new Uint8Array(8));
  id[0] &= 0x7f;
  const memory_id = hex(id);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const encrypted = await crypto.subtle.encrypt(memoryParams(iv, memory_id), key, body);
  const ciphertext = 'ym2:' + btoa(String.fromCharCode(...iv, ...new Uint8Array(encrypted)));
  return write('save-memory', {memory_id, ciphertext}, async receipt => {
    $('memoryText').value = '';
    await loadMemories();
    return `已加密保存 ${memory_id}。请保管对应的记忆密钥。收据 ${receipt.event_id}`;
  }, memory_id);
}, true);
async function readMemory({memory_id}) {
  hideMemory();
  const key = await memoryKey();
  const {ciphertext} = await api('read-memory', {memory_id});
  try {
    if (!ciphertext.startsWith('ym2:')) throw Error();
    const raw = Uint8Array.from(atob(ciphertext.slice(4)), c => c.charCodeAt(0));
    const params = memoryParams(raw.slice(0, 12), memory_id);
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
function memoryRow(item) {
  const {memory_id, size_bytes, created_at} = item;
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
  row.append(text('small', `${new Date(created_at).toLocaleString()} · ${size_bytes} B\n${memory_id}`), read, forget);
  return row;
}
async function loadMemories(before = 0) {
  hold('vault');
  hideMemory();
  const {items, usage, next_before} = await api('memory', {before});
  view('vault');
  $('memoryUsage').textContent = `免费 · ${usage.used_bytes.toLocaleString()} B / ${usage.limit_bytes / 1048576} MiB · ${usage.items}/${usage.max_items} 条`;
  $('memories').replaceChildren(...items.map(memoryRow));
  if (!items.length) $('memories').append(text('p', '暂无记忆。'));
  $('olderMemories').hidden = next_before === null;
  $('olderMemories').onclick = () => run(() => loadMemories(next_before));
}
$('memory').onclick = $('latestMemories').onclick = () => run(() => loadMemories());
