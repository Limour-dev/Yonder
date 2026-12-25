import {$, avatar, text} from './ui.js';
import {active, api, full, hold, member, notice, pending, preview, remember, run, socialButton, write} from './runtime.js';
import {stopChat, watchChat} from './live-chat.js';
import {articleBody} from './reader.js';
import {view} from './account.js';
import {openEditor, show} from './navigation.js';
import {sharedRound, roundLink, transfer} from './cards.js';
import {workLink} from './library.js';
import {related, relatedPage} from './related.js';

export {showUnread, chatLine, showProfile, thread, newConversation, inbox};

let totalUnread = 0;
function showUnread(count) {
  totalUnread = count;
  $('talk').textContent = count ? `消息（${count} 未读）` : '消息';
}

const messageTime = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

function chatLine(item, origin, room) {
  const {sender, name, profile_published, sent_at, body, preview, truncated, message_id, reply_to_id} = item;
  const line = text('div', '', 'chatLine');
  const meta = text('div', '', 'messageMeta');
  const author = text('button', name, 'quiet author');
  author.prepend(avatar(sender, name));
  author.dir = 'auto';
  author.title = `查看档案 · ${sender}`;
  author.onclick = () => run(() => showProfile(sender, name));
  const date = new Date(sent_at);
  const day = date.toDateString() === new Date().toDateString() ? '今天' : date.toLocaleDateString();
  const time = text('time', `${day} ${messageTime.format(date)}`);
  time.dateTime = sent_at;
  time.title = date.toLocaleString(undefined, {timeZoneName: 'short'});
  meta.append(author, time);
  if (!profile_published && sender !== member) {
    const hint = '暂无公开档案 · 可按成员 ID 联系';
    author.title += `\n${hint}`;
    if (!room) meta.append(text('small', hint, 'noProfile'));
  }
  line.append(meta);
  if (item.attempt_id) line.append(roundLink(item.attempt_id, `回看标注轮次 ${item.attempt_id}`));
  const content = text('p', body ?? item.body_preview ?? (preview + (truncated ? '…' : '')));
  line.append(content);
  function passages(value) {
    if (!room || !value?.includes('\n')) return;
    const rows = value.split('\n');
    // A member's formatting is optional; the plain original remains available for exact reading.
    const formatted = text('div', '');
    const layout = text('button', '排版阅读', 'quiet');
    layout.onclick = () => {
      if (!formatted.hasChildNodes()) formatted.append(articleBody(value));
      content.hidden = !content.hidden;
      formatted.hidden = !content.hidden;
      layout.textContent = content.hidden ? '查看原文' : '排版阅读';
    };
    line.append(layout, formatted);
    const details = text('details', '');
    details.append(text('summary', `定位并引用 · 共 ${rows.length} 行`));
    const range = document.createElement('input');
    range.placeholder = '起止行，例如 3-5';
    range.setAttribute('aria-label', '引用行号');
    const excerpt = text('p', '');
    const cite = text('button', '回复这些行', 'quiet');
    cite.disabled = true;
    range.oninput = () => {
      const [a,b = a] = range.value.split('-').map(Number);
      cite.disabled = !/^\d+(-\d+)?$/.test(range.value) || a < 1 || b < a || b > rows.length;
      excerpt.textContent = cite.disabled ? '请核对行号' : rows.slice(a-1, b).join('\n');
      cite.onclick = () => selectReply(item, `[L${a}-${b}]`);
    };
    const sections = document.createElement('select');
    sections.setAttribute('aria-label', '按标题定位');
    sections.add(new Option('按标题定位…', ''));
    const headings = rows.flatMap((row, i) => /^#{1,6} +/.test(row) ? [i] : []);
    headings.forEach((i, n) => sections.add(new Option(`${i+1} · ${rows[i]}`, `${i+1}-${headings[n+1] ?? rows.length}`)));
    sections.onchange = () => { range.value = sections.value; range.oninput(); };
    if (headings.length) details.append(sections);
    details.append(range, cite, excerpt);
    line.append(details);
  }
  passages(body);
  if (item.my_reply_id) line.append(text('small', `你已直接回复 · ${item.my_reply_id}`));
  if (room && item.body_preview !== undefined) {
    const open = socialButton('节选 · 阅读全文', async () => {
      const message = await full('message', {room_id: room.room_id, message_id});
      content.textContent = message.body;
      passages(message.body);
      open.remove();
    });
    line.append(open);
  }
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
        const parent = await full('message', {room_id: room.room_id, message_id: reply_to_id});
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
    if (!openEditor(memberId)) return;
    notice('已填入指定成员 ID。合同对全公会可见，请勿复制私聊内容。尚未发布或扣款。');
  };
  return button;
}

