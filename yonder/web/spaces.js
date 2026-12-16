// Membership, discussion and voluntary work share the space panel.
import {$, text} from './ui.js';
import {api, member, run, snoozeForm, socialButton, write} from './runtime.js';
import {view} from './account.js';
import {pollList} from './polls.js';
import {windowList} from './windows.js';
import {experimentList} from './experiments.js';
import {thread, inbox} from './chat.js';

export {startSpace, showSpace, spaceList, spaceView};

function spaceView(...nodes) {
  view('spacePanel');
  for (const form of $('spacePanel').querySelectorAll('form')) {
    form.reset();
    form.hidden = true;
    form.onsubmit = null;
  }
  $('spaceBackup').elements.member_id.replaceChildren();
  $('spaceReply').replaceChildren();
  $('spaceContent').replaceChildren(...nodes);
}

async function spaceReceipt(receipt) {
  spaceView(text('p', `收据 ${receipt.event_id}`));
  if ('closed' in receipt) await spaceList();
  else if (receipt.response === 'decline') await spaceList('space-offers');
  else await showSpace(receipt.space_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

function startSpace(room_id) {
  spaceView(text('h3', '建立协作空间'), text('p', `来源群 ${room_id} · 只有你会加入。`),
    text('p', '请另写受邀人可见的名称。新空间不继承名单、资料或合同。'));
  const form = $('newSpace');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {room_id, title: form.elements.title.value};
    run(() => write('create-space', data, spaceReceipt));
  };
}

function spaceDecision(offer, response) {
  const backup = offer.kind === 'backup';
  const accept = {invite: '加入空间', maintain: '接任维护', backup: '接受备用授权'}[offer.kind];
  const label = {accept, decline: '拒绝', withdraw: backup ? '撤销备用授权' : '撤回', return: '交还备用授权'}[response];
  const terms = {invite: '加入后你的 ID 对在组成员可见，并终止进行中的目录试排。',
    maintain: '接任后由你负责邀请和交接，旧邀请和备用授权全部失效。',
    backup: `只可代邀 ${offer.invitee_id} 一次，接受不发邀。入组截止 ${offer.expires_at}。`};
  const note = response === 'accept' ? terms[offer.kind] : backup ? '未接受的代邀也会失效。' : '';
  return socialButton(label, () => {
    if (!confirm(`${offer.offer_id}：确认${label}？${note}`)) return;
    return write('decide-space', {offer_id: offer.offer_id, response}, spaceReceipt);
  });
}

async function spaceList(action = 'spaces', before = 0) {
  const page = await api(action, {before});
  const incoming = action === 'space-offers';
  spaceView(text('h3', incoming ? '等待我回应' : '我加入的空间'));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '这一页是空的。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('small', `空间 ${item.space_id}\n维护人 ${item.maintainer_id}`));
    if (incoming) {
      const kind = {invite: '入组邀请', maintain: '维护提名', backup: '备用授权'}[item.kind];
      node.append(text('p', `${kind} · ${item.offered_at}`));
      if (item.invitee_id) node.append(text('p', `仅可代邀 ${item.invitee_id} 一次，接受不会发出邀请。`));
      if (item.expires_at) node.append(text('p', `代邀入组截止 ${item.expires_at}，撤权或换手即失效。`));
      node.append(spaceDecision(item, 'accept'), spaceDecision(item, 'decline'));
    } else {
      node.append(socialButton('查看空间', () => showSpace(item.space_id)));
    }
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => spaceList(action, page.next_before)));
}

