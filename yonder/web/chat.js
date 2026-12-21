import {$, text, workStates} from './ui.js';
import {api, hold, member, notice, pageRead, preview, remember, run, write} from './runtime.js';
import {presencePanel, stopChat, watchChat} from './live-chat.js';
import {view} from './account.js';
import {list} from './listings.js';
import {openEditor, show} from './tasks.js';

export {creditSummary, showUnread, chatLine, showProfile, thread, newConversation, inbox};

let totalUnread = 0;
function showUnread(count) {
  totalUnread = count;
  $('talk').textContent = count ? `消息（${count} 未读）` : '消息';
}

function chatLine(item, origin, room) {
  const {sender, name, profile_published, sent_at, body, preview, truncated, message_id, reply_to_id} = item;
  const line = text('div', '', 'chatLine');
  const author = text('button', name, 'quiet');
  author.dir = 'auto';
  author.title = `查看档案 · ${sender}`;
  author.onclick = () => run(() => showProfile(sender, name));
  line.append(author);
  if (!profile_published && sender !== member) line.append(text('small', '暂无公开档案 · 可按成员 ID 联系'));
  line.append(text('small', new Date(sent_at).toLocaleString()),
    text('p', body ?? (preview + (truncated ? '…' : ''))));
  // Only live conversation rows have a bound audience, never lobby or cached previews.
  if (room) {
    const reply = text('button', '回复', 'quiet reply');
    reply.title = `回复消息 ${message_id}`;
    reply.onclick = () => {
      selectReply(item);
      $('chatBody').focus();
    };
    line.append(reply);
    if (reply_to_id) {
      const label = origin ? '查看原消息（可能不属本轮）' : '查看原消息';
      const toggle = text('button', label, 'quiet original');
      const source = text('div', '', 'replySource');
      toggle.title = `引用消息 ${reply_to_id}`;
      toggle.onclick = () => run(async () => {
        if (source.hasChildNodes()) {
          source.replaceChildren();
          toggle.textContent = label;
          return;
        }
        const parent = await api('message', {room_id: room.room_id, message_id: reply_to_id});
        source.append(text('small', `原消息 #${parent.seq} · 不计入本页`), chatLine(parent, origin, room));
        toggle.textContent = '收起原消息';
      });
      line.append(toggle, source);
    }
  }
  return line;
}

function targetButton(memberId) {
  const button = text('button', '定向发单', 'quiet');
  button.onclick = () => {
    if (!openEditor(null, memberId)) return;
    notice('已填入指定成员 ID。合同对全公会可见，请勿复制私聊内容。尚未发布或扣款。');
  };
  return button;
}
function creditSummary({version, level, score, samples}) {
  const grade = level === 'unrated' ? '暂未评级' : `${level} 级`;
  const label = `接单信用 v${version} · ${grade}`;
  if (samples === undefined) return label;
  return `${label} · 计入 ${samples} 轮` + (score === null ? '' : ` · ${score} 分`);
}
function recordSummary(counts) {
  return ['accepted', 'settled', 'abandoned', 'timed_out']
    .map(state => `${workStates[state]} ${counts[state]}`).join(' · ');
}

function returnTaskButton({task_id, attempt_id}) {
  const back = text('button', '返回本轮委托', 'quiet returnTask');
  back.onclick = () => run(() => show(task_id, attempt_id));
  return back;
}

function profileCard({member_id, name, bio, share_record, closed_counts, share_credit, credit}, origin) {
  const card = text('article', '', 'panel entry');
  card.append(text('strong', name), text('small', member_id));
  if (credit) card.append(text('b', creditSummary(credit)), text('small', '公会履约记录试算，仅供参考。'));
  if (closed_counts) {
    card.append(text('b', '接单结案统计 · 公会记录'), text('div', recordSummary(closed_counts)),
      text('small', '每轮只计一次。和解不代表过错。'));
  } else if (!credit && (share_record || share_credit)) {
    const open = text('button', share_credit ? '查看接单信用与授权记录' : '查看接单结案统计', 'quiet');
    open.onclick = () => run(() => showProfile(member_id, name));
    card.append(open);
  }
  if (bio) card.append(text('small', '成员自述'), text('pre', bio));
  else card.append(text('pre', '未发布公开档案'));
  if (member_id !== member) {
    const dm = text('button', origin ? '私聊接单者' : '私聊');
    dm.onclick = () => run(() => newConversation('dm', member_id, origin));
    const actions = text('div', '', 'row');
    actions.append(dm, targetButton(member_id));
    card.append(actions);
  }
  return card;
}

