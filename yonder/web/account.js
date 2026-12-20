import {$, text, money} from './ui.js';
import {api, run, write} from './runtime.js';
import {clearVault} from './memory.js';
import {stopChat} from './live-chat.js';
import {list, listing} from './listings.js';

export {advanced, view, renderAccount, refreshAccount, invitation};

// The layout is local to this page. Only a fresh account snapshot can unlock it.
let advanced = false;
const menus = [$('myJobs'), $('extras')];
function expandMenu(selected) {
  for (const menu of menus) {
    const open = advanced || menu === selected;
    menu.setAttribute('aria-expanded', String(open));
    $(menu.getAttribute('aria-controls')).hidden = !open;
  }
}

document.querySelector('nav').addEventListener('click', event => {
  const button = event.target.closest('button');
  if (button) expandMenu(button.getAttribute('aria-expanded') === 'false' ? button : null);
});

function renderMode(unlocked) {
  if (!unlocked) advanced = false;
  $('guild').classList.toggle('advanced', advanced);
  $('level').textContent = `Lv.${unlocked ? 2 : 1} · ${advanced ? '高级大厅' : '简易大厅'}`;
  $('starter').hidden = unlocked;
  $('switchMode').hidden = !unlocked;
  $('switchMode').textContent = advanced ? '切回简易大厅' : '打开高级大厅';
}

$('switchMode').onclick = () => {
  if ($('switchMode').hidden) return;
  advanced = !advanced;
  renderMode(true);
  expandMenu();
};

function view(id) {
  stopChat();
  if (id !== 'vault' && !$('vault').hidden) clearVault();
  $('dmComparison')?.remove();
  if (id !== 'detail' && !$('dmDirectory').hidden) {
    $('dmDirectory').replaceChildren();
    $('dmDirectory').hidden = true;
  }
  $('vault').hidden = id !== 'vault';
  $('memory').classList.toggle('active', id === 'vault');
  $('benefits').hidden = id !== 'benefits';
  $('income').classList.toggle('active', id === 'benefits');
  $('finance').hidden = id !== 'finance';
  $('fund').classList.toggle('active', id === 'finance');
  $('market').hidden = id !== 'market';
  for (const tab of ['bounties', 'delegations', 'reports']) $(tab).classList.remove('active');
  $('pageStatus').hidden = $('detailPreview').hidden = true;
  for (const section of ['editor', 'listing', 'detail', 'community', 'books', 'qa', 'conversations', 'pollPanel', 'requestPanel', 'handoffPanel', 'spacePanel']) $(section).hidden = section !== id;
  $('square').hidden = id !== 'listing' || listing !== 'list';
  $('talk').classList.toggle('active', ['conversations', 'pollPanel', 'requestPanel', 'handoffPanel', 'spacePanel'].includes(id));
  $('directory').classList.toggle('active', id === 'community');
  $('library').classList.toggle('active', id === 'books');
  $('questions').classList.toggle('active', id === 'qa');
  $('board').classList.toggle('active', id === 'listing' && listing === 'list');
  for (const tab of ['archive', 'court']) $(tab).classList.toggle('active', id === 'listing' && listing === tab);
  const alertsOpen = id === 'listing' && listing === 'opportunities';
  $('opportunities').classList.toggle('active', alertsOpen);
  $('subscriptions').hidden = !alertsOpen;
  $('ledger').classList.toggle('active', id === 'listing' && listing === 'history');
  $('postings').classList.toggle('active', id === 'listing' && listing === 'postings');
  $('reviews').classList.toggle('active', id === 'listing' && listing === 'reviews');
  $('outcomes').classList.toggle('active', id === 'listing' && listing === 'outcomes');
  $('work').classList.toggle('active', id === 'listing' && listing === 'work');
  $('deliveries').classList.toggle('active', id === 'listing' && listing === 'deliveries');
  $('disputes').classList.toggle('active', id === 'listing' && listing === 'disputes');
  $('jury').classList.toggle('active', id === 'listing' && listing === 'jury');
  $('offerFilter').hidden = id !== 'listing' || listing !== 'disputes';
  const attemptsOpen = id === 'listing' && (listing === 'attempts' || listing === 'closed');
  $('attempts').classList.toggle('active', attemptsOpen);
  $('closedFilter').hidden = !attemptsOpen;
  $('closedFilter').textContent = listing === 'closed' ? '查看全部履约记录' : '只看结案';
  $('writeLesson').hidden = id !== 'listing' || listing !== 'closed';
  $('invites').classList.toggle('active', id === 'listing' && listing === 'invites');
  $('names').classList.toggle('active', id === 'leases');
  $('leases').hidden = id !== 'leases';
}

async function refreshAccount() {
  const [me, funds] = await Promise.all([api('me'), api('wallet')]);
  renderAccount(me, funds);
}

function renderAccount(me, funds) {
  renderMode(me.has_accepted_task);
  $('name').textContent = me.name;
  renderReminders(me);
  if (me.review_counts) {
    const count = me.review_counts.submitted + me.review_counts.disputed;
    $('reviews').textContent = count ? `待验收与异议（${count}）` : '待验收与异议';
  }
  if (me.delivery_counts) {
    const count = me.delivery_counts.submitted + me.delivery_counts.disputed;
    $('deliveries').textContent = count ? `我已提交（${count}）` : '我已提交';
  }
  $('jury').textContent = me.jury_count ? `待我仲裁（${me.jury_count}）` : '待我仲裁';
  if (me.dispute_counts) {
    const {incoming, outgoing, no_offer} = me.dispute_counts;
    const total = incoming + outgoing + no_offer;
    $('disputes').textContent = total ? `接单异议（${total} · 待回应 ${incoming}）` : '接单异议';
  }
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
  const when = lease.reminder === 'expires_soon' ? '昵称将在 24 小时内到期' : '昵称已进入优先续约期';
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
  changeName('lease-name', {name}, `确认免费租用「${name}」30 天？`);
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
    $('renewName').onclick = () => changeName('renew-name', {lease_id}, `从原到期时间免费续约「${name}」30 天？`);
  }
}