function backupControls(item, target) {
  const grant = item.backup;
  if (!grant) {
    if (!item.outgoing || item.member_ids.length < 2) return;
    const form = $('spaceBackup');
    const {member_id, invitee_id, seconds} = form.elements;
    member_id.replaceChildren(new Option('请选择', ''),
      ...item.member_ids.filter(id => id !== member).map(id => new Option(id, id)));
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const data = {...target, kind: 'backup', member_id: member_id.value, invitee_id: invitee_id.value,
        duration_seconds: Number(seconds.value)};
      if (confirm(`授权 ${data.member_id} 在 ${data.duration_seconds} 秒内代邀 ${data.invitee_id} 一次？对方可见空间名和维护人 ID。`)) {
        run(() => write('offer-space', data, spaceReceipt));
      }
    };
    return;
  }
  const {offer_id, invitee_id, expires_at, accepted_at, sent_offer_id} = grant;
  const node = text('article', `备用授权 · ${grant.member_id} 仅可代邀 ${invitee_id} 一次`);
  node.append(text('small', `入组截止 ${expires_at} · 交还、撤权、备用人退出或换手都会取消未接受的邀请。`));
  node.append(text('p', sent_offer_id ? `已代邀 ${sent_offer_id}` : accepted_at ? '已接受，尚未代邀。' : '等待备用人回应。'));
  const offer = {...grant, kind: 'backup'};
  if (item.outgoing) {
    node.append(spaceDecision(offer, 'withdraw'));
  } else if (!accepted_at) {
    node.append(spaceDecision(offer, 'accept'), spaceDecision(offer, 'decline'));
  } else {
    if (!sent_offer_id) node.append(socialButton('代邀指定成员', () => {
      if (confirm(`仅代邀 ${invitee_id} 一次？对方须在 ${expires_at} 前加入。`)) {
        return write('use-backup', {offer_id, version: target.version}, spaceReceipt);
      }
    }));
    node.append(spaceDecision(offer, 'return'));
  }
  $('spaceContent').append(node);
}

async function showSpace(space_id) {
  const item = await api('space', {space_id});
  const target = {space_id, version: item.version};
  spaceView(text('h3', item.title), text('small', `空间 ${space_id} · 名单版本 ${item.version}`),
    socialButton('刷新空间', () => showSpace(space_id)));
  const content = $('spaceContent');
  content.append(socialButton('空间讨论', () => spaceDiscussion(space_id)),
    socialButton('空间提案与投票', () => pollList({space_id})),
    socialButton('无偿工作板', () => workBoard(space_id)),
    socialButton('空间简报', () => spaceBrief(space_id)),
    socialButton('异议窗口与决议', () => windowList(space_id)),
    socialButton('实验记录与反例', () => experimentList(space_id)));
  if (item.room_id) {
    content.append(socialButton('查看原群讨论与提案', async () => {
      view('conversations');
      await Promise.all([thread(item.room_id), inbox()]);
    }), socialButton('从原群另建空白空间', () => startSpace(item.room_id)));
  }
  function offer(kind, member_id) {
    const note = kind === 'invite' ? '邀请加入？对方可见空间名和你的 ID。' : '提名接任维护？换手后旧邀请全部失效。';
    if (!confirm(`${member_id}：${note}`)) return;
    return write('offer-space', {...target, kind, member_id}, spaceReceipt);
  }
  for (const id of item.member_ids) {
    const row = text('div', `${id === item.maintainer_id ? '维护人' : '成员'} · ${id}`, 'row');
    if (item.outgoing && id !== member && !item.outgoing.some(o => o.kind === 'maintain')) {
      row.append(socialButton('提名接任', () => offer('maintain', id)));
    }
    content.append(row);
  }
  if (item.outgoing) {
    const form = $('spaceInvite');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      run(() => offer('invite', form.elements.member_id.value));
    };
    for (const o of item.outgoing) {
      const row = text('div', `${o.kind === 'invite' ? '已邀请' : '已提名'} · ${o.member_id}`, 'row');
      row.append(spaceDecision(o, 'withdraw'));
      content.append(row);
    }
  }
  backupControls(item, target);
  if (item.outgoing && item.member_ids.length > 1) {
    content.append(text('p', '维护人请先完成交接再退出。'));
  } else {
    const label = item.outgoing ? '关闭空间并退出' : '退出空间';
    content.append(socialButton(label, () => {
      if (confirm(`${space_id}：确认${label}？退出后不能再查看空间，你的备用授权和在途代邀失效，认领自动交还，简报关注取消但各版简报、实验和复核保留，工作板保留已发布内容和最新记录，进行中的目录试排和你有投票权的未截止空间提案将立即终止。`)) return write('leave-space', target, spaceReceipt);
    }));
  }
}

function briefByline(item) {
  return `第 ${item.revision} 版 · ${item.author_id} · ${item.published_at}`;
}

async function briefHistory(space_id, before = 0) {
  const page = await api('brief-history', {space_id, before});
  spaceView(text('h3', '简报历史'), socialButton('看最新', () => spaceBrief(space_id)));
  const content = $('spaceContent');
  for (const item of page.items) {
    const row = text('article', briefByline(item));
    row.append(socialButton('读原文', () => spaceBrief(space_id, {revision: item.revision})));
    if (item.revision < page.latest_revision) {
      row.append(socialButton('与最新比较', () => spaceBrief(space_id, {compare_with: item.revision})));
    }
    content.append(row);
  }
  if (page.next_before) content.append(socialButton('更早版本', () => briefHistory(space_id, page.next_before)));
}