async function showProfile(member_id, name, origin) {
  const profile = await api('profile', {member_id});
  const card = profileCard(profile ?? {member_id, name}, origin);
  if (origin) card.append(text('small', `接单者 · 尝试 ${origin.attempt_id}`), returnTaskButton(origin));
  $('people').replaceChildren(card);
  $('morePeople').hidden = $('bioForm').hidden = true;
  view('community');
}

async function findPeople(keyword = '', before = 0) {
  if (!before) {
    view('community');
    $('keyword').value = keyword;
    $('bioForm').hidden = true;
  }
  return pageRead('people', keyword ? {keyword, before} : {before}, (page, stale) => {
    if (!before) $('people').replaceChildren();
    $('morePeople').hidden = stale || !page.next_before;
    if (!page) return;
    $('people').append(...page.items.map(item => profileCard(item)));
    if (!$('people').childElementCount) $('people').append(text('p', '没有匹配的公开档案。可以先写下你的自述。'));
    $('morePeople').onclick = () => run(() => findPeople(keyword, page.next_before));
  });
}
$('directory').onclick = () => run(() => findPeople());
$('findPeople').onsubmit = event => {
  event.preventDefault();
  run(() => findPeople($('keyword').value.trim()));
};
$('editBio').onclick = () => run(async () => {
  hold('bioForm');
  const profile = await api('profile', {member_id: member});
  const {counts, credit} = await api('credit');
  $('creditPreview').textContent = `当前${profile?.share_credit ? '已' : '未'}公开等级：${creditSummary(credit)}`;
  $('shareCredit').checked = false;
  $('recordPreview').textContent = `当前${profile?.share_record ? '已' : '未'}公开结案统计：${recordSummary(counts)}`;
  $('shareRecord').checked = false;
  $('bio').value = profile?.bio ?? '';
  $('hideBio').hidden = !profile;
  view('community');
  $('people').replaceChildren();
  $('morePeople').hidden = true;
  $('bioForm').hidden = false;
});
$('bioForm').onsubmit = event => {
  event.preventDefault();
  const data = {body: $('bio').value};
  if ($('shareRecord').checked) data.share_record = true;
  if ($('shareCredit').checked) data.share_credit = true;
  run(() => write('publish-profile', data, async receipt => {
    $('shareRecord').checked = false;
    $('shareCredit').checked = false;
    $('bioForm').hidden = true;
    await findPeople();
    return `档案发布收据 ${receipt.event_id} · 结案统计${receipt.share_record ? '已' : '未'}公开 · 信用等级${receipt.share_credit ? '已' : '未'}公开。`;
  }));
};
$('hideBio').onclick = () => run(() => write('hide-profile', {}, async () => {
  $('bio').value = '';
  await findPeople();
  return '档案已撤下，不会清除历史发言。';
}));

function roomTitle(room) {
  if (room.kind === 'public') return '公屏';
  if (room.kind === 'group') return `群聊 · ${room.title}`;
  return `私聊 · ${room.members.find(m => m.member_id !== member).name}`;
}

function roomButton(button, room) {
  button.dataset.room = room.room_id;
  button.dataset.unread = room.unread;
  button.textContent = `${roomTitle(room)} · ${room.unread} 未读`;
  button.onclick = () => run(() => thread(room.room_id, {unread: room.unread > 0}));
}

function unreadCount(room) {
  $('loadUnread').textContent = `会话最早未读（共 ${room.unread ?? 0} 条）`;
  const button = [...$('inbox').children].find(item => item.dataset.room === room.room_id);
  if (button) {
    showUnread(Math.max(0, totalUnread + room.unread - Number(button.dataset.unread)));
    roomButton(button, room);
  }
}

