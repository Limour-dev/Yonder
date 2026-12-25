import {ID_PATTERN, ORIGINAL_FIELDS, PATHS} from './api-generated.js';

// The queue belongs to one authorized read. No cache survives a new query or identity.
export async function parallel(items, visit) {
  const queue = items.values();
  async function worker() {
    for (const item of queue) await visit(item);
  }
  await Promise.all(Array.from({length: Math.min(4, items.length)}, worker));
}

// Only full readers call this, on the part of the result they will actually display.
export async function expand(read, action, query, page) {
  if (!page) return page;
  const download = 'download-' + action;
  const requests = new Map();
  function collect(item) {
    for (const [field, child] of Object.entries(item)) {
      if (!child || typeof child !== 'object') continue;
      if (!Object.hasOwn(child, 'source') || !Object.hasOwn(child, 'size')) {
        collect(child);
        continue;
      }
      const {source, size} = child;
      if (!Object.hasOwn(PATHS, download) || typeof source !== 'string' || !Number.isSafeInteger(size) || size < 0)
        throw Error('原文引用无效');
      const letter = child.owner === 'message';
      if (Object.hasOwn(child, 'owner') && (!letter || field !== 'body' || !new RegExp(`^${ID_PATTERN}$`).test(item.message_id)))
        throw Error('原件归属无效');
      if (!requests.has(source)) requests.set(source, {source, size, targets: [], message: letter && item.message_id});
      const request = requests.get(source);
      if (request.size !== size) throw Error('原文长度不一致');
      request.targets.push({item, field});
    }
  }
  collect(page);
  await parallel([...requests.values()], async request => {
    const result = request.message && action !== 'message'
      ? await read('download-message', {query: {message_id: request.message}, source: request.source})
      : await read(download, {query, source: request.source});
    if (result?.size !== request.size || typeof result.text !== 'string') throw Error('原文不完整，请重新读取');
    request.text = result.text;
  });
  for (const {targets, text} of requests.values()) {
    for (const {item, field} of targets) item[field] = text;
  }
  return page;
}

export function receipt(value) {
  if (typeof value?.event_id !== 'string' || !new RegExp(`^${ID_PATTERN}$`).test(value.event_id) ||
      value.event_id === '0000000000000000') throw Error('未收到有效收据');
  return value;
}

export async function deliver(send, action, data, key) {
  const field = ORIGINAL_FIELDS[action];
  if (typeof data[field] !== 'string') return receipt(await send(action, data, key));
  const original = new Blob([data[field]], {type: 'text/plain'});
  if (original.size > 65536) {
    const hash = await crypto.subtle.digest('SHA-256', await original.arrayBuffer());
    const digest = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
    const metadata = {...data, [field]: digest};
    return receipt(await send(action, metadata, key, original));
  }
  return receipt(await send(action, data, key));
}