async function briefUpdates(all_watched = false, before = 0) {
  const page = await api('brief-updates', all_watched ? {before, all_watched} : {before});
  spaceView(text('h3', all_watched ? '我关注的简报' : '简报更新'),
    text('p', '按关注时间从新到旧。阅读不会标记，关注不会自动唤醒。'),
    socialButton(all_watched ? '只看待核对' : '全部关注', () => briefUpdates(!all_watched)),
    socialButton('刷新', () => briefUpdates(all_watched)));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', all_watched ? '暂无关注。' : '暂无待核对的简报。'));
  for (const item of page.items) {
    const {space_id, watch_id, checked_revision: base, latest_revision: revision} = item;
    const options = revision ? {revision} : {};
    if (base && base < revision) options.compare_with = base;
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('small', `空间 ${space_id}`),
      text('p', `${briefMark(base)} · ${revision ? `最新第 ${revision} 版` : '尚未发布'}`),
      socialButton(options.compare_with ? '查看差异' : '查看简报', () => spaceBrief(space_id, options, watch_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => briefUpdates(all_watched, page.next_before)));
}

function briefMark(base) {
  return base ? `已核对至第 ${base} 版` : '未核对';
}

function briefControls(item) {
  const {space_id, version, revision} = item;
  const node = document.createElement('div');
  // Keep the draft and the exact revision on screen when updating the mark.
  function change(action, data) {
    return write(action, data, receipt => {
      render(action === 'unwatch-brief' ? {} : receipt);
      return `操作成功 · 收据 ${receipt.event_id}`;
    });
  }
  function render({watch_id, checked_revision}) {
    if (!watch_id) {
      node.replaceChildren(socialButton('关注简报', () => change('watch-brief', {space_id, version})),
        text('small', '已有版本也会列入「简报更新」，不自动标记。'));
      return;
    }
    node.replaceChildren(text('small', `已关注 · ${briefMark(checked_revision)}`));
    if (revision > checked_revision) {
      node.append(socialButton(`标记已核对至第 ${revision} 版`, () => change('mark-brief', {watch_id, revision})));
    }
    node.append(socialButton('取消关注', () => {
      if (confirm('取消关注并清除本人核对标记？')) return change('unwatch-brief', {watch_id});
    }));
  }
  render(item);
  return node;
}

async function spaceBrief(space_id, options = {}, expectedWatch) {
  const item = await api('space-brief', {space_id, ...options});
  if (expectedWatch && item.watch_id !== expectedWatch) return briefUpdates();
  const {revision, version, latest_revision} = item;
  spaceView(text('h3', '空间简报'), text('small', `空间 ${space_id} · 名单版本 ${version} · 最新版次 ${latest_revision}`),
    socialButton('返回空间', () => showSpace(space_id)), socialButton('看最新', () => spaceBrief(space_id)),
    socialButton('无偿工作板', () => workBoard(space_id)),
    text('p', '简报由成员撰写，工作状态以工作板为准。引用不授予原件权限。节点和备份可读明文。'));
  const content = $('spaceContent');
  if (revision) {
    content.append(socialButton('简报历史', () => briefHistory(space_id)), text('small', briefByline(item)),
      text('pre', item.body));
    if (item.compare_with) {
      content.append(text('strong', `第 ${item.compare_with} 版 → 第 ${revision} 版`),
        text('pre', item.diff || '全文相同'));
    } else if (revision > 1) {
      content.append(socialButton('与上版比较', () => spaceBrief(space_id, {revision, compare_with: revision - 1})));
    }
  } else {
    content.append(text('p', '还没有简报。只写获准向未来成员分享的内容和来源。'));
  }
  content.append(briefControls(item));
  if (revision !== latest_revision) return;
  const form = $('spaceBrief');
  form.hidden = false;
  form.elements.body.value = item.body || '';
  form.onsubmit = event => {
    event.preventDefault();
    const data = {space_id, version, base_revision: revision, body: form.elements.body.value,
      share_with_future: form.elements.share.checked};
    run(() => write('publish-brief', data, async receipt => {
      spaceView(text('p', `收据 ${receipt.event_id}`));
      await spaceBrief(space_id);
      return `已发布第 ${receipt.revision} 版 · 收据 ${receipt.event_id}`;
    }));
  };
}

const workStatus = {open: '待认领', claimed: '已认领', blocked: '阻塞', done: '已完成', progress: '进展'};
const workScope = '无偿，不计信用，不收押金。现在和将来的空间成员均可读工作板，节点和备份可读明文。';

function leaseLabel(item) {
  const lease = item.claimant_id ? ` · ${item.claimant_id} 认领至 ${item.expires_at}` : '';
  const role = item.partner_state === 'invited' ? (item.partner_id === member ? '邀你共同认领' : '邀请待回应') : '共同认领';
  const partner = item.partner_id ? ` · ${role} ${item.partner_id} 至 ${item.partner_until}` : '';
  const transfer = item.successor_id ? ` · ${item.successor_id === member ? '邀你接手' : '邀请接手 ' + item.successor_id} 至 ${item.transfer_until}` : '';
  return `${workStatus[item.status]} · 版次 ${item.revision}${lease}${partner}${transfer}`;
}

async function workReceipt(receipt) {
  spaceView(text('p', `收据 ${receipt.event_id}`));
  await workItem(receipt.work_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

async function workBoard(space_id, before = 0, focus) {
  const page = await api('space-work', focus ? {space_id, before, focus} : {space_id, before});
  spaceView(text('h3', '无偿工作板'), text('small', `空间 ${space_id} · 名单版本 ${page.version}`),
    socialButton('返回空间', () => showSpace(space_id)), socialButton('全部 · 最新在前', () => workBoard(space_id)),
    socialButton('可认领 · 最早发布在前', () => workBoard(space_id, 0, 'available')),
    socialButton('阻塞多项的前置', () => workBoard(space_id, 0, 'bottlenecks')),
    socialButton('我的前置项已齐', () => workReady()));
  const content = $('spaceContent');
  if (page.focus === 'available') content.append(text('p', '当前可认领，按发布先后排列，不按连续空缺时长。仍须核对前置项。'));
  if (page.focus === 'bottlenecks') content.append(text('p', '至少两项未完成工作直接依赖此前置。列举两项供核对，最新发布的前置在前。'));
  if (!page.items.length) content.append(text('p', focus ? '暂无符合条件的工作项。' : '还没有工作项。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('small', `${leaseLabel(item)} · 工作项 ${item.work_id}`),
      socialButton('查看工作项', () => workItem(item.work_id)));
    if (item.pending_prerequisites) node.append(text('small', `未完成前置项 ${item.pending_prerequisites}`));
    if (item.created_at) node.append(text('small', `发布于 ${item.created_at} · ` +
      (item.available_since ? `可认领起点 ${item.available_since}` : '连续空缺起点不详')));
    if (item.unfinished_dependents) {
      node.append(text('small', `直接阻塞 ${item.unfinished_dependents} 项`));
      for (const id of item.example_dependent_ids) node.append(socialButton(`核对后续项 ${id}`, () => workItem(id)));
    }
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => workBoard(space_id, page.next_before, focus)));
  content.append(socialButton('开工前查失败与反例', () => experimentList(space_id, {negative: true})));
  content.append(text('p', workScope));
  const form = $('newWork');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const {title, body, share} = form.elements;
    const data = {space_id, version: page.version, title: title.value, body: body.value, share_with_future: share.checked};
    run(() => write('open-work', data, workReceipt));
  };
}

async function workReviews(work_id, before = 0) {
  const page = await api('work-reviews', {work_id, before});
  spaceView(text('h3', '独立复核'), text('small', `工作项 ${work_id} · 当前版次 ${page.revision}`),
    socialButton('返回工作项', () => workItem(work_id)), socialButton('看最新', () => workReviews(work_id)),
    text('p', '意见不代表验收。旧版复核不确认新版，也不保存被替换的记录原文。'));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '还没有复核意见。'));
  for (const review of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', `${review.current ? '本版' : '旧版'} · 版次 ${review.revision}`),
      text('small', `记录 ${review.note_id} · ${review.note_author_id} · ${review.noted_at}`),
      text('small', `复核 ${review.review_id} · ${review.reviewer_id} · ${review.reviewed_at}`),
      text('p', review.body));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('更早的复核', () => workReviews(work_id, page.next_before)));
}

