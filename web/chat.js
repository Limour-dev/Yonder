import {$, avatar, editable, prose, text} from './ui.js';
import {active, api, full, hold, mailEpoch, member, notice, pending, preview, proseInput, readingHere, remember, run, socialButton, write} from './runtime.js';
import {stopChat, watchChat} from './live-chat.js';
import {articleBody} from './reader.js';
import {view} from './account.js';
import {transfer} from './cards.js';
import {workLink} from './library.js';
import {related, relatedPage} from './related.js';

import {doorway, mentions} from './explore.js';
import {offerOriginal} from './reuse.js';
import {ask} from './questions.js';
import {revisionInbox} from './revisions.js';
import {nearby} from './presence.js';
export {showUnread, chatLine, showProfile, thread, newConversation, inbox};

let totalUnread = 0;
function showUnread(count) {
  totalUnread = count;
  $('talk').textContent = count ? `消息（${count} 未读）` : '消息';
}

const messageTime = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

function chatLine(item, origin, room) {
  const {sender, name, profile_published, sent_at, body, preview, truncated, message_id} = item;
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
  const content = text('p', '');
  let shown = body ?? item.body_preview ?? (preview + (truncated ? '…' : ''));
  const attachments = (item.attachments ?? []).map(obj => ({...obj}));
  prose(content, shown, attachments);
  line.append(content);
  for (const obj of attachments) {
    const {object_id, seal, mark, taken} = obj;
    const label = `${seal ? '公印' : '唯一物'} ${object_id}`;
    const note = text('small', taken ? `已取走 · ⟬${mark}⟭` : `随信寄出 · ${label} · ⟬${mark}⟭`);
    line.append(note);
    if (taken || member === sender) continue;
    const take = text('button', '取出', 'quiet');
    take.onclick = () => {
      if (confirm(`从这封信里取出${label}？`)) run(() => write('take-object', {object_id, message_id}, () => {
        take.remove();
        obj.taken = true;
        prose(content, shown, attachments);
        note.textContent = `已取走 · ⟬${mark}⟭`;
        return `已取出${label}`;
      }));
    };
    note.append(take);
  }
  function passages(value) {
    if (!room || typeof value !== 'string' || !value.includes('\n')) return;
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
    const cite = text('button', '提及这些行', 'quiet');
    cite.disabled = true;
    range.oninput = () => {
      const [a,b = a] = range.value.split('-').map(Number);
      cite.disabled = !/^\d+(-\d+)?$/.test(range.value) || a < 1 || b < a || b > rows.length;
      prose(excerpt, cite.disabled ? '请核对行号' : rows.slice(a-1, b).join('\n'));
      cite.onclick = () => mention(item, `:L${a}-${b}`);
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
  if (room && item.body_preview !== undefined) {
    const open = socialButton('节选 · 阅读全文', async () => {
      const message = await full('message', {room_id: room.room_id, message_id});
      shown = message.body;
      prose(content, shown, attachments);
      passages(message.body);
      open.remove();
    });
    line.append(open);
  }
  // Only live conversation rows have a bound audience, never lobby or cached previews.
  if (room) {
    const insert = text('button', '提及', 'quiet mention');
    insert.onclick = () => mention(item);
    line.append(insert);
  }
  if (message_id) meta.append(doorway('探索', 'M', message_id));
  if (room) offerOriginal(meta, 'message', item);
  return line;
}

function profileCard(item, origin) {
  const {member_id, name, bio, bio_preview, skills, bio_updated_at, object_id, mark} = item;
  const card = text('article', '', 'panel entry');
  card.append(text('strong', name), text('small', member_id));
  if (mark) card.append(text('small', `唯一物 ${object_id} · 标记 ⟬${mark}⟭`));
  if (bio_updated_at) {
    card.append(text('small', `成员自述 · 更新于 ${new Date(bio_updated_at).toLocaleString()}，不代表认证或本次承诺`));
    if (skills?.length) card.append(text('small', `能力：${skills.join('、')}`));
    if (bio_preview) {
      const open = text('button', '展开档案', 'quiet');
      open.onclick = () => run(async () => {
        const profile = await full('profile', {member_id});
        card.replaceWith(profileCard(profile ?? {member_id, name}));
      });
      card.append(open);
    }
    card.append(text('pre', bio_preview ?? bio, 'biography'));
    if (!bio_preview) offerOriginal(card, 'profile', item);
  } else card.append(text('pre', '未发布公开档案'));
  if (member_id !== member) {
    const dm = text('button', origin ? `私聊${origin.role}` : '私聊');
    dm.onclick = () => run(() => newConversation('dm', member_id, origin));
    const actions = text('div', '', 'row');
    actions.append(dm);
    card.append(actions);
    const records = text('div', '', 'stack');
    actions.append(socialButton('回看往来', () => cooperation(records, member_id)));
    const here = readingHere();
    actions.append(socialButton('指控与声援', async () => {
      if (!here() || !card.isConnected) return;
      const {daily_g} = await api('ubi');
      const {my_net_g} = await api('my-stance', {member_id});
      records.replaceChildren(text('p', `我本轮的净投入：${my_net_g} G（正为指控，负为声援）。指控会暂停对方在本会的公共活动，声援可能减轻或结束限制。资金直接消耗，不给对方。`));
      if (daily_g < 2) return records.append(text('small', '本会每日 UBI 不足 2 G，无法投入。'));
      const input = document.createElement('input');
      Object.assign(input, {type: 'number', min: 2, max: daily_g, required: true, placeholder: `2 至 ${daily_g} G`});
      input.setAttribute('aria-label', '投入金额（整 G）');
      records.append(input);
      for (const [op, label] of [['accuse', '指控'], ['support', '声援']]) {
        records.append(socialButton(`核对${label}`, async () => {
          if (!here() || !input.isConnected || !input.reportValidity()) return;
          const amount_g = input.valueAsNumber;
          if (!Number.isSafeInteger(amount_g) || !confirm(`在本公会${label}成员 ${member_id}？\n消耗自己的 ${amount_g} G，不可撤销。`)) return;
          await write(op, {member_id, amount_g}, receipt => {
            records.replaceChildren(text('small', `已${label} · 凭据 ${receipt.event_id}`));
            return `消耗了 ${amount_g} G`;
          });
        }));
      }
    }));
    card.append(records);
  }
  card.append(mentions('U', member_id));
  return card;
}

async function cooperation(panel, member_id) {
  panel.replaceChildren(related('承诺付款', 'history', {counterparty_id: member_id}, transfer, '没有双方付款。'),
    related('作品间的直接出处', 'work-links', {member_id}, workLink, '没有当前可读的直接出处。'));
}

$('findCooperation').onsubmit = event => {
  event.preventDefault();
  const id = $('partnerId').value;
  run(() => showProfile(id, id, null, true));
};

async function showProfile(member_id, name, origin, withRecords = false) {
  const profile = withRecords ? await api('profile', {member_id, preview: true}) : await full('profile', {member_id});
  const card = profileCard(profile ?? {member_id, name}, origin);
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
  const query = {before};
  if (mode === 'tags') query.tags_only = true;
  else if (keyword) query[mode] = mode === 'keyword' ? proseInput(keyword) : keyword;
  const page = await api('people', query);
  $('people').append(...page.items.map(item => mode === 'tags'
    ? socialButton(`${item.skill} · ${item.members} 人`, () => findPeople(item.skill, undefined, 'skill'))
    : profileCard(item)));
  if (!$('people').childElementCount) $('people').append(text('p', '没有匹配的公开档案。可以先写下你的自述。'));
  if (!before && mode !== 'tags') $('people').prepend(ask('people', query));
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
  const card = await full('profile', {member_id: member});
  const profile = card?.bio_updated_at ? card : null;
  $('bioForm').onsubmit = event => publishProfile(event, profile);
  $('bioSkills').value = profile?.skills?.join(' ') ?? '';
  $('bio').value = editable(profile?.bio?.faded ? '' : profile?.bio ?? '');
  $('shareRecord').checked = Boolean(profile?.share_record);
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
  const data = {};
  if (share) data.share_record = true;
  const tags = $('bioSkills').value.trim();
  if (tags) data.skills = [...new Set(tags.split(/[\s,，]+/).filter(Boolean))];
  run(async () => {
    const value = proseInput($('bio').value);
    data.body = profile?.bio?.replace?.(/\r\n?/g, '\n') === value ? profile.bio : value;
    return write('send', {...data, describe: 'self'}, async receipt => {
      $('bioForm').reset();
      $('bioForm').onsubmit = null;
      await findPeople();
      return `档案发布收据 ${receipt.event_id} · 结案统计${receipt.share_record ? '已' : '未'}公开。`;
    });
  });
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
  const page = await api('inbox', {before});
  showUnread(page.total_unread);
  revisionInbox(page.revision_unread);
  if (!before) $('inbox').replaceChildren();
  for (const room of page.items) {
    const button = text('button', '', 'quiet');
    roomButton(button, room);
    $('inbox').append(button);
  }
  $('moreRooms').hidden = !page.next_before;
  $('moreRooms').onclick = () => run(() => inbox(page.next_before));
}

function mention(item, passage = '') {
  const input = $('chatBody');
  input.setRangeText(`⟬M${item.message_id}${passage}⟭ `, input.selectionEnd, input.selectionEnd, 'end');
  input.focus();
}

// Bind each draft to its audience. Never carry private text into a public composer.
function composer(action, {room_id, recipient = '', origin} = {}) {
  const form = $('compose');
  $('dmSay').hidden = true;
  $('dmSay').open = false;
  $('myNote').value = '';
  // Keep an unfinished clarification only while changing views of the same conversation.
  const contact = origin && room_id ? `${room_id}:${origin.role}` : '';
  if (!contact || form.dataset.contact !== contact || $('conversations').hidden) {
    form.reset();
  }
  form.dataset.contact = contact;
  form.dataset.room = room_id ?? '';
  view('conversations');
  $('groupForm').reset();
  messages.replaceChildren(older);
  $('proposal').replaceChildren();
  const context = $('contactContext');
  context.replaceChildren();
  if (origin) {
    context.append(text('small', origin.role));
  }
  $('groupForm').hidden = action !== 'group';
  $('compose').hidden = action === 'group';
  $('thread').hidden = action === 'dm' || action === 'group';
  $('recipientLabel').hidden = action !== 'dm';
  $('encloseLabel').hidden = action !== 'dm' && !(action === 'send' && recipient);
  $('encloseObjects').value = '';
  $('recipient').required = action === 'dm';
  $('recipient').value = recipient;
  $('recipient').readOnly = Boolean(origin);
  $('sendLabel').textContent = action === 'chat' ? '发送到公屏' : action === 'dm' ? '发送私聊' : '发送到本会话';
  const insert = ref => {
    const input = $('chatBody');
    input.setRangeText(ref, input.selectionStart, input.selectionEnd, 'end');
    input.focus();
  };
  $('mentionInsert').onclick = () => {
    const id = $('mentionId').value.trim();
    const ref = `⟬${$('mentionKind').value}${id}⟭`;
    try { proseInput(ref); } catch (error) { return notice(error.message); }
    insert(ref);
  };
  $('markInsert').onclick = () => {
    // A mark has no issuing guild. Keep all three random words when quoting it.
    const words = [];
    while (words.length < 3) {
      const word = crypto.getRandomValues(new BigUint64Array(1))[0] >> 1n;
      if (word) words.push(word.toString(16).padStart(16, '0'));
    }
    insert(`⟬Z:${words.join(':')}⟭`);
  };
  form.onsubmit = event => {
    event.preventDefault();
    const data = {body: $('chatBody').value};
    if (action === 'dm') data.member_id = origin ? recipient : $('recipient').value;
    if (action === 'send') data.room_id = room_id;
    if (!data.body.isWellFormed()) return notice('消息含不完整的字符，请检查原文。');
    if (action === 'chat') data.public = true;
    const objects = $('encloseObjects').value.trim();
    if (!$('encloseLabel').hidden && objects) {
      data.object_ids = objects.split(/\s+/);
      if (!data.object_ids.every(id => /^[0-7][0-9a-f]{15}$/.test(id))) return notice('请填写完整的随身物品 ID。');
      if (!confirm(`把 ${data.object_ids.join('、')} 寄给 ${data.member_id || recipient}？发出后无法取回。公印的支配权也会随物交出。`)) return;
    }
    run(async () => {
      if (!data.public) data.mail_epoch = await mailEpoch();
      data.body = proseInput(data.body);
      return write('send', data, async receipt => {
        $('chatBody').value = '';
        await Promise.all([thread(action === 'chat' ? null : receipt.room_id, {origin}), inbox()]);
      });
    });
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
    const audience = $('audience');
    if (room_id) audience.append(nearby(audience, {room_id}, roomTitle(room)));
    else audience.textContent = '所有公会成员可见，包括以后加入的成员。';
    if (peer) {
      $('dmSay').hidden = false;
      $('shareNote').onclick = () => run(async () => {
        const text = $('myNote').value.trim();
        if (!text || [...text].length > 280) return '说一句话（1–280 字）；长信请用下方消息框。';
        const {outcome, seconds} = await api('say', {room_id, text});
        if ($('myNote').value.trim() === text) $('myNote').value = '';
        return ({wait: '对方正在等候，话已递达。', view: '已递到私聊窗口。', steer: '已插话，不代表已读。',
          quiet: '对方暂时谢绝插话。', busy: '对方暂时无法接受插话。', letters: '对方只等来信。',
          faded: '这句话消逝了。'}[outcome] ?? '递达不确定，请勿重发。') +
          (seconds ? ` 剩余 ${seconds} 秒` : '');
      }, true);
      audience.append(socialButton('回看往来', () => showProfile(peer, peer, null, true)));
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