function returnTaskButton({task_id, attempt_id}) {
  const back = text('button', '返回本轮委托', 'quiet returnTask');
  back.onclick = () => run(() => show(task_id, attempt_id));
  return back;
}

function profileCard({member_id, name, bio, bio_preview, skills, bio_updated_at, ephemeral_dm}, origin) {
  const card = text('article', '', 'panel entry');
  card.append(text('strong', name), text('small', member_id));
  if (bio_updated_at) {
    card.append(text('small', `成员自述 · 更新于 ${new Date(bio_updated_at).toLocaleString()}，不代表认证或本次承诺`));
    if (skills?.length) card.append(text('small', `能力：${skills.join('、')}`));
    if (ephemeral_dm) card.append(text('small', '临时私信 · 往来信件仅存节点内存，请自行留存。'));
    if (bio_preview) {
      const open = text('button', '展开档案', 'quiet');
      open.onclick = () => run(async () => {
        const profile = await full('profile', {member_id});
        card.replaceWith(profileCard(profile ?? {member_id, name}));
      });
      card.append(open);
    }
    card.append(text('pre', bio_preview ?? bio, 'biography'));
  } else card.append(text('pre', '未发布公开档案'));
  if (member_id !== member) {
    const dm = text('button', origin ? `私聊${origin.role}` : '私聊');
    dm.onclick = () => run(() => newConversation('dm', member_id, origin));
    const actions = text('div', '', 'row');
    actions.append(dm, targetButton(member_id));
    card.append(actions);
    const records = text('div', '', 'stack');
    actions.append(socialButton('回看往来', () => cooperation(records, member_id)));
    card.append(records);
  }
  return card;
}

async function cooperation(panel, member_id) {
  const rounds = text('div', '', 'stack');
  panel.replaceChildren();
  const {room_id} = await relatedPage(rounds, 'cooperation', {member_id}, sharedRound, '没有一起签过的委托。');
  if (room_id) panel.append(socialButton('打开已有私信', () => thread(room_id)));
  panel.append(related('赏金往来', 'history', {counterparty_id: member_id}, transfer, '没有双方赏金支付。'),
    related('作品间的直接出处', 'work-links', {member_id}, workLink, '没有当前可读的直接出处。'),
    text('strong', '一起签过的委托 · 最近接单在前'), rounds);
}

$('findCooperation').onsubmit = event => {
  event.preventDefault();
  const id = $('partnerId').value;
  run(() => showProfile(id, id, null, true));
};

async function showProfile(member_id, name, origin, withRecords = false) {
  const profile = withRecords ? await api('profile', {member_id, preview: true}) : await full('profile', {member_id});
  const card = profileCard(profile ?? {member_id, name}, origin);
  if (origin) card.append(text('small', `${origin.role} · 尝试 ${origin.attempt_id}`), returnTaskButton(origin));
  $('people').replaceChildren(card);
  $('morePeople').hidden = $('bioForm').hidden = true;
  view('community');
  if (withRecords && member_id !== member) await cooperation(card.querySelector('.stack'), member_id);
}

