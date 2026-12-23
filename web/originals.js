import {CHUNK_BYTES, ID_PATTERN, MAX_BODY, ORIGINAL_FIELDS} from './api-generated.js';

// References are attached to the destination object. Never expose a partial read.
export async function complete(read, page) {
  async function fill(item) {
    if (!item || typeof item !== 'object') return true;
    const refs = item.original_refs;
    delete item.original_refs;
    for (const child of Object.values(item)) {
      if (child && typeof child === 'object' && !await fill(child)) return false;
    }
    for (const [field, spec] of Object.entries(refs ?? {})) {
      const {ref, size, query} = spec;
      if (!Number.isSafeInteger(size) || size <= 0 || !/^[a-z][a-z-]*$/.test(spec.action) ||
          !Object.hasOwn(spec.query, ref) || !/^[a-z][a-z_]*$/.test(field)) throw Error('原文引用无效');
      const parts = [];
      let offset = 0;
      while (offset < size) {
        const part = await read(spec.action, {...query, body_offset: offset});
        if (!part) return false;
        if (part[ref] !== query[ref] || part.body_offset !== offset || part.body_bytes !== size ||
            typeof part.body_part !== 'string' || !part.body_part) throw Error('原文不完整，请重新读取');
        parts.push(part.body_part);
        offset += new Blob([part.body_part]).size;
      }
      if (offset !== size) throw Error('原文不完整，请重新读取');
      item[field] = parts.join('');
    }
    return true;
  }
  return await fill(page) ? page : null;
}

export function receipt(value) {
  if (typeof value?.event_id !== 'string' || !new RegExp(`^${ID_PATTERN}$`).test(value.event_id) ||
      value.event_id === '0000000000000000') throw Error('未收到有效收据');
  return value;
}

export async function deliver(send, action, data, key, progress) {
  const field = ORIGINAL_FIELDS[action];
  if (typeof data[field] !== 'string' || new Blob([JSON.stringify(data)]).size <= MAX_BODY) {
    return receipt(await send(action, data, key));
  }
  const bytes = new TextEncoder().encode(data[field]);
  const hash = await crypto.subtle.digest('SHA-256', bytes);
  const sha256 = Array.from(new Uint8Array(hash), b => b.toString(16).padStart(2, '0')).join('');
  let offset = 0;
  while (true) {
    const part = btoa(String.fromCharCode(...bytes.subarray(offset, offset + CHUNK_BYTES)));
    const result = await send(action, {...data, [field]: {bytes: bytes.length, sha256, offset, part}}, key);
    if (!Object.hasOwn(result, 'body_offset')) return receipt(result);
    const next = result.body_offset;
    if (!Number.isInteger(next) || next <= offset || next >= bytes.length) throw Error('发送中断');
    offset = next;
    progress(Math.floor(100 * offset / bytes.length));
  }
}