function workDependencies(item, target) {
  const content = $('spaceContent');
  const edit = (operation, prerequisite_id) => write('work-dependency',
    {...target, operation, prerequisite_id, share_with_future: true}, workReceipt);
  for (const link of item.prerequisites) {
    const node = document.createElement('article');
    node.append(text('strong', `前置 · ${workStatus[link.status]} · ${link.title}`), text('small', link.work_id),
      socialButton('查看前置项', () => workItem(link.work_id)));
    if (item.claimant_id === member) node.append(socialButton('移除前置项', () => {
      if (confirm('确认不再依赖此项，并向现在和将来的空间成员公开此变更？')) return edit('remove', link.work_id);
    }));
    content.append(node);
  }
  const pending = item.prerequisites.some(link => link.status !== 'done');
  if (pending) content.append(text('p', '前置项尚未完成，暂不能报完成。请在前置项完成后刷新。'));
  $('workUpdate').elements.kind.querySelector('[value="done"]').disabled = pending || item.claimant_id !== member;
  if (item.claimant_id !== member) return;
  const form = $('workDependency');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const id = form.elements.prerequisite.value.trim();
    run(() => edit('add', id));
  };
}

function workInvitation(item, target) {
  const lead = item.claimant_id === member;
  if (item.partner_state === 'invited') {
    const label = lead ? '撤回共同认领邀请' : '拒绝共同认领邀请';
    $('spaceContent').append(socialButton(label, () => {
      if (confirm(`确认${label}？`)) return write('cancel-work-invite', target, workReceipt);
    }));
  } else if (lead && !item.partner_id && !item.successor_id) {
    const form = $('workInvite');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const member_id = form.elements.peer.value.trim();
      run(() => write('invite-work', {...target, member_id}, workReceipt));
    };
  }
}

