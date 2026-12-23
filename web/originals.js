import {ID_PATTERN, ORIGINAL_FIELDS, PATHS} from './api-generated.js';

// Repeat only the caller's query, never a path or operation supplied by a response.
export async function complete(read, action, query) {
  const page = await read(action, query);
  const download = 'download-' + action;
  async function fill(item) {
    for (const [field, child] of Object.entries(item)) {
      if (!child || typeof child !== 'object') continue;
      if (!Object.hasOwn(child, 'source') || !Object.hasOwn(child, 'size') || Object.keys(child).length !== 2) {
        if (!await fill(child)) return false;
        continue;
      }
      const {source, size} = child;
      if (!Object.hasOwn(PATHS, download) || typeof source !== 'string' || !Number.isSafeInteger(size) || size < 0)
        throw Error('原文引用无效');
      const bytes = await read(download, {query, source});
      if (!bytes) return false;
      if (bytes.byteLength !== size) throw Error('原文不完整，请重新读取');
      item[field] = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true}).decode(bytes);
    }
    return true;
  }
  return page && await fill(page) ? page : null;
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
