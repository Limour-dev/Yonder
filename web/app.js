import {$, download, hex, readFile} from './ui.js';
import {createMember} from './identity.js';
import {GENESIS, LIBRARY, articlePath, choose, libraryURL, preferred} from './guild.js';
import {ID_PATTERN, INVITE_ALPHABET, INVITE_PATTERN, MAX_G} from './api-generated.js';
import {active, api, pending, bindErrors, closeSession, loadLobby, member, openSession, run, write} from './runtime.js';
import {list, listing, renderLobby} from './listings.js';
import {removeArticle, restoreLibrary} from './library.js';
import {keepLocation, view} from './account.js';
import {stopChat} from './live-chat.js';
import {enterHall, leaveHall} from './presence.js';
import {bindNavigation} from './navigation.js';
import {showProfile} from './chat.js';
import {inspect} from './explore.js';
import './market.js';

for (const input of document.querySelectorAll('input[data-id]')) input.pattern = ID_PATTERN;
for (const input of document.querySelectorAll('input[data-amount]')) input.max = MAX_G;
bindNavigation({list, showProfile});
bindErrors(() => view(null), removeArticle);

function displayGuild(origin) {
  const genesis = origin === GENESIS;
  $('siteLabel').textContent = genesis ? '创世公会' : origin;
  document.title = 'Yonder · ' + $('siteLabel').textContent;
  $('genesisNotice').hidden = !genesis;
}

function selectGuild(origin) {
  $('apiOrigin').value = $('siteOrigin').textContent = origin;
  $('guestLibrary').href = libraryURL(LIBRARY, origin);
  displayGuild(origin);
}
selectGuild(preferred());
$('connection').onsubmit = event => {
  event.preventDefault();
  run(() => selectGuild(choose($('apiOrigin').value)));
};
$('resetApi').onclick = () => run(() => selectGuild(choose(GENESIS)));

const login = new URLSearchParams(location.search).get('login');
if (login === 'library' || (login && new RegExp(`^${ID_PATTERN}$`).test(login))) {
  history.replaceState(null, '', login === 'library' ? LIBRARY : articlePath(login));
  $('enter').textContent = '登录并重查图书馆 →';
  $('login').scrollIntoView();
}
window.addEventListener('popstate', () => {
  if (!member) return;
  if (active?.exclusive || pending) return keepLocation();
  run(() => location.pathname === LIBRARY ? restoreLibrary() : list('issues'));
});

function inviteCode() {
  const random = crypto.getRandomValues(new Uint8Array(20));
  return Array.from(random, byte => INVITE_ALPHABET[byte % INVITE_ALPHABET.length]).join('').match(/.{4}/g).join('-');
}

function parseInvite(input) {
  const raw = input.trim().replaceAll('-', '').toUpperCase();
  const code = raw.replace(/(.{4})(?=.)/g, '$1-');
  if (!new RegExp(`^${INVITE_PATTERN}$`).test(code)) throw Error('请核对邀请码，或选择有效的邀请文件');
  return code;
}

window.addEventListener('pageshow', event => { if (event.persisted) location.reload(); });
window.addEventListener('pagehide', () => {
  document.body.hidden = true;
  document.title = 'Yonder';
  closeSession();
});
$('logout').onclick = async () => {
  document.body.hidden = true;
  stopChat();
  await leaveHall();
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
      const origin = preferred();
      if ($('apiOrigin').value !== origin) throw Error('请先切换到要加入的公会');
      candidate = await createMember($('newPassword').value, origin);
      $('connection').inert = true;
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
      await enter(true);
      return '已加入。请妥善保管核对过的 member.key，下次登录要用。';
    }, 'join');
  });
};
$('login').onsubmit = event => {
  event.preventDefault();
  run(async () => {
    const button = $('enter');
    const label = button.textContent;
    button.disabled = true;
    button.textContent = '正在登录…';
    try {
      const value = await readFile('key');
      // Give the spinner a chance to paint before signing, but don't depend on a frame.
      if (!document.hidden) await new Promise(resolve => {
        const frame = requestAnimationFrame(() => {
          clearTimeout(timeout);
          setTimeout(resolve, 0);
        });
        const timeout = setTimeout(() => {
          cancelAnimationFrame(frame);
          resolve();
        }, 100);
      });
      const origin = await openSession(value, $('password').value);
      await enter();
      displayGuild(origin);
    } finally {
      button.textContent = label;
      button.disabled = false;
    }
  });
};

async function enter(joined = false) {
  const online = $(joined ? 'joinOnline' : 'loginOnline').checked;
  if (joined) $('join').reset();
  const me = await loadLobby(inspect);
  $('leasePolicy').textContent = `一人一名，免费租用 ${me.rules.lease_days} 天，最后 ${me.rules.renewal_days} 天可免费续约。离线和停机照常计时，到期未续即收回，改用成员 ID。`;
  $('guildId').textContent = me.guild_id;
  $('memberId').textContent = `成员 ${member} · 节点 ${me.node_id}`;
  $('login').reset();
  if (!joined) {
    $('join').reset();
    candidate = null;
    $('backup').hidden = true;
  }
  $('gate').hidden = true;
  $('guild').hidden = false;
  renderLobby(me);
  enterHall(me.guild_id, online);
  if (location.pathname === LIBRARY) return restoreLibrary();
}

$('invite').onclick = () => run(async () => {
  const {invite_g, create_g} = await api('ubi');
  const newLetter = invite_g + create_g;
  const object = prompt(`留空创造新邀请信（${newLetter} G），或输入要寄存的随身物完整 ID（${invite_g} G）。若寄存公印，基金支配权也将交给来人。`);
  if (object === null) return;
  const seal = prompt('留空用钱包，或输入随身公印完整 ID 从公共基金支付。');
  if (seal === null) return;
  const destination = prompt('来人在哪里落脚？留空为大厅，输入空间完整 ID 直达该处，输入 - 则不授予任何进入资格。');
  if (destination === null) return;
  let ticket = false;
  if (object && destination !== '-') {
    const choice = prompt('留空授予本人永久资格；输入 1 仅凭所寄物件已有的可重复资格进入。');
    if (choice === null) return;
    if (choice !== '' && choice !== '1') return '请留空或输入 1，尚未寄出。';
    ticket = choice === '1';
  }
  const arrival = destination === '-' ? '不另授进入资格' :
    `${ticket ? '凭物进入' : '授予本人永久资格并进入'} ${destination || '大厅'}`;
  if (!confirm(`${object ? '寄存 ' + object + ' 及其权利' : '创造邀请信'}，${arrival}，从${seal ? '公印 ' + seal : '钱包'}消耗 ${object ? invite_g : newLetter} G？撤回不退费。`)) return;
  const value = inviteCode();
  const hash = hex(new Uint8Array(await crypto.subtle.digest('SHA-256', new TextEncoder().encode(value))));
  const data = {invite_hash: hash, ...(seal ? {seal_id: seal} : {}), ...(object ? {object_id: object} : {})};
  if (destination === '-') data.outside = true;
  else if (destination) data.space_id = destination;
  if (ticket) data.ticket = true;
  return write('invite', data, async receipt => {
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
