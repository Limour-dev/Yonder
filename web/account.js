import {$, text, money} from './ui.js';
import {epithet, miniature} from './miniature.js';
import {api, run, sessionOrigin, write} from './runtime.js';
import {HOME, libraryURL} from './guild.js';
import {stopChat} from './live-chat.js';

export {view, renderAccount, refreshAccount, invitation};

const menus = [$('myJobs'), $('personal')];
$('guild').addEventListener('click', event => {
  const button = event.target.closest('button');
  if (!button) return;
  for (const menu of menus) {
    const open = menu === button && menu.getAttribute('aria-expanded') === 'false';
    menu.setAttribute('aria-expanded', String(open));
    $(menu.getAttribute('aria-controls')).hidden = !open;
  }
});

// Only the catalogue and individual articles have public paths. Never serialize
// signed replies, credentials or member search terms into browser history.
let currentPath = location.pathname, currentState = null, lobbyTitle;
export function navigate(path, state = null) {
  lobbyTitle ??= document.title;
  currentPath = path === HOME ? path : libraryURL(path, sessionOrigin());
  if (currentPath !== location.pathname + location.search + location.hash || state !== history.state) history.pushState(state, '', currentPath);
  currentState = state;
  document.title = path === HOME ? lobbyTitle : '图书馆 · Yonder';
}

export function keepLocation() {
  history.pushState(currentState, '', currentPath);
}

function view(id, listing) {
  stopChat();
  if (id !== 'books' && !$('books').hidden) navigate(HOME);
  $('benefits').hidden = id !== 'benefits';
  if (id !== 'benefits') $('benefits').scrollTop = 0;
  $('income').classList.toggle('active', id === 'benefits');
  $('market').hidden = id !== 'market';
  $('freedom').classList.remove('active');
  $('pageStatus').hidden = true;
  for (const section of ['square', 'listing', 'detail', 'community', 'books', 'study', 'bulletin', 'conversations']) $(section).hidden = section !== id;
  $('talk').classList.toggle('active', id === 'conversations' || id === 'community');
  $('library').classList.toggle('active', id === 'books');
  $('hall').classList.toggle('active', id === 'square');
  const jobs = ['promises', 'outstanding', 'review', 'beneficiary', 'publicPromises'];
  const current = id === 'listing' ? listing : null;
  $('myJobs').classList.toggle('active', jobs.includes(current));
  for (const tab of [...jobs, 'invites']) $(tab).classList.toggle('active', current === tab);
  $('ledger').classList.toggle('active', current === 'history');
  $('guild').dispatchEvent(new CustomEvent('view', {detail:id}));
}

async function refreshAccount() {
  const [me, funds] = await Promise.all([api('me', {with_queues: true}), api('wallet')]);
  renderAccount(me, funds);
}

function renderAccount(me, funds) {
  const name = !me.name || me.name === me.member_id ? epithet(me.member_id,'U') : me.name;
  $('name').textContent = name;
  const banner = $('personalLinks').querySelector('.banner');
  banner.querySelector('canvas')?.remove();
  banner.prepend(miniature(me.member_id,'U'));
  $('badge').replaceChildren(miniature(me.member_id,'U'),text('bdi', name),text('strong','✦ '+money(funds.available_g)));
  $('outstanding').textContent = `未结束 ${me.outstanding_promises}（含空间）`;
  $('invite').hidden = $('invites').hidden = false;
  $('available').textContent = money(funds.available_g);
  $('escrow').textContent = money(funds.escrow_g);
}

function invitation({invite_id, state, created_at}, reload) {
  const label = {unused: '未使用', used: '已使用', revoked: '已谢绝'}[state];
  const node = text('div', '', 'panel entry');
  node.append(text('strong', `${label} · ${new Date(created_at).toLocaleString()} 签发`),
    text('small', `邀请 ID ${invite_id}`));
  return node;
}