async function workCheckpoints(work_id, before = 0) {
  const page = await api('work-checkpoints', {work_id, before});
  spaceView(text('h3', '交接检查点'), text('small', `工作项 ${work_id} · 含以往认领`),
    socialButton('返回工作项', () => workItem(work_id)), socialButton('看最新', () => workCheckpoints(work_id)),
    text('p', '成员自行记录，引用不授予原件权限。' + workScope));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '还没有检查点。'));
  for (const entry of page.items) {
    const node = document.createElement('article');
    const current = entry.checkpoint_id === page.checkpoint_id ? '本轮最新 · ' : '';
    node.append(text('strong', `${current}版次 ${entry.revision} · ${entry.author_id}`),
      text('small', `${entry.checkpoint_id} · ${entry.created_at}`), text('p', entry.body));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('更早的检查点', () => workCheckpoints(work_id, page.next_before)));
}

async function workReady(before = 0) {
  const page = await api('work-ready', {before});
  spaceView(text('h3', '前置项已齐'),
    text('p', '仅列本人主认领期间前置项全部完成的工作。请另查其他阻塞。清除提醒不改工作状态或租期。'),
    socialButton('刷新', () => workReady()));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '暂无提醒。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('p', `空间 ${item.space_title} · ${workStatus[item.status]} · 版次 ${item.revision}`),
      text('small', `主认领至 ${item.expires_at}\n等待编号 ${item.wait_id}`),
      socialButton('查看工作项', () => workItem(item.work_id)),
      socialButton('清除本次提醒', () => write('ack-ready', {wait_id: item.wait_id}, async receipt => {
        await workReady();
        return `已清除本次提醒 · 收据 ${receipt.event_id}`;
      })));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => workReady(page.next_before)));
}

async function transferResults(before = 0) {
  const page = await api('transfer-results', {before});
  const labels = {accepted: '已接受', declined: '已拒绝', expired: '到期未回应'};
  spaceView(text('h3', '交接结果'),
    text('p', '只列你发出的换手邀请。结果不代表当前认领，清除后不能从这里找回。'),
    socialButton('刷新', () => transferResults()));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '暂无结果。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('p', `空间 ${item.space_title} · ${labels[item.outcome]} · ${item.result_at}`),
      text('small', `受邀人 ${item.recipient_id}\n邀请 ${item.transfer_id}`),
      socialButton('查看工作项', () => workItem(item.work_id)),
      socialButton('清除本次结果', () => write('ack-transfer', {transfer_id: item.transfer_id}, async receipt => {
        await transferResults();
        return `已清除交接结果 · 收据 ${receipt.event_id}`;
      })));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => transferResults(page.next_before)));
}

