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
    return pair;
  } catch {
    throw Error('请核对 member.key、口令和公会网址。加密 RPC 身份请使用 CLI。');
  }
}

export async function authorize(pair, action, data, key, signal) {
  const response = await fetch('/v1/challenge', {method: 'POST', mode: 'same-origin', redirect: 'error',
    credentials: 'omit', headers: {'Content-Type': 'application/json'}, body: '{}', signal});
  if (!response.ok) throw Error('无法获取登录挑战，请稍后重试');
  const {challenge} = await response.json();
  signal.throwIfAborted();
  if (typeof challenge !== 'string' || !/^[a-f0-9]{64}$/.test(challenge)) throw Error('无效登录挑战');
  const message = encode(['yonder:request:v1', challenge, action, key || '', data]);
  return `Yonder1 ${challenge} ${b64(pair.publicKey)} ${b64(ml_dsa65.sign(message, pair.secretKey))}`;
}
