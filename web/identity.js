import {ml_dsa65} from './mldsa.js';

const utf8 = new TextEncoder();
const random = n => crypto.getRandomValues(new Uint8Array(n));
const b64 = bytes => btoa(String.fromCharCode(...bytes));
function unpack(text, size) {
  const raw = Uint8Array.from(atob(text), c => c.charCodeAt(0));
  if ((size && raw.length !== size) || b64(raw) !== text) throw Error('invalid encoding');
  return raw;
}

// Wire objects have ASCII field names and integer quantities. Match common.encode.
function encode(value) {
  return utf8.encode(JSON.stringify(value, (_, v) => {
    if (!v || typeof v !== 'object' || Array.isArray(v)) return v;
    return Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]]));
  }));
}

async function crypt(mode, passphrase, salt, iv, input) {
  const base = await crypto.subtle.importKey('raw', utf8.encode(passphrase), 'PBKDF2', false, ['deriveKey']);
  const key = await crypto.subtle.deriveKey({name: 'PBKDF2', hash: 'SHA-256', iterations: 600000, salt},
    base, {name: 'AES-GCM', length: 256}, false, [mode]);
  const additionalData = utf8.encode('yonder-member:locked:v1');
  return new Uint8Array(await crypto.subtle[mode]({name: 'AES-GCM', iv, additionalData}, key, input));
}

const binding = doc => encode(['yonder:member:v1', doc.encryption.private_key, doc.extensions?.connection ?? {}]);

export async function createMember(passphrase) {
  const seed = random(32);
  const connection = location.protocol === 'https:' ? {origin: location.origin} : {port: Number(location.port || 80)};
  const doc = {format: 'yonder-member', version: 1,
    identity: {algorithm: 'ML-DSA-65', private_key: b64(seed)},
    encryption: {algorithm: 'ML-KEM-768', private_key: b64(random(64))},
    extensions: {connection}};
  doc.binding = b64(ml_dsa65.sign(binding(doc), ml_dsa65.keygen(seed).secretKey));
  if (!passphrase) return JSON.stringify(doc);
  const salt = random(16), nonce = random(12);
  const ciphertext = await crypt('encrypt', passphrase, salt, nonce, encode(doc));
  return JSON.stringify({format: 'yonder-member-locked', version: 1,
    salt: b64(salt), nonce: b64(nonce), ciphertext: b64(ciphertext)});
}

export async function loadMember(text, passphrase) {
  try {
    let doc = JSON.parse(text);
    if (doc.format === 'yonder-member-locked' && doc.version === 1) {
      const raw = await crypt('decrypt', passphrase, unpack(doc.salt, 16), unpack(doc.nonce, 12), unpack(doc.ciphertext));
      doc = JSON.parse(new TextDecoder('utf-8', {fatal: true}).decode(raw));
    }
    if (doc.format !== 'yonder-member' || doc.version !== 1 || doc.identity.algorithm !== 'ML-DSA-65' ||
        doc.encryption.algorithm !== 'ML-KEM-768') throw Error('format');
    unpack(doc.encryption.private_key, 64);
    const pair = ml_dsa65.keygen(unpack(doc.identity.private_key, 32));
    if (!ml_dsa65.verify(unpack(doc.binding, 3309), binding(doc), pair.publicKey)) throw Error('binding');
    const config = doc.extensions?.connection ?? {};
    if (config.node_public_key || (config.origin && config.origin !== location.origin)) throw Error('origin');
    return memberSession(pair);
  } catch {
    throw Error('请核对 member.key、口令和公会网址。加密 RPC 身份请使用 CLI。');
  }
}

async function authorize(pair, action, data, key, signal) {
  const response = await fetch('/v1/challenge', {method: 'POST', mode: 'same-origin', redirect: 'error',
    credentials: 'omit', headers: {'Content-Type': 'application/json'}, body: '{}', signal});
  if (!response.ok) throw Error('无法获取登录挑战，请稍后重试');
  const {challenge} = await response.json();
  signal.throwIfAborted();
  if (typeof challenge !== 'string' || !/^[a-f0-9]{64}$/.test(challenge)) throw Error('无效登录挑战');
  const message = encode(['yonder:request:v1', challenge, action, key || '', data]);
  return `Yonder1 ${challenge} ${b64(pair.publicKey)} ${b64(ml_dsa65.sign(message, pair.secretKey))}`;
}

function post(action, data, authorization, key, signal, keepalive = false) {
  const headers = {'Content-Type': 'application/json', Authorization: authorization};
  if (key) headers['Idempotency-Key'] = key;
  return fetch(`/v1/${action}`, {method: 'POST', mode: 'same-origin', redirect: 'error',
    credentials: 'omit', headers, body: JSON.stringify(data), signal, keepalive});
}

// Credentials belong to this loaded identity only, never to a page preview or a receipt.
function memberSession(pair) {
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
      const proof = await authorize(pair, action, input, key, signal);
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
      if (reply.result.offset !== offset || reply.result.sha256 !== sha256 || !reply.result.reply_part)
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
