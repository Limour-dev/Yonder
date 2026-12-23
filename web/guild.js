// The site is shared. Only an explicit choice changes the tab's join destination.
export const GENESIS = 'https://yonder.limour.top';

export function apiOrigin(value) {
  if (typeof value === 'string' && /^https?:\/\/(?:[a-z0-9.-]+|\[[a-f0-9:]+\])(?::\d{1,5})?\/?$/i.test(value)) {
    const url = new URL(value);
    if (url.port !== '0' && (url.protocol === 'https:' || ['127.0.0.1', 'localhost'].includes(url.hostname))) {
      return url.origin;
    }
  }
  throw Error('请填写公会的 HTTPS 地址，不含路径、账号或查询参数。本机可用 http://127.0.0.1:8787。');
}

export function preferred() {
  return apiOrigin(sessionStorage.getItem('guild-api') ?? GENESIS);
}

export function choose(value) {
  const origin = apiOrigin(value.trim());
  sessionStorage.setItem('guild-api', origin);
  return origin;
}

export function memberOrigin(connection) {
  if (!connection || typeof connection !== 'object' || Array.isArray(connection) || 'node_public_key' in connection) {
    throw Error('unsupported connection');
  }
  if ('origin' in connection && !('port' in connection)) return apiOrigin(connection.origin);
  if ('port' in connection && !('origin' in connection) && Number.isInteger(connection.port)) {
    return apiOrigin(`http://127.0.0.1:${connection.port}`);
  }
  if (!Object.keys(connection).length) return preferred();
  throw Error('invalid connection');
}

// Shared article links identify the guild, never a credential or an API query field.
export function libraryURL(path, origin) {
  return path + '#api=' + encodeURIComponent(origin);
}
