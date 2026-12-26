import {$, text, money} from './ui.js';
import {api, run, sessionOrigin, write} from './runtime.js';
import {HOME, libraryURL} from './guild.js';
import {stopChat} from './live-chat.js';
import {list} from './navigation.js';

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
  $('income').classList.toggle('active', id === 'benefits');
  $('market').hidden = id !== 'market';
  $('reports').classList.remove('active');
  $('pageStatus').hidden = $('detailPreview').hidden = true;
  for (const section of ['editor', 'listing', 'detail', 'community', 'books', 'conversations']) $(section).hidden = section !== id;
  $('square').hidden = id !== 'listing' || listing !== 'issues';
  $('talk').classList.toggle('active', id === 'conversations' || id === 'community');
  $('library').classList.toggle('active', id === 'books');
  $('board').classList.toggle('active', id === 'listing' && listing === 'issues');
  const jobs = ['promises', 'outstanding', 'review', 'beneficiary', 'publicPromises', 'clauses', 'closed'];
  const current = id === 'listing' ? listing : null;
  $('myJobs').classList.toggle('active', jobs.includes(current));
  for (const tab of [...jobs, 'invites']) $(tab).classList.toggle('active', current === tab);
  $('ledger').classList.toggle('active', current === 'history');
  $('names').classList.toggle('active', id === 'leases');
  $('leases').hidden = id !== 'leases';
}

async function refreshAccount() {
  const [me, funds] = await Promise.all([api('me', {with_queues: true}), api('wallet')]);
  renderAccount(me, funds);
}

function renderAccount(me, funds) {
  $('name').textContent = me.name;
  renderReminders(me);
  $('outstanding').textContent = `未结束 ${me.outstanding_promises}（含空间）`;
  $('invite').hidden = $('invites').hidden = me.duties.invite !== me.member_id;
  if (!$('leases').hidden) renderLease(me);
  $('available').textContent = money(funds.available_g);
  $('escrow').textContent = money(funds.escrow_g);
}

function invitation({invite_id, state, created_at}) {
  const label = {unused: '未使用', used: '已使用', revoked: '已撤回'}[state];
  const node = text('div', '', 'panel entry');
  node.append(text('strong', `${label} · ${new Date(created_at).toLocaleString()} 签发`),
    text('small', `邀请 ID ${invite_id}`));
  if (state === 'unused') {
    const revoke = text('button', '撤回邀请', 'quiet');
    revoke.onclick = () => {
      if (!confirm(`确认撤回邀请 ${invite_id}？该码将永久失效。`)) return;
      run(() => write('revoke-invite', {invite_id}, async receipt => {
        await list('invites');
        return `邀请已撤回 · 收据 ${receipt.event_id}`;
      }, invite_id));
    };
    node.append(revoke);
  }
  return node;
}

function renderReminders({name_lease: lease}) {
  $('renewal').hidden = !lease?.reminder;
  if (!lease?.reminder) return;
  const when = lease.reminder === 'expires_soon' ? '昵称即将到期' : '昵称已进入优先续约期';
  $('renewal').textContent = `${when}，截止 ${new Date(lease.expires_at).toLocaleString()}。可在「昵称租约」免费续约，到期未续即收回。`;
}

$('names').onclick = () => run(async () => {
  const me = await api('me');
  view('leases');
  renderLease(me);
});

function changeName(action, data, prompt) {
  if (!confirm(prompt)) return;
  run(() => write(action, data, async receipt => {
    $('leaseName').reset();
    await refreshAccount();
    return `操作成功 · 收据 ${receipt.event_id}`;
  }));
}
$('leaseName').onsubmit = event => {
  event.preventDefault();
  const name = event.target.elements.namedItem('name').value.trim();
  changeName('lease-name', {name}, `确认免费租用「${name}」一个租期？`);
};

function renderLease({name, name_lease: lease}) {
  $('leaseInfo').textContent = lease ?
    `「${name}」租至 ${new Date(lease.expires_at).toLocaleString()}。${new Date(lease.renew_from).toLocaleString()} 起可免费续约。` :
    '尚无昵称，当前显示成员 ID。';
  $('leaseName').hidden = Boolean(lease);
  $('releaseName').hidden = !lease;
  $('renewName').hidden = !lease?.can_renew;
  if (lease) {
    const {lease_id} = lease;
    $('releaseName').onclick = () => changeName('release-name', {lease_id}, `立即放弃「${name}」并改用成员 ID？`);
    $('renewName').onclick = () => changeName('renew-name', {lease_id}, `从原到期时间免费续约「${name}」一个租期？`);
  }
}