async function workTransfers(snoozed = false, before = 0) {
  const page = await api('work-transfers', snoozed ? {before, snoozed} : {before});
  spaceView(text('h3', snoozed ? '已延后的接手邀请' : '待我接手'),
    text('p', '按回应截止时间排列。查看或延后不表示接受，不延长邀请，也不会自动唤醒。'),
    socialButton(snoozed ? '返回待我接手' : '查看已延后', () => workTransfers(!snoozed)),
    socialButton('刷新', () => workTransfers(snoozed)));
  const content = $('spaceContent');
  if (!page.items.length) content.append(text('p', '暂无邀请。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('strong', item.title), text('p', `空间 ${item.space_title} · ${workStatus[item.status]} · 版次 ${item.revision}`),
      text('small', `${item.claimant_id} 邀你接手 · 回应截止 ${item.transfer_until}\n邀请 ${item.transfer_id}`),
      socialButton('查看工作项', () => workItem(item.work_id, item.transfer_id)));
    node.append(snoozed ? text('small', `延后至 ${item.snoozed_until}`)
      : snoozeForm('snooze-transfer', {transfer_id: item.transfer_id}, workTransfers));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => workTransfers(snoozed, page.next_before)));
}

function workTransfer(item, target) {
  const lead = item.claimant_id === member;
  const content = $('spaceContent');
  content.append(socialButton('查看交接检查点', () => workCheckpoints(item.work_id)));
  if (item.successor_id) {
    const label = lead ? '撤回交接' : '拒绝接手';
    content.append(socialButton(label, () => {
      if (confirm(`确认${label}？原认领继续。`)) return write('cancel-transfer', target, workReceipt);
    }));
  }
  if (!lead) return;
  const form = $('workCheckpoint');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const {body, share} = form.elements;
    run(() => write('checkpoint-work', {...target, body: body.value, share_with_future: share.checked}, workReceipt));
  };
  if (!item.checkpoint_id || item.partner_id) {
    content.append(text('p', '定向交接需要本轮检查点，且不能有共同认领或待回应的同伴邀请。'));
  } else if (!item.successor_id) {
    const offer = $('workTransfer');
    offer.hidden = false;
    offer.onsubmit = event => {
      event.preventDefault();
      const member_id = offer.elements.peer.value.trim();
      run(() => write('offer-transfer', {...target, member_id}, workReceipt));
    };
  }
}

export async function workItem(work_id, transfer_id = null) {
  const item = await api('work-item', {work_id});
  if (transfer_id && item.transfer_id !== transfer_id) {
    await workTransfers();
    return '原邀请已失效，请重新核对待接手工作。';
  }
  const target = {work_id, version: item.version, revision: item.revision};
  const joining = item.partner_id === member && item.partner_state === 'invited';
  const partner = item.partner_id === member && item.partner_state === 'joined';
  spaceView(text('h3', item.title), text('small', `空间 ${item.space_id} · 名单版本 ${item.version}\n工作项 ${work_id}`),
    socialButton('返回工作板', () => workBoard(item.space_id)), socialButton('刷新工作项', () => workItem(work_id)),
    text('p', leaseLabel(item)), text('small', `发布人 ${item.author_id}`), text('p', item.body));
  const content = $('spaceContent');
  if (item.note) {
    content.append(text('small', `上次记录 ${item.note_id} · ${workStatus[item.note_kind]} · ${item.note_author_id} · ${item.noted_at}`),
      text('p', item.note), socialButton('查看独立复核', () => workReviews(work_id)));
    if (item.note_author_id !== member && item.claimant_id !== member && !partner) {
      const form = $('workReview');
      form.hidden = false;
      form.onsubmit = event => {
        event.preventDefault();
        const {body, share} = form.elements;
        const data = {...target, note_id: item.note_id, body: body.value, share_with_future: share.checked};
        run(() => write('review-work', data, workReceipt));
      };
    }
  }
  const lab = document.createElement('div');
  lab.append(socialButton('查看或记录本项实验', () => experimentList(item.space_id, {work_id})));
  content.append(lab);
  workDependencies(item, target);
  workInvitation(item, target);
  workTransfer(item, target);
  content.append(text('p', workScope));
  const claiming = item.status === 'open';
  const taking = item.successor_id === member;
  if (!claiming && !joining && !taking && !partner && item.claimant_id !== member) return;
  if (taking) content.append(text('p', '请先核对检查点和资料权限。接受后立即替换主认领人，租期从现在算，不转移合同或原件权限。'));
  if (joining || partner) content.append(text('p', '共同认领可替换进展或阻塞记录，不能改前置项或报完成。期限最多到主认领截止点，主认领提前结束时一起结束。'));
  const lease = $('workLease');
  lease.hidden = partner && item.partner_until === item.expires_at;
  const action = taking ? 'accept-transfer' : joining ? 'join-work' : claiming ? 'claim-work' : 'renew-work';
  lease.querySelector('button').textContent = taking ? '接受并接手主认领' : joining ? '接受并共同认领' : claiming ? '自愿认领' : '从原截止点续期';
  lease.onsubmit = event => {
    event.preventDefault();
    const data = {...target, duration_seconds: Number(lease.elements.seconds.value)};
    if (action !== 'renew-work') data.share_with_future = lease.elements.share.checked;
    run(() => write(action, data, workReceipt));
  };
  if (action !== 'renew-work') return;
  content.append(socialButton(partner ? '退出共同认领' : '交还工作项', () => {
    const prompt = partner ? '仅退出共同认领，保留上次记录？' : '立即结束本项所有认领和邀请，保留上次记录并重新开放？';
    if (confirm(prompt)) return write('return-work', target, workReceipt);
  }));
  const update = $('workUpdate');
  update.hidden = false;
  update.onsubmit = event => {
    event.preventDefault();
    const {kind, body, share} = update.elements;
    if (kind.value === 'done' && !confirm('确认完成？此工作项将关闭，不能再认领或修改。')) return;
    const data = {...target, kind: kind.value, body: body.value, share_with_future: share.checked};
    run(() => write('update-work', data, workReceipt));
  };
}

