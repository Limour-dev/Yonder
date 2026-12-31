// Transport owns the challenge and read session, not the signing key.
import {AUTH_HEADER, CHALLENGE_PATTERN, KEY_HEADER, PATHS,
        READ_ACTIONS, SESSION_TTL, TOKEN_PATTERN, WRITE_ACTIONS} from './api-generated.js';

async function authorize(origin, sign, action, data, key, signal) {
  const response = await post(origin, 'challenge', {}, undefined, undefined, signal);
  if (!response.ok) throw Error('无法获取登录挑战，请稍后重试');
  const {challenge} = await response.json();
  signal.throwIfAborted();
  if (typeof challenge !== 'string' || !new RegExp(CHALLENGE_PATTERN).test(challenge)) throw Error('无效登录挑战');
  return sign(challenge, action, data, key);
}

function post(origin, action, data, authorization, key, signal, keepalive = false, upload) {
  const headers = {};
  if (authorization) headers[AUTH_HEADER] = authorization;
  if (key) headers[KEY_HEADER] = key;
  let body;
  if (upload) {
    body = new FormData();
    body.append('metadata', new Blob([JSON.stringify(data)], {type: 'application/json'}));
    body.append('original', upload);
  } else {
    headers['Content-Type'] = 'application/json';
    body = JSON.stringify(data);
  }
  return fetch(origin + PATHS[action], {method: upload ? 'PUT' : 'POST', mode: 'cors', redirect: 'error',
    credentials: 'omit', referrerPolicy: 'no-referrer', headers, body, signal, keepalive});
}

async function original(response, signal) {
  if (response.headers.get('Content-Type')?.split(';')[0] !== 'text/plain') throw Error('原文格式无效');
  const decoder = new TextDecoder('utf-8', {fatal: true, ignoreBOM: true});
  const parts = [];
  let size = 0;
  for await (const chunk of response.body) {
    signal.throwIfAborted();
    size += chunk.byteLength;
    parts.push(decoder.decode(chunk, {stream: true}));
  }
  signal.throwIfAborted();
  parts.push(decoder.decode());
  return {response, result: {size, text: parts.join('')}};
}

// Individual postings fit in a Number; the sum of a lifetime's claims need not.
async function reply(response) {
  return JSON.parse(await response.text(), (key, value, context) => {
    if (key.endsWith('_g') && typeof value === 'number' && !Number.isSafeInteger(value)) {
      if (!context?.source) throw Error('浏览器无法准确显示这笔余额，请使用新版浏览器或命令行。');
      return BigInt(context.source);
    }
    return value;
  });
}

// Credentials belong to this loaded identity only, never to a page preview or a receipt.
export function memberSession({origin, sign}) {
  let token, expires = 0, acquiring = false;
  async function request(action, data, key, signal, upload) {
    const download = action.startsWith('download-') && Object.hasOwn(PATHS, action);
    const note = ['say', 'quiet', 'hear', 'heard', 'presence'].includes(action) && !key;
    if (!note && !(key ? WRITE_ACTIONS : READ_ACTIONS).includes(action) && !(download && !key)) throw Error('无效操作');
    if (!note && !key && token && performance.now() < expires) {
      const used = token;
      const response = await post(origin, action, data, `Bearer ${used}`, key, signal);
      if (download && response.ok) return original(response, signal);
      const result = await reply(response);
      signal.throwIfAborted();
      if (response.status !== 401 || result.error !== 'invalid_token') return {response, result};
      // Server restart or eviction: only this read may make one signed recovery attempt.
      if (token === used) token = null;
    }
    // Parallel reads can sign independently, but only one asks for a new session.
    const start = performance.now();
    const acquireSession = !note && !key && !download && !acquiring && (!token || start >= expires);
    if (acquireSession) acquiring = true;
    try {
      const input = acquireSession ? {...data, read_session: true} : data;
      const operation = upload ? 'upload-' + action : action;
      const proof = await authorize(origin, sign, operation, input, key, signal);
      const response = await post(origin, operation, input, proof, key, signal, false, upload);
      if (download && response.ok) return original(response, signal);
      const {access_token, expires_in, ...result} = await reply(response);
      signal.throwIfAborted();
      if (acquireSession && response.ok && typeof access_token === 'string' && new RegExp(TOKEN_PATTERN).test(access_token)
          && Number.isInteger(expires_in) && expires_in > 0 && expires_in <= SESSION_TTL) {
        token = access_token;
        expires = start + expires_in * 1000;
      }
      return {response, result};
    } finally {
      if (acquireSession) acquiring = false;
    }
  }
  function close() {
    if (token) post(origin, 'end-session', {}, `Bearer ${token}`, undefined, undefined, true).catch(() => {});
    token = null;
  }
  return {origin, request, close};
}