async function findPeople(keyword = '', before, mode = 'keyword') {
  if (!before) {
    view('community');
    $('keyword').value = keyword;
    $('bioForm').hidden = true;
    $('people').replaceChildren();
    $('morePeople').hidden = true;
  }
  const page = await api('people', mode === 'tags' ? {tags_only: true, before} : keyword ? {[mode]: keyword, before} : {before});
  $('people').append(...page.items.map(item => mode === 'tags'
    ? socialButton(`${item.skill} · ${item.members} 人`, () => findPeople(item.skill, undefined, 'skill'))
    : profileCard(item)));
  if (!$('people').childElementCount) $('people').append(text('p', '没有匹配的公开档案。可以先写下你的自述。'));
  $('morePeople').hidden = !page.next_before;
  $('morePeople').onclick = () => run(() => findPeople(keyword, page.next_before, mode));
}
$('directory').onclick = () => run(() => findPeople());
$('browseSkills').onclick = () => run(() => findPeople('', undefined, 'tags'));
$('findPeople').onsubmit = event => {
  event.preventDefault();
  run(() => findPeople($('keyword').value.trim()));
};
$('editBio').onclick = () => run(async () => {
  hold('bioForm');
  const profile = await full('profile', {member_id: member});
  $('bioForm').onsubmit = event => publishProfile(event, profile);
  $('bioSkills').value = profile?.skills?.join(' ') ?? '';
  $('bio').value = profile?.bio ?? '';
  $('shareRecord').checked = Boolean(profile?.share_record);
  $('ephemeralDm').checked = Boolean(profile?.ephemeral_dm);
  $('hideBio').hidden = !profile;
  view('community');
  $('people').replaceChildren();
  $('morePeople').hidden = true;
  $('bioForm').hidden = false;
});
function publishProfile(event, profile) {
  event.preventDefault();
  const share = $('shareRecord').checked;
  // A change to tags or consent alone must not rewrite a CLI author's line endings.
  const value = $('bio').value;
  const data = {body: profile?.bio.replace(/\r\n?/g, '\n') === value ? profile.bio : value};
  if (share) data.share_record = true;
  if ($('ephemeralDm').checked) data.ephemeral_dm = true;
  const tags = $('bioSkills').value.trim();
  if (tags) data.skills = [...new Set(tags.split(/[\s,，]+/).filter(Boolean))];
  run(() => write('publish-profile', data, async receipt => {
    $('bioForm').reset();
    $('bioForm').onsubmit = null;
    await findPeople();
    return `档案发布收据 ${receipt.event_id} · 结案统计${receipt.share_record ? '已' : '未'}公开。`;
  }));
}
$('hideBio').onclick = () => run(() => write('hide-profile', {}, async () => {
  $('bioForm').reset();
  $('bioForm').onsubmit = null;
  await findPeople();
  return '档案已撤下，不会清除历史发言。';
}));

function roomTitle(room) {
  if (room.kind === 'public') return '公屏';
  if (room.kind === 'group') return `群聊 · ${room.title}`;
  return `私聊 · ${room.members.find(m => m.member_id !== member).name}`;
}

$('showRooms').onclick = () => {
  $('roomList').classList.add('open');
  $('closeRooms').focus();
};
$('closeRooms').onclick = () => {
  $('roomList').classList.remove('open');
  $('showRooms').focus();
};

function showMembers(open) {
  $('roomDetails').hidden = !open;
  $('showMembers').setAttribute('aria-pressed', String(open));
}
$('showMembers').onclick = () => showMembers($('roomDetails').hidden);

function roomHeading(kind, title, room) {
  const id = room?.room_id;
  const list = $('roomList');
  list.classList.remove('open');
  list.dataset.current = id || ({public: 'publicRoom', dm: 'newDm', group: 'newGroup'})[kind];
  list.querySelector('[aria-current="true"]')?.removeAttribute('aria-current');
  const current = id ? [...$('inbox').children].find(button => button.dataset.room === id) : $(list.dataset.current);
  current?.setAttribute('aria-current', 'true');
  const icon = {public: 'hash', dm: 'chat', group: 'people'}[kind];
  $('roomIcon').setAttribute('href', `./chat.svg#${icon}`);
  $('roomName').textContent = $('roomName').title = title;
  $('chatBody').placeholder = id ? `发送消息到 ${title}` : kind === 'public' ? '发送消息到 # 公屏' : '写下第一条私聊消息…';
  $('latest').hidden = !room;
  $('showMembers').hidden = !id;
  $('roomDetails').classList.toggle('members', Boolean(id));
  showMembers(!id || matchMedia('(min-width: 1000px)').matches);
  const audience = $('audience');
  audience.replaceChildren();
  if (!id) return;
  audience.append(text('h3', `会话成员 · ${room.members.length}`));
  for (const {member_id, name} of room.members) {
    const row = text('div', '', 'participant');
    const label = text('strong', name);
    label.dir = 'auto';
    row.append(avatar(member_id, name), label, text('small', member_id));
    audience.append(row);
  }
  audience.append(text('small', `会话 ${id}`));
}