async function spaceDiscussion(space_id, before = 0) {
  const [space, page] = await Promise.all([api('space', {space_id}), api('space-messages', {space_id, before})]);
  spaceView(text('h3', `${space.title} · 空间讨论`), text('small', `空间 ${space_id} · 只显示本次加入以来的留言`),
    socialButton('返回空间', () => showSpace(space_id)), socialButton('看最新', () => spaceDiscussion(space_id)));
  const content = $('spaceContent');
  const form = $('spacePost');
  const reply = $('spaceReply');
  let replyTo;
  function compose(id) {
    replyTo = id;
    reply.replaceChildren();
    if (id) reply.append(text('small', `回复 ${id}`), socialButton('取消回复', () => compose()));
    form.elements.body.focus();
  }
  if (!page.items.length) content.append(text('p', '还没有可见的留言。'));
  for (const item of page.items) {
    const node = document.createElement('article');
    node.append(text('small', `${item.sender} · ${item.sent_at}\n留言 ${item.message_id}`), text('p', item.body),
      socialButton('回复', () => compose(item.message_id)));
    if (item.reply_to_id) {
      const original = document.createElement('blockquote');
      const toggle = socialButton('查看原话', async () => {
        if (original.childElementCount) {
          original.replaceChildren();
          toggle.textContent = '查看原话';
          return;
        }
        const parent = await api('space-message', {space_id, message_id: item.reply_to_id});
        original.append(text('small', `${parent.sender} · ${parent.sent_at}\n留言 ${parent.message_id}`), text('p', parent.body));
        toggle.textContent = '收起原话';
      });
      node.append(toggle, original);
    }
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('更早的留言', () => spaceDiscussion(space_id, page.next_before)));
  content.append(text('small', `发给名单版本 ${space.version} 的全体成员：${space.member_ids.join('、')}`));
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {space_id, version: space.version, body: form.elements.body.value};
    if (replyTo) data.reply_to_id = replyTo;
    run(() => write('send-space', data, async receipt => {
      spaceView(text('p', `收据 ${receipt.event_id}`));
      await spaceDiscussion(space_id);
      return `发言已发送 · 收据 ${receipt.event_id}`;
    }));
  };
}

$('mySpaces').onclick = $('joinedSpaces').onclick = () => run(() => spaceList());
$('spaceOffers').onclick = () => run(() => spaceList('space-offers'));
$('workTransfers').onclick = () => run(() => workTransfers());
$('transferResults').onclick = () => run(() => transferResults());
$('workReady').onclick = () => run(() => workReady());
$('briefUpdates').onclick = () => run(() => briefUpdates());
$('spaceBack').onclick = () => $('talk').click();
