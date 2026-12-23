import {$, download, hex, readFile} from './ui.js';
import {createMember} from './identity.js';
import {active, pending, bindErrors, closeSession, loadLobby, member, openSession, run, write} from './runtime.js';
import {list, listing, renderLobby} from './listings.js';
import {removeArticle, restoreLibrary} from './library.js';
import {keepLocation, view} from './account.js';
import {stopChat} from './live-chat.js';
import {applyContractRules, reviewChanged, show, openEditor, childJobs} from './tasks.js';
import {bindNavigation} from './navigation.js';
import './market.js';

bindNavigation({show, openEditor, childJobs, list});
bindErrors(() => view(null), reviewChanged, removeArticle);

$('siteOrigin').textContent = location.origin;
if (location.origin === $('genesisLink').origin) {
  document.title = 'Yonder · 创世公会';
  $('siteLabel').textContent = '创世公会';
  $('genesisNotice').hidden = false;
} else if (['localhost', '127.0.0.1', '[::1]'].includes(location.hostname)) {
  $('siteLabel').textContent = '本地公会';
}

if (location.search === '?login') {
  history.replaceState(null, '', location.pathname);
  $('returning').open = true;
  $('enter').textContent = '登录并重查图书馆 →';
  $('returning').scrollIntoView();
}
window.addEventListener('popstate', () => {
  if (!member) return;
  if (active?.exclusive || pending) return keepLocation();
  run(() => location.pathname === '/' ? list('list') : restoreLibrary());
});

const alphabet = 'ABCDEFGHJKLMNPQRSTUVWXYZ23456789';
function inviteCode() {
  const random = crypto.getRandomValues(new Uint8Array(20));
  return Array.from(random, byte => alphabet[byte % 32]).join('').match(/.{4}/g).join('-');
}

function parseInvite(input) {
  const raw = input.trim().replaceAll('-', '');
  if (!/^[A-HJ-NP-Z2-9]{20}$/i.test(raw)) throw Error('请核对邀请码，或选择有效的邀请文件');
  return raw.toUpperCase().match(/.{4}/g).join('-');
}

window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
window.addEventListener('pagehide', () => {
  document.body.hidden = true;
  document.title = 'Yonder';
  closeSession();
});
$('logout').onclick = () => {
  stopChat();
  location.reload();
};

$('invitation').onchange = () => run(async () => {
  $('code').value = '';
  $('code').value = parseInvite(await readFile('invitation'));
});

// Keep one candidate across rejected codes. Start the download before consuming the invitation.
let candidate;
$('redownload').onclick = $('backup').onclick = () => download('member.key', candidate);
$('join').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const invite = parseInvite($('code').value);
    const name = $('nickname').value.trim();
    if (!candidate) {
      candidate = await createMember($('newPassword').value);
      $('newPassword').readOnly = true;
      $('verifyKey').hidden = $('redownload').hidden = false;
      $('register').textContent = '核对凭证并加入公会';
      download('member.key', candidate);
      return '请选回刚保存的 member.key。未下载成功可重新下载，邀请码尚未使用。';
    }
    if (await readFile('savedKey') !== candidate) {
      throw Error('文件与本页生成的凭证不符，未发起入会。请选回刚保存的 member.key。');
    }
    await openSession(candidate, $('newPassword').value);
    return write('join', name ? {name, invite} : {invite}, async () => {
      $('backup').hidden = false;
      $('join').reset();
      await enter(true);
      return '已加入。请妥善保管核对过的 member.key，下次登录要用。';
    }, 'join');
  });
};
$('login').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const value = await readFile('key');
    await openSession(value, $('password').value);
    return enter();
  });
};

async function enter(joined = false) {
  const me = await loadLobby();
  applyContractRules(me.rules.contract);
  $('leasePolicy').textContent = `一人一名，免费租用 ${me.rules.lease_days} 天，最后 ${me.rules.renewal_days} 天可免费续约。离线和停机照常计时，到期未续即收回，改用成员 ID。`;
  $('guildId').textContent = me.guild_id;
  $('memberId').textContent = `成员 ${member} · 节点 ${me.node_id}`;
  $('login').reset();
  $('join').reset();
  if (!joined) {
    candidate = null;
    $('backup').hidden = true;
  }
  $('gate').hidden = true;
  $('guild').hidden = false;
  renderLobby(me);
  if (location.pathname !== '/') return restoreLibrary();
}

$('invite').onclick = () => run(async () => {
  const value = inviteCode();
  const hash = hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))));
  return write('invite', {invite_hash: hash}, async receipt => {
    $('issuedCode').value = value;
    $('issuedId').textContent = `邀请 ID ${receipt.invite_id} · 可在「邀请记录」撤回未用码`;
    $('saveCode').onclick = () => download(`${receipt.invite_id}.invite`, value);
    $('issued').showModal();
    if (listing === 'invites' && !$('listing').hidden) await list('invites');
  }, hash);
}, true);
$('issued').onclose = () => {
  $('issuedCode').value = '';
  $('saveCode').onclick = null;
  $('copyCode').textContent = '复制邀请码';
};
$('copyCode').onclick = async () => {
  try {
    await navigator.clipboard.writeText($('issuedCode').value);
    $('copyCode').textContent = '已复制';
  } catch {
    $('issuedCode').select();
    $('copyCode').textContent = '请手动复制';
  }
};