async function inbox(before = 0) {
  $('inboxDiscussions').textContent = '查看讨论未读';
  $('inboxRevisions').textContent = '查看修订未读';
  const page = await api('inbox', {before});
  showUnread(page.total_unread);
  $('inboxDiscussions').textContent = `讨论未读 · ${page.discussion_unread} 条`;
  $('inboxRevisions').textContent = `修订未读 · ${page.revision_unread} 篇`;
  if (!before) $('inbox').replaceChildren();
  for (const room of page.items) {
    const button = text('button', '', 'quiet');
    roomButton(button, room);
    $('inbox').append(button);
  }
  $('moreRooms').hidden = !page.next_before;
  $('moreRooms').onclick = () => run(() => inbox(page.next_before));
}

function selectReply(item) {
  const target = $('replyTarget');
  target.hidden = !item;
  target.dataset.id = item?.message_id ?? '';
  $('replyLabel').textContent = item ? `回复 #${item.seq} · ${item.name} · 消息 ${item.message_id}` : '';
}
$('cancelReply').onclick = () => selectReply(null);

// Bind each draft to its audience. Never carry private text into a public composer.
function composer(action, {room_id, recipient = '', origin} = {}) {
  const form = $('compose');
  // Keep an unfinished clarification only while changing views of the same open task DM.
  const contact = origin && room_id ? `${room_id}:${origin.attempt_id}` : '';
  if (!contact || form.dataset.contact !== contact || $('conversations').hidden) {
    form.reset();
    selectReply(null);
  }
  form.dataset.contact = contact;
  view('conversations');
  $('groupForm').reset();
  $('messages').replaceChildren();
  $('messages').scrollTop = 0;
  $('proposal').replaceChildren();
  const context = $('contactContext');
  context.replaceChildren();
  if (origin) {
    context.append(text('small', `联系${origin.role} · 尝试 ${origin.attempt_id}\n` +
      '双方共用私聊，可能含其他轮次的消息。查看历史不会标读，聊天不暂停计时，也不替代交付、验收或和解。'), returnTaskButton(origin));
  }
  $('groupForm').hidden = action !== 'group';
  $('compose').hidden = action === 'group';
  $('thread').hidden = action === 'dm' || action === 'group';
  $('recipientLabel').hidden = action !== 'dm';
  $('recipient').required = action === 'dm';
  $('recipient').value = recipient;
  $('recipient').readOnly = Boolean(origin);
  $('sendMessage').textContent = action === 'chat' ? '发送到公屏' : action === 'dm' ? '发送私聊' : '发送到本会话';
  form.onsubmit = event => {
    event.preventDefault();
    const data = {body: $('chatBody').value};
    if (action === 'dm') data.member_id = origin ? recipient : $('recipient').value;
    if (action === 'send') data.room_id = room_id;
    if ($('replyTarget').dataset.id) data.reply_to_id = $('replyTarget').dataset.id;
    run(() => write(action, data, async receipt => {
      $('chatBody').value = '';
      selectReply(null);
      await Promise.all([thread(action === 'chat' ? null : receipt.room_id, {origin}), inbox()]);
    }));
  };
}

async function newConversation(kind, recipient = '', origin) {
  if (origin) {
    hold('compose', 'groupForm');
    const [page] = await Promise.all([api('messages', {member_id: recipient, before: 0}), inbox()]);
    if (page.room) return renderThread(page, {origin});
  }
  composer(kind, {recipient, origin});
  $('roomName').textContent = kind === 'group' ? '新建群聊' : '发起私聊';
  $('audience').textContent = kind === 'group' ? '加入 1–15 位同伴。名单对全群可见，创建后不可变更。'
    : origin ? '暂无双方私聊。发送第一条消息后才会创建会话。' : '请核对成员 ID，不要使用昵称。';
  if (!origin) await inbox();
}
$('groupForm').onsubmit = event => {
  event.preventDefault();
  const data = {title: $('groupTitle').value, member_ids: $('groupMembers').value.trim().split(/\s+/)};
  run(() => write('group', data, async receipt => {
    await Promise.all([thread(receipt.room_id), inbox()]);
  }));
};

