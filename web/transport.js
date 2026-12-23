// Transport owns the challenge, read session and structured frames, not the signing key.
import {b64, encode} from './identity.js';

async function authorize(sign, action, data, key, signal) {
  const response = await fetch('/v1/challenge', {method: 'POST', mode: 'same-origin', redirect: 'error',
    credentials: 'omit', headers: {'Content-Type': 'application/json'}, body: '{}', signal});
  if (!response.ok) throw Error('无法获取登录挑战，请稍后重试');
  const {challenge} = await response.json();
  signal.throwIfAborted();
  if (typeof challenge !== 'string' || !/^[a-f0-9]{64}$/.test(challenge)) throw Error('无效登录挑战');
  return sign(challenge, action, data, key);
}

function post(action, data, authorization, key, signal, keepalive = false) {
  const headers = {'Content-Type': 'application/json', Authorization: authorization};
  if (key) headers['Idempotency-Key'] = key;
  return fetch(`/v1/${action}`, {method: 'POST', mode: 'same-origin', redirect: 'error',
    credentials: 'omit', headers, body: JSON.stringify(data), signal, keepalive});
}

// Credentials belong to this loaded identity only, never to a page preview or a receipt.
export function memberSession(sign) {
  let token, expires = 0, acquiring = false;
  async function frame(action, data, key, signal) {
    if (!key && token && performance.now() < expires) {
      const used = token;
      const response = await post(action, data, `Bearer ${used}`, key, signal);
      const result = await response.json();
      signal.throwIfAborted();
      if (response.status !== 401 || result.error !== 'invalid_token') return {response, result};
      // Server restart or eviction: only this read may make one signed recovery attempt.
      if (token === used) token = null;
    }
    // Parallel reads can sign independently, but only one asks for a new session.
    const start = performance.now();
    const issue = !key && !acquiring && (!token || start >= expires);
    if (issue) acquiring = true;
    try {
      const input = issue ? {...data, read_session: true} : data;
      const proof = await authorize(sign, action, input, key, signal);
      const response = await post(action, input, proof, key, signal);
      const {access_token, expires_in, ...result} = await response.json();
      signal.throwIfAborted();
      if (issue && response.ok && access_token) {
        token = access_token;
        expires = start + expires_in * 1000;
      }
      return {response, result};
    } finally {
      if (issue) acquiring = false;
    }
  }
  async function request(action, data, key, signal) {
    const digest = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      byte => byte.toString(16).padStart(2, '0')).join('');
    async function send(query) {
      const bytes = encode(query);
      if (bytes.length <= 65536 - 32) return frame(action, query, key, signal);
      const sha256 = await digest(bytes);
      let offset = 0;
      while (true) {
        const part = b64(bytes.subarray(offset, offset + 45 * 1024));
        const packet = {packet: {sha256, bytes: bytes.length, offset, part}};
        if (action === 'join') packet.invite = query.invite;
        let reply = await frame(action, packet, key, signal);
        if (reply.response.status === 429) {
          await new Promise(resolve => setTimeout(resolve, 250));
          reply = await frame(action, packet, key, signal);
        }
        if (!reply.response.ok || !('packet_offset' in reply.result)) return reply;
        const next = reply.result.packet_offset;
        if (!Number.isInteger(next) || next <= offset || next >= bytes.length) throw Error('发送中断');
        offset = next;
      }
    }
    let reply = await send(data);
    if (!reply.response.ok || !reply.result.reply_part) return reply;
    const {inline, fields, sha256, size} = reply.result;
    const parts = [];
    let offset = 0;
    while (true) {
      if (reply.result.size !== size || reply.result.offset !== offset || reply.result.sha256 !== sha256 || !reply.result.reply_part)
        throw Error('资料变动，请重新读取');
      const part = Uint8Array.from(atob(reply.result.reply_part), c => c.charCodeAt(0));
      parts.push(part);
      offset += part.length;
      if (offset >= size) break;
      reply = await send({...data, reply_cursor: {fields, sha256, offset}});
      if (!reply.response.ok) return reply;
    }
    const bytes = await new Blob(parts).arrayBuffer();
    if (offset !== size || await digest(bytes) !== sha256) throw Error('资料不完整');
    return {response: reply.response, result: {...inline, ...JSON.parse(new TextDecoder().decode(bytes))}};
  }
  function close() {
    if (token) post('end-session', {}, `Bearer ${token}`, undefined, undefined, true).catch(() => {});
    token = null;
  }
  return {request, close};
}