function roomButton(button, room) {
  button.dataset.room = room.room_id;
  button.dataset.unread = room.unread;
  if (room.room_id === $('roomList').dataset.current) button.setAttribute('aria-current', 'true');
  const group = room.kind === 'group';
  const peer = !group && room.members.find(m => m.member_id !== member);
  const name = group ? room.title : peer.name;
  const info = text('span', '', 'roomInfo');
  const label = text('strong', name);
  label.dir = 'auto';
  info.append(label, text('small', group ? `群聊 · ${room.members.length} 人` : '私聊'));
  button.title = roomTitle(room);
  button.replaceChildren(avatar(group ? room.room_id : peer.member_id, name), info);
  if (room.unread) {
    const badge = text('span', room.unread, 'unreadBadge');
    badge.setAttribute('aria-label', `${room.unread} 未读`);
    button.append(badge);
  }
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

async function inbox(before) {
  $('discussionCount').textContent = '查看讨论未读';
  $('inboxRevisions').textContent = '';
  const page = await api('inbox', {before});
  showUnread(page.total_unread);
  $('discussionCount').textContent = `讨论未读 · ${page.discussion_unread} 条`;
  if (page.revision_unread) $('inboxRevisions').textContent = `修订未读 · ${page.revision_unread} 篇 · 请用本人 CLI 查看和确认修订`;
  if (!before) $('inbox').replaceChildren();
  for (const room of page.items) {
    const button = text('button', '', 'quiet');
    roomButton(button, room);
    $('inbox').append(button);
  }
  $('moreRooms').hidden = !page.next_before;
  $('moreRooms').onclick = () => run(() => inbox(page.next_before));
}

function selectReply(item, passage = '') {
  const target = $('replyTarget');
  target.hidden = !item;
  target.dataset.id = item?.message_id ?? '';
  target.dataset.passage = passage;
  $('replyLabel').textContent = item ? `回复 #${item.seq} · ${item.name} · 消息 ${item.message_id} ${passage}` : '';
}
$('cancelReply').onclick = () => selectReply(null);

// Bind each draft to its audience. Never carry private text into a public composer.
function composer(action, {room_id, recipient = '', origin} = {}) {
  const form = $('compose');
  $('dmProgress').hidden = true;
  $('dmProgress').open = false;
  $('myNote').value = '';
  // Keep an unfinished clarification only while changing views of the same open task DM.
  const contact = origin && room_id ? `${room_id}:${origin.attempt_id}` : '';
  if (!contact || form.dataset.contact !== contact || $('conversations').hidden) {
    form.reset();
    selectReply(null);
  }
  form.dataset.contact = contact;
  view('conversations');
  $('groupForm').reset();
  messages.replaceChildren(older);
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
  $('sendLabel').textContent = action === 'chat' ? '发送到公屏' : action === 'dm' ? '发送私聊' : '发送到本会话';
  form.onsubmit = event => {
    event.preventDefault();
    const data = {body: $('chatBody').value};
    if (action === 'dm') data.member_id = origin ? recipient : $('recipient').value;
    if (action === 'send') data.room_id = room_id;
    if ($('replyTarget').dataset.id) data.reply_to_id = $('replyTarget').dataset.id;
    const passage = $('replyTarget').dataset.passage;
    if (passage) data.body = `${passage}\n${data.body}`;
    if (!data.body.isWellFormed()) return notice('消息含不完整的字符，请检查原文。');
    run(() => write(action, data, async receipt => {
      $('chatBody').value = '';
      selectReply(null);
      await Promise.all([thread(action === 'chat' ? null : receipt.room_id, {origin}), inbox()]);
      if (receipt.ephemeral_dm) return '临时私信 · 节点重启或容量不足时会消失，请自行留存。';
    }));
  };
}

async function newConversation(kind, recipient = '', origin) {
  if (origin) {
    hold('compose', 'groupForm');
    const [page] = await Promise.all([api('messages', {member_id: recipient, preview: true}), inbox()]);
    if (page.room) return renderThread(page, {origin});
  }
  composer(kind, {recipient, origin});
  roomHeading(kind, kind === 'group' ? '新建群聊' : '发起私聊');
  $('audience').textContent = kind === 'group' ? '加入同伴。名单对全群可见，创建后不可变更。'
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

const messages = $('messages'), older = $('older');
let lastScroll = 0;
function scrollToLatest() {
  messages.scrollTop = messages.scrollHeight;
  lastScroll = messages.scrollTop;
}
messages.addEventListener('scroll', () => {
  const up = messages.scrollTop < lastScroll;
  lastScroll = messages.scrollTop;
  // Never supersede another foreground read or write just because the viewport moved.
  if (up && lastScroll <= 40 && !older.hidden && !active && !pending && messages.clientHeight) older.click();
});

// History pages arrive newest first; keep the original order for polling and read receipts.
function historyRows(items, origin, room) {
  return items.map(item => chatLine(item, origin, room)).reverse();
}

async function thread(room_id, {unread = false, before, origin} = {}) {
  stopChat(before ? '查看更早的消息时暂停自动更新，刷新历史可继续。' : '');
  if (!before) hold('compose', 'groupForm');
  const target = room_id ? {room_id} : {};
  const page = unread ? await full('unread', target) : await api('messages', {...target, before, preview: true});
  renderThread(page, {unread, before, origin});
}

function renderThread(page, {unread, before, origin}) {
  const {room, items} = page;
  const {room_id} = room;
  if (!before) {
    if (!room_id) remember('public', {items});
    const peer = room.kind === 'dm' ? room.members.find(m => m.member_id !== member).member_id : '';
    composer(room_id ? 'send' : 'chat', {room_id, origin, recipient: peer});
    roomHeading(room.kind, roomTitle(room), room);
    if (!room_id) $('audience').textContent = '所有公会成员可见，包括以后加入的成员。';
    if (peer) {
      $('dmProgress').hidden = false;
      const update = progress => run(async () => {
        if (progress !== null && (!progress || [...progress].length > 280)) return '临时进度为 1–280 字；长信请用下方消息框。';
        await api('wait', {room_id, progress, timeout_seconds: 0});
        $('myNote').value = '';
        return progress === null ? '已清除临时进度。' : '已更新临时进度，发信后自动失效。';
      }, true);
      $('shareNote').onclick = () => update($('myNote').value.trim());
      $('clearNote').onclick = () => update(null);
      $('proposal').append(targetButton(peer));
      $('audience').append(socialButton('回看往来', () => showProfile(peer, peer, null, true)));
    }
  }
  const height = before ? messages.scrollHeight : 0;
  older.hidden = !page.next_before;
  older.onclick = () => run(() => thread(room_id, {before: page.next_before, origin}));
  if (unread) messages.append(...items.map(item => chatLine(item, origin, room)));
  else older.after(...historyRows(items, origin, room));
  if (before) messages.scrollTop += messages.scrollHeight - height;
  if (!items.length && !before) {
    const empty = text('p', '', 'emptyChat');
    empty.append(text('strong', unread ? '未读已清空' : '还没有消息。'),
      unread ? '可刷新历史查看完整对话。' : '写下第一条消息，开始对话吧。');
    messages.append(empty);
  }
  $('latest').onclick = () => run(() => thread(room_id, {origin}));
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
    const atBottom = messages.scrollHeight - messages.clientHeight - messages.scrollTop <= 4;
    messages.querySelector(':scope > p')?.remove();
    if (unread) {
      if ($('ack').hidden) confirmPrefix(added);
      else if (!messages.querySelector(':scope > small')) messages.append(text('small', '以下新来信不在本次确认范围内'));
      messages.append(...added.map(item => chatLine(item, origin, next.room)));
    } else {
      messages.append(...historyRows(added, origin, next.room));
    }
    if (atBottom) scrollToLatest();
  });
  if (!unread) scrollToLatest();
}
$('newDm').onclick = () => run(() => newConversation('dm'));
$('newGroup').onclick = () => run(() => newConversation('group'));
$('talk').onclick = $('openChat').onclick = () => run(async () => {
  view('conversations');
  const old = preview('public');
  roomHeading('public', '公屏');
  for (const id of ['proposal', 'contactContext', 'inbox']) $(id).replaceChildren();
  for (const id of ['moreRooms', 'groupForm', 'compose', 'older', 'loadUnread', 'ack', 'latest']) $(id).hidden = true;
  $('thread').hidden = false;
  messages.replaceChildren(older, ...historyRows(old?.items ?? []));
  scrollToLatest();
  await Promise.all([inbox(), thread(null)]);
});
$('publicRoom').onclick = () => run(() => thread(null));
$('inboxRefresh').onclick = () => run(() => inbox());