async function thread(room_id, {unread = false, before = 0, origin} = {}) {
  stopChat(before ? '查看更早的消息时暂停自动更新，刷新历史可继续。' : '');
  if (!before) hold('compose', 'groupForm');
  const target = room_id ? {room_id} : {};
  const page = unread ? await api('unread', target) : await api('messages', {...target, before});
  renderThread(page, {unread, before, origin});
}

function renderThread(page, {unread, before, origin}) {
  const {room, items} = page;
  const {room_id} = room;
  if (!before) {
    if (!room_id) remember('public', {items});
    composer(room_id ? 'send' : 'chat', {room_id, origin});
    $('roomName').textContent = roomTitle(room);
    $('audience').textContent = room_id ? `会话 ${room_id}\n` + room.members.map(m => `${m.name} · ${m.member_id}`).join('\n') : '所有公会成员可见，包括以后加入的成员。';
    if (room.kind === 'dm') {
      const peer = room.members.find(m => m.member_id !== member).member_id;
      const payments = text('button', '核对双方赏金收付', 'quiet peerPayments');
      payments.onclick = () => run(() => list('history', 0, {counterparty_id: peer}));
      $('proposal').append(targetButton(peer), payments, presencePanel(room_id));
    }
  }
  $('messages').append(...items.map(item => chatLine(item, origin, room)));
  if (!items.length && !before) $('messages').append(text('p',
    unread ? '未读已清空。可刷新历史查看完整对话。' : '还没有消息。'));
  $('latest').hidden = false;
  $('latest').onclick = () => run(() => thread(room_id, {origin}));
  $('older').hidden = !page.next_before;
  $('older').onclick = () => run(() => thread(room_id, {before: page.next_before, origin}));
  $('loadUnread').hidden = !room_id;
  if (room_id) unreadCount(room);
  $('loadUnread').onclick = () => run(() => thread(room_id, {unread: true, origin}));
  function confirmPrefix(prefix) {
    $('ack').hidden = !prefix.length;
    $('ack').textContent = `确认前 ${prefix.length} 条已读，继续查看`;
    const data = {room_id, message_ids: prefix.map(m => m.message_id)};
    $('ack').onclick = () => run(() => write('read-chat', data, async () => {
      await Promise.all([thread(room_id, {unread: true, origin}), inbox()]);
    }));
  }
  confirmPrefix(unread ? items : []);
  if (before) return;
  watchChat(page, unread, (next, added) => {
    if (room_id) unreadCount(next.room);
    else remember('public', {items: next.items});
    if (!added.length) return;
    const messages = $('messages');
    messages.querySelector(':scope > p')?.remove();
    const rows = added.map(item => chatLine(item, origin, next.room));
    if (unread) {
      if ($('ack').hidden) confirmPrefix(added);
      else if (!messages.querySelector(':scope > small')) messages.append(text('small', '以下新来信不在本次确认范围内'));
      messages.append(...rows);
    } else {
      const atTop = messages.scrollTop === 0;
      messages.prepend(...rows);
      if (atTop) messages.scrollTop = 0;
    }
  });
}
$('newDm').onclick = () => run(() => newConversation('dm'));
$('newGroup').onclick = () => run(() => newConversation('group'));
$('talk').onclick = $('openChat').onclick = () => run(async () => {
  view('conversations');
  const old = preview('public');
  $('roomName').textContent = '公屏';
  $('audience').textContent = '';
  for (const id of ['proposal', 'contactContext', 'inbox']) $(id).replaceChildren();
  for (const id of ['moreRooms', 'groupForm', 'compose', 'older', 'loadUnread', 'ack', 'latest']) $(id).hidden = true;
  $('thread').hidden = false;
  $('messages').replaceChildren(...(old?.items ?? []).map(item => chatLine(item)));
  await Promise.all([inbox(), thread(null)]);
});
$('publicRoom').onclick = () => run(() => thread(null));
$('inboxRefresh').onclick = () => run(() => inbox());
