import {$, text, money} from './ui.js';
import {api, run, write} from './runtime.js';
import {clearVault} from './memory.js';
import {list, listing} from './listings.js';

export {advanced, view, renderAccount, refreshAccount, invitation, auction, nameNotice};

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
  $('nameNotices').classList.toggle('active', id === 'listing' && listing === 'name-notices');
  const namesOpen = id === 'listing' && listing === 'rare-names';
  $('names').classList.toggle('active', namesOpen);
  $('leases').hidden = !namesOpen;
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
  if (listing === 'rare-names') renderLease(me);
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

function renderReminders({name_lease: lease, unread_name_notices: count}) {
  $('nameNotices').textContent = count ? `昵称通知（${count} 未读）` : '昵称通知';
  $('renewal').hidden = !lease?.reminder;
  if (!lease?.reminder) return;
  const when = lease.reminder === 'expires_soon' ? '昵称将在 24 小时内到期' : '昵称已进入优先续约期';
  const action = lease.can_renew ? `可在「昵称租约」续约，租金 ${money(lease.price_g)}。` : '竞拍领先期间无法续约。';
  $('renewal').textContent = `${when}，截止 ${new Date(lease.expires_at).toLocaleString()}。${action}到期未续即收回。`;
}

function nameNotice({name, kind, amount_g, created_at, auction_id, bid_id, read_at}) {
  const node = text('div', '', 'panel entry');
  const result = kind === 'won' ? '已中标，租金' : '出价被超过，已退回';
  node.append(text('strong', `「\u2068${name}\u2069」${result} ${money(amount_g)}`),
    text('small', `${new Date(created_at).toLocaleString()} · 竞拍轮次 ${auction_id}`),
    text('small', `出价 ID ${bid_id}`));
  if (read_at) {
    node.append(text('small', '已读'));
  } else {
    const mark = text('button', '标为已读', 'quiet');
    mark.onclick = () => run(() => write('read-name-notice', {bid_id}, async () => {
      mark.replaceWith(text('small', '已读'));
      await refreshAccount();
    }, bid_id));
    node.append(mark);
  }
  return node;
}

function changeName(action, data, prompt) {
  if (!confirm(prompt)) return;
  run(() => write(action, data, async receipt => {
    $('leaseName').reset();
    await list('rare-names');
    return `操作成功 · 收据 ${receipt.event_id}`;
  }));
}
$('leaseName').onsubmit = event => {
  event.preventDefault();
  const name = event.target.elements.namedItem('name').value.trim();
  changeName('lease-name', {name}, `确认免费租用「${name}」30 天？`);
};

let currentLease;
function renderLease({name, name_lease: lease, leading_bid: bid}) {
  currentLease = lease;
  $('leaseInfo').textContent = lease ?
    `「${name}」租至 ${new Date(lease.expires_at).toLocaleString()}。${new Date(lease.renew_from).toLocaleString()} 起可续，租金 ${money(lease.price_g)}。` :
    '尚无昵称，当前显示成员 ID。';
  if (bid) $('leaseInfo').textContent += ` 正领先「${bid.name}」${money(bid.amount_g)}，${new Date(bid.closes_at).toLocaleString()} 截拍。领先时不能变更租约或再次出价。`;
  $('leaseName').hidden = Boolean(lease || bid);
  $('releaseName').hidden = !lease || Boolean(bid);
  $('renewName').hidden = !lease?.can_renew;
  if (lease) {
    const {lease_id, price_g} = lease;
    $('releaseName').onclick = () => changeName('release-name', {lease_id}, `立即放弃「${name}」并改用成员 ID？不退租金。`);
    $('renewName').onclick = () => changeName('renew-name', {lease_id, price_g}, `支付 ${money(price_g)}，从原到期时间续租「${name}」30 天？`);
  }
  for (const form of $('items').querySelectorAll('form')) form.hidden = Boolean(bid);
}

function auction({name, expires_at, amount_g, auction_id, closes_at, pending_award}) {
  const node = text('div', '', 'panel entry');
  node.append(text('strong', name));
  if (expires_at) {
    node.append(text('small', `已租用 · ${new Date(expires_at).toLocaleString()} 到期`));
    return node;
  }
  node.append(text('small', closes_at ? `最高价 ${money(amount_g)} · ${new Date(closes_at).toLocaleString()} 截拍` : '可发起竞拍 · 1 G 起'));
  if (pending_award) {
    node.append(text('small', '等待结算，请稍后刷新'));
    return node;
  }
  const form = document.createElement('form');
  const amount = document.createElement('input');
  Object.assign(amount, {type: 'number', min: (amount_g || 0) + 1, max: 1e15, required: true});
  const label = text('label', '出价（G）');
  label.append(amount);
  form.append(label, text('button', '出价'));
  form.onsubmit = event => {
    event.preventDefault();
    const data = {auction_id, amount_g: amount.valueAsNumber};
    if (currentLease) data.replace_lease_id = currentLease.lease_id;
    changeName('bid-name', data, `确认托管 ${money(data.amount_g)} 竞拍「${name}」30 天？不可撤回，领先时不能续约。` +
      (currentLease ? `中标将替换「${$('name').textContent}」，原租金不退。` : ''));
  };
  node.append(form);
  return node;
}
