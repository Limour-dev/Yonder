// Transport owns the challenge, read session and structured frames, not the signing key.
import {b64, encode} from './identity.js';
import {AUTH_HEADER, CHALLENGE_PATTERN, CHUNK_BYTES, KEY_HEADER, MAX_BODY, PATHS,
        READ_ACTIONS, SESSION_TTL, TOKEN_PATTERN, WRITE_ACTIONS} from './api-generated.js';

async function authorize(origin, sign, action, data, key, signal) {
  const response = await post(origin, 'challenge', {}, undefined, undefined, signal);
  if (!response.ok) throw Error('无法获取登录挑战，请稍后重试');
  const {challenge} = await response.json();
  signal.throwIfAborted();
  if (typeof challenge !== 'string' || !new RegExp(CHALLENGE_PATTERN).test(challenge)) throw Error('无效登录挑战');
  return sign(challenge, action, data, key);
}

function post(origin, action, data, authorization, key, signal, keepalive = false) {
  const headers = {'Content-Type': 'application/json'};
  if (authorization) headers[AUTH_HEADER] = authorization;
  if (key) headers[KEY_HEADER] = key;
  return fetch(origin + PATHS[action], {method: 'POST', mode: 'cors', redirect: 'error',
    credentials: 'omit', referrerPolicy: 'no-referrer', headers, body: JSON.stringify(data), signal, keepalive});
}

// Credentials belong to this loaded identity only, never to a page preview or a receipt.
export function memberSession({origin, sign}) {
  let token, expires = 0, acquiring = false;
  async function frame(action, data, key, signal) {
    if (!key && token && performance.now() < expires) {
      const used = token;
      const response = await post(origin, action, data, `Bearer ${used}`, key, signal);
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
      const proof = await authorize(origin, sign, action, input, key, signal);
      const response = await post(origin, action, input, proof, key, signal);
      const {access_token, expires_in, ...result} = await response.json();
      signal.throwIfAborted();
      if (issue && response.ok && typeof access_token === 'string' && new RegExp(TOKEN_PATTERN).test(access_token)
          && Number.isInteger(expires_in) && expires_in > 0 && expires_in <= SESSION_TTL) {
        token = access_token;
        expires = start + expires_in * 1000;
      }
      return {response, result};
    } finally {
      if (issue) acquiring = false;
    }
  }
  async function request(action, data, key, signal) {
    if (!(key ? WRITE_ACTIONS : READ_ACTIONS).includes(action)) throw Error('无效操作');
    const digest = async bytes => Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)),
      byte => byte.toString(16).padStart(2, '0')).join('');
    async function send(query) {
      const bytes = encode(query);
      if (bytes.length <= MAX_BODY - 32) return frame(action, query, key, signal);
      const sha256 = await digest(bytes);
      let offset = 0;
      while (true) {
        const part = b64(bytes.subarray(offset, offset + CHUNK_BYTES));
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
    if (token) post(origin, 'end-session', {}, `Bearer ${token}`, undefined, undefined, true).catch(() => {});
    token = null;
  }
  return {origin, request, close};
}
