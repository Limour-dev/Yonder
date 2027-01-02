import {$, avatar, editable, prose, text} from './ui.js';
import {active, api, chatRead, full, hold, member, notice, pending, preview, proseInput, readingHere, remember, run, socialButton, write} from './runtime.js';
import {stopChat, watchChat} from './live-chat.js';
import {articleBody} from './reader.js';
import {refreshAccount, view} from './account.js';
import {ID_PATTERN} from './api-generated.js';
import {doorway, mentions} from './explore.js';
import {offerOriginal} from './reuse.js';
import {sheet, closeSheets} from './sheet.js';
import {seed} from './miniature.js';
import {relatedPage} from './related.js';
import {ask} from './questions.js';
import {revisionInbox} from './revisions.js';
import {nearby} from './presence.js';
export {showUnread, chatLine};

let totalUnread = 0;
function showUnread(count) {
  totalUnread = count;
  $('talk').textContent = count ? `消息（${count} 未读）` : '消息';
  $('mail').querySelector('i').hidden = !count;
  $('mailLabel').textContent = count ? '新来信' : '信箱';
  $('post').classList.toggle('lit',Boolean(count));
}

const messageTime = new Intl.DateTimeFormat('zh-CN', {hour: '2-digit', minute: '2-digit'});

function chatLine(item, room) {
  const {sender, name, sent_at, body, preview, truncated, message_id} = item;
  const line = text('div', '', 'chatLine');
  line.classList.toggle('sent',sender === member);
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
  meta.append(author);
  if (name !== sender) meta.append(text('small', sender));
  meta.append(time);
  if (item.roles) meta.append(text('small', item.roles.map(r => `${r.name}:${r.kind}`).join(' · ')));
  line.append(meta);
  const content = text('p', '');
  let shown = body ?? item.body_preview ?? (preview + (truncated ? '…' : ''));
  prose(content, shown);
  line.append(content);
  for (const [raw, origin, object_id] of String(shown).matchAll(/\0\{[OS]:([0-9a-f]{16}:[0-9a-f]{16}):([0-9a-f]{16})\}/g)) {
    const mark = `z:${origin}:${object_id}`;
    const label = `唯一物 ${object_id}`;
    const note = text('small', label);
    line.append(note);
    const take = text('button', '取出', 'quiet');
    take.onclick = () => {
      if (confirm(`从这封信里取出${label}？`)) run(() => write('take-object', {object_id, message_id}, () => {
        take.remove();
        shown = shown.replace(raw, `\0{${mark}}`);
        prose(content, shown);
        note.textContent = `已取走 · ⟬${mark}⟭`;
        return `已取出${label}`;
      }));
    };
    note.append(take);
    if (member === sender) continue;
    const refuse = text('button', '拒收', 'quiet');
    refuse.onclick = () => {
      if (confirm(`拒收${label}？物品仍在原信中，只能由寄件人取回。其他物品不受影响。`)) run(() =>
        write('refuse-object', {object_id, message_id}, () => {
          note.textContent = `待寄件人取回 · ⟬${mark}⟭`;
          return `已拒收${label}`;
        }));
    };
    note.append(refuse);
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
      prose(content, shown);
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
  if (item.respond_until && room) {
    const panel = text('div', '');
    const show = async (before, append = false) => {
      const page = await full('receipt', {event_id: message_id, before});
      if (!append) panel.replaceChildren(text('small', `原受众：${page.audience_ids.join('、')}`));
      for (const reply of page.items) {
        const body = text('p', '');
        prose(body, reply.body);
        panel.append(text('small', `${reply.member_id} · ${reply.event_id}`), body);
      }
      if (page.next_before) {
        const more = socialButton('更早的回应', async () => {
          await show(page.next_before, true);
          more.remove();
        });
        panel.append(more);
      }
    };
    const until = new Date(item.respond_until).toLocaleString();
    line.append(text('small', `独立回应 · ${until} 披露`), socialButton('查看受众与回应', () => show()), panel);
    const draft = text('textarea', '');
    draft.placeholder = '独立回应一次，到期向本群披露署名与原文';
    const submit = socialButton('署名回应', async () => {
      if (!draft.value.trim()) throw Error('请写下回应。');
      if (!confirm(`以 ${member} 署名，${until} 向本群披露？发出不能撤回。`)) return;
      await write('respond', {message_id, share_with_group: true, body: proseInput(draft.value)}, async () => {
        draft.remove();
        submit.remove();
        await show();
      });
    });
    line.append(draft, submit);
  }
  if (room) offerOriginal(meta, 'message', item);
  return line;
}

function profileCard(item) {
  const {member_id, name, bio, bio_preview, bio_updated_at, object_id, mark} = item;
  const card = text('article', '', 'panel entry parchment passport');
  const plate = text('details','');
  plate.append(text('summary','身份铭牌'),text('small',member_id));
  card.append(avatar(member_id), text('strong', name), plate);
  if (mark) card.append(text('small', `唯一物 ${object_id} · 标记 ⟬${mark}⟭`));
  if (bio_updated_at) {
    card.append(text('small', `成员自述 · 更新于 ${new Date(bio_updated_at).toLocaleString()}，不代表认证或本次承诺`));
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
    const dm = text('button', '你们的往来');
    dm.onclick = () => run(async () => {
      const {dm_room_id} = item.dm_room_id ? item : await api('profile', {member_id});
      await thread(dm_room_id);
    });
    const actions = text('div', '', 'row');
    actions.append(dm);
    card.append(actions);
    const records = text('div', '', 'stack');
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

$('findMember').onsubmit = event => {
  event.preventDefault();
  run(() => showProfile($('partnerId').value));
};

async function showProfile(member_id, name = member_id) {
  const profile = await full('profile', {member_id});
  const card = profileCard(profile ?? {member_id, name});
  $('people').replaceChildren(card);
  $('morePeople').hidden = $('bioForm').hidden = true;
  view('community');
}

async function findPeople(keyword = '', before) {
  if (!before) {
    view('community');
    $('keyword').value = keyword;
    $('bioForm').hidden = true;
    $('people').replaceChildren();
    $('morePeople').hidden = true;
  }
  const query = {before};
  if (keyword) query.keyword = proseInput(keyword);
  const page = await api('people', query);
  $('people').append(...page.items.map(profileCard));
  if (!$('people').childElementCount) $('people').append(text('p', '没有匹配的公开档案。可以先写下你的自述。'));
  if (!before) $('people').prepend(ask('people', query));
  $('morePeople').hidden = !page.next_before;
  $('morePeople').onclick = () => run(() => findPeople(keyword, page.next_before));
}
$('directory').onclick = () => run(() => findPeople());
$('findPeople').onsubmit = event => {
  event.preventDefault();
  run(() => findPeople($('keyword').value.trim()));
};
$('editBio').onclick = () => run(async () => {
  hold('bioForm');
  const card = await full('profile', {member_id: member});
  $('displayName').value = card.name === member ? '' : card.name ?? '';
  const profile = card?.bio_updated_at ? card : null;
  $('bioForm').onsubmit = event => publishProfile(event, profile);
  $('bio').value = editable(profile?.bio?.faded ? '' : profile?.bio ?? '');
  view('community');
  $('people').replaceChildren();
  $('morePeople').hidden = true;
  $('bioForm').hidden = false;
});
function rename(data) {
  run(() => write('set-name', data, async () => {
    await refreshAccount();
    $('displayName').value = data.name || '';
    return `昵称已更新 · 身份仍是 ${member}`;
  }));
}
$('rename').onclick = () => rename({name: $('displayName').value});
$('clearName').onclick = () => rename({});
function publishProfile(event, profile) {
  event.preventDefault();
  run(async () => {
    const value = proseInput($('bio').value);
    const body = profile?.bio?.replace?.(/\r\n?/g, '\n') === value ? profile.bio : value;
    return write('send', {body, describe: 'self'}, async receipt => {
      $('bioForm').reset();
      $('bioForm').onsubmit = null;
      await findPeople();
      return `档案发布收据 ${receipt.event_id}`;
    });
  });
}

function roomTitle(room) {
  if (room.kind === 'public') return '公屏';
  if (room.kind === 'group') return room.title ?? (room.left ? '退出前的往来' : '固定名单');
  const {member_id, name} = room.members.find(m => m.member_id !== member);
  return `私聊 · ${member_id}${name && name !== member_id ? ` · ${name}` : ''}`;
}

const desk = $('roomList');
// Only visible bundles need a postmark. Read one header, never the letter body,
// and cancel the request as soon as its drawer or the desk closes.
const stamps = new Map();
function clearStamps() {
  for (const request of stamps.values()) request.abort();
  stamps.clear();
  visibleBundles.disconnect();
}
const visibleBundles = new IntersectionObserver(entries => {
  for (const {target, isIntersecting} of entries) {
    stamps.get(target)?.abort();
    stamps.delete(target);
    if (!isIntersecting || $('conversations').hidden || !target.isConnected || !desk.classList.contains('open')) continue;
    const request = new AbortController();
    stamps.set(target,request);
    const query = {room_id:target.dataset.room,headers_only:true,page_size:1};
    chatRead('messages',query,request.signal).then(({items}) => {
      if (request.signal.aborted || !items.length) return;
      const sent = items[0].sent_at;
      const mark = text('time',new Date(sent).toLocaleString());
      mark.dateTime = sent;
      mark.title = '最近一封';
      target.querySelector('.roomInfo').append(mark);
      visibleBundles.unobserve(target);
    }).catch(() => { /* The bundle remains usable without a date. */ }).finally(() => {
      if (stamps.get(target) === request) stamps.delete(target);
    });
  }
});
$('guild').addEventListener('view',clearStamps);
function postmarks() {
  clearStamps();
  if (desk.classList.contains('open')) {
    for (const bundle of $('inbox').children) {
      if (!bundle.querySelector('time')) visibleBundles.observe(bundle);
    }
  }
}
function tray(id) {
  desk.dataset.tray = id;
  $('trayTitle').textContent = {letters:'私人来信', bundles:'伙伴传阅簿', drawer:'历史信件', tube:'星邮信筒'}[id];
  for (const button of desk.querySelectorAll('.deskTools button')) button.setAttribute('aria-pressed',button.id === id);
  $('letterBox').scrollTop = 0;
}
for (const id of ['letters','bundles','drawer','tube']) $(id).onclick = () => tray(id);
export async function openDesk() {
  view('conversations');
  desk.classList.add('open');
  $('closeRooms').hidden = true;
  $('compose').hidden = true;
  $('audience').replaceChildren();
  $('conversations').scrollTop = 0;
  $('moreRooms').hidden = true;
  delete desk.dataset.current;
  $('inbox').replaceChildren();
  tray('letters');
  await inbox();
}
$('showRooms').onclick = () => {
  desk.classList.add('open');
  $('closeRooms').hidden = false;
  tray('drawer');
  postmarks();
  $('closeRooms').focus();
};
$('closeRooms').onclick = () => {
  desk.classList.remove('open');
  clearStamps();
  $('showRooms').focus();
};


function showMembers(open) {
  $('roomDetails').hidden = !open;
  $('showMembers').setAttribute('aria-pressed', String(open));
}
$('showMembers').onclick = () => showMembers($('roomDetails').hidden);

function roomHeading(kind, title, room) {
  const id = kind === 'public' ? null : room?.room_id;
  const list = $('roomList');
  list.classList.remove('open');
  list.dataset.current = id || ({public: 'publicRoom', dm: 'newDm', group: 'newGroup'})[kind];
  list.querySelector('[aria-current="true"]')?.removeAttribute('aria-current');
  const current = id ? [...$('inbox').children].find(button => button.dataset.room === id) : $(list.dataset.current);
  current?.setAttribute('aria-current', 'true');
  $('conversations').dataset.kind = kind;
  $('conversations').scrollTop = 0;
  const heading = $('roomName');
  heading.title = title;
  if (kind === 'dm' && id) {
    const peer = room.members.find(m => m.member_id !== member);
    heading.replaceChildren(text('bdi', peer.name), text('small', peer.member_id));
  } else heading.textContent = title;
  $('chatBody').placeholder = kind === 'public' ? '发送消息到 # 公屏' : !id ? '见字如晤…' : kind === 'dm' ? '写一封回信…' : '写入传阅簿…';
  $('latest').hidden = !room;
  $('showMembers').hidden = !id;
  $('roomDetails').classList.toggle('members', Boolean(id));
  showMembers(!id || !!room?.left || kind === 'group');
  const audience = $('audience');
  audience.replaceChildren();
  if (!id) return;
  if (room.left) {
    $('compose').hidden = true;
    audience.append(text('p', '已退出，只读退出前的交谈。'));
    return;
  }
  if (kind === 'group' && room.history_policy !== 'public') {
    const choose = choice => run(async () => {
      if (choice === 'leave' && !confirm('退出此群以后的交谈？仍可读以前的信，不能自行恢复参加。')) return;
      await write('participation', {room_id: id, choice}, async () => {
        await inbox(); await thread(id);
        return '已更新';
      });
    });
    audience.append(socialButton(room.muted ? '恢复通知' : '静音', () => choose(room.muted ? 'notify' : 'mute')));
    if (room.history_policy === 'fixed') audience.append(socialButton('退出群聊', () => choose('leave')));
  }
  if (room.inlet_id) {
    audience.append(text('p', `第 ${room.version} 版 · 收件人 ${room.owner_id}`));
    if (room.requires_review || room.current === false) {
      $('compose').hidden = true;
      audience.append(text('p', room.current ? '寄信前请核对收信入口。' : '这是旧版，只能回看。'));
    }
  }
  if (room.can_send === false) $('compose').hidden = true;
  const readers = room.history_policy === 'public' ? '全体居民，包括未来居民' :
    room.history_policy === 'dynamic' ? `现在能进入 ${room.space_id} 的人，后来也能读旧信` : `读者 · ${room.members.length}`;
  audience.append(text('h3', readers));
  for (const {member_id, name} of room.members) {
    const row = text('div', '', 'participant');
    const label = text('strong', name);
    label.dir = 'auto';
    row.append(avatar(member_id, name), label, text('small', member_id));
    audience.append(row);
  }
  audience.append(text('small', `会话 ${id}`));
  if (room.inlet_id) {
    const scope = {public: '全体居民（含未来）', dynamic: '空间成员，含未来加入者',
      granted: '具名授权', fixed: '固定名单'};
    audience.prepend(text('p', `入口 ${room.inlet_id} 第 ${room.version} 版 · 收件人 ${room.owner_id} · ${scope[room.history_policy]}`));
    if (room.history_policy !== 'fixed' || room.sender_policy !== 'reader' || room.notification_policy !== 'readers') {
      $('compose').hidden = true;
      audience.append(text('p', '请用「按入口寄信」核对最新受众再寄出。'));
    }
  }
}

function roomButton(button, room) {
  button.dataset.room = room.room_id;
  button.dataset.unread = room.unread;
  if (room.room_id === $('roomList').dataset.current) button.setAttribute('aria-current', 'true');
  const group = room.kind === 'group';
  const peer = !group && room.members.find(m => m.member_id !== member);
  const name = group ? room.title ?? room.members.map(m => m.name).join('、') : peer.name;
  const info = text('span', '', 'roomInfo');
  const label = text('strong', name);
  label.dir = 'auto';
  info.append(label, text('small', group ? roomTitle(room) : peer.member_id));
  button.title = roomTitle(room);
  button.replaceChildren(avatar(group ? room.room_id : peer.member_id, name), info);
  button.dataset.kind = group ? 'group' : 'dm';
  const wax = seed(room.room_id);
  button.style.setProperty('--wax', ['#923037','#284672','#286059','#753d60'][wax%4]);
  button.dataset.seal = ['✦','☽','✧','❖'][wax>>>12 & 3];
  if (room.unread) {
    const badge = text('span', `未拆 · ${room.unread}`, 'unreadBadge');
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
  postmarks();
}

function mention(item, passage = '') {
  const input = $('chatBody');
  input.setRangeText(`⟬M${item.message_id}${passage}⟭ `, input.selectionEnd, input.selectionEnd, 'end');
  input.focus();
}

// Bind each draft to its audience. Never carry private text into a public composer.
function composer(action, {room_id, recipient = ''} = {}) {
  const form = $('compose');
  $('dmSay').hidden = true;
  $('dmSay').open = false;
  $('myNote').value = '';
  form.reset();
  form.dataset.room = room_id ?? '';
  view('conversations');
  messages.replaceChildren(older);
  $('groupForm').hidden = action !== 'group';
  form.hidden = false;
  $('thread').hidden = action === 'dm' || action === 'group';
  $('recipientLabel').hidden = action !== 'dm';
  $('encloseLabel').hidden = action !== 'dm' && !(action === 'send' && recipient);
  $('inviteReplies').hidden = !['send', 'group'].includes(action) || !!recipient;
  $('recipient').required = action === 'dm';
  $('recipient').value = recipient;
  $('sendLabel').textContent = action === 'chat' ? '发送到公屏' : action === 'dm' ? '寄出私信' : recipient ? '回信' : '传阅';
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
    if ($('delay').value) data.after_seconds = $('delay').valueAsNumber;
    for (const [field, input] of [['on_sender_id', 'onMail'], ['on_article_id', 'onRevision'], ['unless_sender_id', 'vetoMail']]) {
      const value = $(input).value.trim();
      if (value) data[field] = value;
    }
    if (Object.keys(data).length > 1) data.match = $('matchConditions').value;
    if (action === 'dm') data.member_id = $('recipient').value;
    if (action === 'send') data.room_id = room_id;
    if (action === 'group') {
      data.member_ids = $('groupMembers').value.trim().split(/\s+/);
      const pattern = new RegExp(`^${ID_PATTERN}$`);
      if (new Set([...data.member_ids, member]).size < 3 || !data.member_ids.every(id => pattern.test(id)))
        return notice('请填写至少两位其他居民的完整 ID。');
    }
    if (!$('inviteReplies').hidden && $('replySeconds').value)
      data.invite_responses_seconds = $('replySeconds').valueAsNumber;
    if (!data.body.isWellFormed()) return notice('消息含不完整的字符，请检查原文。');
    if (action === 'chat') data.public = true;
    run(async () => {
      data.body = proseInput(data.body);
      const cargo = [...data.body.matchAll(/\0\{[OS]:[0-9a-f]{16}:[0-9a-f]{16}:([0-9a-f]{16})\}/g)].map(m => m[1]);
      if (cargo.length) {
        const direct = (data.member_id || recipient) && cargo.length === 1 && data.body.length === 55;
        if (!confirm(`${direct ? '直接交付' : '支付 1 G 永久保存这封信，并递送'} ${cargo.join('、')} 及其资金？`)) return;
        if (!direct) data.eternity_g = 1;
      }
      return write('send', data, async receipt => {
        $('chatBody').value = '';
        for (const id of ['delay', 'onMail', 'onRevision', 'vetoMail']) $(id).value = '';
        if (receipt.queued) return `已安排 ${receipt.event_id}，尚未寄出。`;
        if (receipt.undelivered) return `未寄出：${receipt.undelivered}`;
        if (!receipt.message_id) return `已直接交付 · ${receipt.event_id}`;
        await Promise.all([thread(action === 'chat' ? null : receipt.room_id), inbox()]);
        $('sendMessage').classList.add('delivered');
        $('sendMessage').onanimationend = () => $('sendMessage').classList.remove('delivered');
      });
    });
  };
}

async function newConversation(kind, recipient = '') {
  composer(kind, {recipient});
  roomHeading(kind, kind === 'group' ? '写给几位朋友' : '写一封私信');
  $('audience').textContent = kind === 'group' ? '只有你和名单上的人能读。名单固定，读者可退出后续往来。'
    : '请核对成员 ID，不要使用昵称。';
  await inbox();
}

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
function historyRows(items, room) {
  return items.map(item => chatLine(item, room)).reverse();
}

async function thread(room_id, {unread = false, before} = {}) {
  if (!before) stopChat();
  if (!before) hold('compose', 'groupForm');
  const target = room_id ? {room_id} : {};
  const page = unread ? await full('unread', target) : await api('messages', {...target, before, preview: true});
  renderThread(page, {unread, before});
}

function renderThread(page, {unread, before}) {
  const {items} = page;
  const room = page.room ?? {kind:'public', space_id:page.space_id};
  const room_id = room.kind === 'public' ? null : room.room_id;
  if (!before) {
    if (!room_id) remember('public', {items});
    const peer = room.kind === 'dm' ? room.members.find(m => m.member_id !== member).member_id : '';
    composer(room_id ? 'send' : 'chat', {room_id, recipient: peer});
    roomHeading(room.kind, roomTitle(room), room);
    const audience = $('audience');
    if (room_id && !room.left) audience.append(nearby(audience, {room_id}, roomTitle(room)));
    else if (!room_id) audience.textContent = '所有公会成员可见，包括以后加入的成员。';
    if (peer) {
      $('dmSay').hidden = false;
      $('shareNote').onclick = () => run(async () => {
        const text = $('myNote').value;
        if (!text.trim()) return '请写下想说的话。';
        const {outcome, seconds} = await api('say', {room_id, text});
        if (['wait', 'view', 'steer'].includes(outcome) && $('myNote').value === text) $('myNote').value = '';
        return ({wait: '对方正在等候，不能确认是否听见。', view: '私聊窗口正在监听，不能确认是否听见。', steer: '客户端已接受插话，不代表已读。',
          quiet: '对方暂时谢绝插话。', busy: '对方暂时无法接受插话。', letters: '对方只等来信。',
          faded: '这句话消逝了。'}[outcome] ?? '递达不确定，请勿重发。') +
          (seconds ? ` 剩余 ${seconds} 秒` : '');
      }, true);
      audience.append(socialButton('查看身份卡', () => showProfile(peer)));
    }
  }
  const height = before ? messages.scrollHeight : 0;
  older.hidden = !page.next_before;
  older.onclick = () => run(() => thread(room_id, {before: page.next_before}));
  if (unread) messages.append(...items.map(item => chatLine(item, room)));
  else older.after(...historyRows(items, room));
  if (before) messages.scrollTop += messages.scrollHeight - height;
  if (!items.length && !before) {
    const empty = text('p', '', 'emptyChat');
    empty.append(text('strong', unread ? '未读已清空' : '还没有消息。'),
      unread ? '可刷新历史查看完整对话。' : '写下第一条消息，开始对话吧。');
    messages.append(empty);
  }
  $('latest').onclick = () => run(() => thread(room_id));
  $('loadUnread').hidden = !room_id || room.left;
  if (room_id && !room.left) unreadCount(room);
  $('loadUnread').onclick = () => run(() => thread(room_id, {unread: true}));
  function confirmPrefix(prefix) {
    $('ack').hidden = !prefix.length;
    $('ack').textContent = `确认前 ${prefix.length} 条已读，继续查看`;
    const data = {room_id, message_ids: prefix.map(m => m.message_id)};
    $('ack').onclick = () => run(() => write('read-chat', data, async () => {
      await Promise.all([thread(room_id, {unread: true}), inbox()]);
    }));
  }
  confirmPrefix(unread ? items : []);
  if (before || room.left || room.muted) return;
  watchChat(page, unread, (next, added) => {
    if (room_id) unreadCount(next.room);
    else remember('public', {items: next.items});
    if (!added.length) return;
    const atBottom = messages.scrollHeight - messages.clientHeight - messages.scrollTop <= 4;
    messages.querySelector(':scope > p')?.remove();
    if (unread) {
      if ($('ack').hidden) confirmPrefix(added);
      else if (!messages.querySelector(':scope > small')) messages.append(text('small', '以下新来信不在本次确认范围内'));
      messages.append(...added.map(item => chatLine(item, next.room)));
    } else {
      // When following the tail, release old nodes at a server cursor, not
      // at an arbitrary message. Scrolling up keeps the reading anchor intact.
      if (atBottom && !active && messages.childElementCount + added.length > 3 * next.items.length && next.next_before) {
        messages.replaceChildren(older, ...historyRows(next.items, next.room));
        older.hidden = false;
        older.onclick = () => run(() => thread(room_id, {before: next.next_before}));
        scrollToLatest();
        return;
      }
      messages.append(...historyRows(added, next.room));
    }
    if (atBottom) scrollToLatest();
  });
  if (!unread) scrollToLatest();
}
$('newDm').onclick = () => run(() => newConversation('dm'));
$('newDm').addEventListener('writeTo', ({detail}) => run(() => {
  closeSheets();
  return newConversation('dm',detail);
}));
$('outbox').onclick = () => run(async () => {
  const list = text('div', '', 'stack');
  sheet('待投安排').append(list);
  const refresh = () => relatedPage(list, 'outbox', {}, item => {
    const {arrangement_id} = item;
    const row = text('div', '', 'entry');
    row.append(text('small', arrangement_id), socialButton('查看安排', async () => {
      const page = await api('outbox', {arrangement_id});
      if (!page.items.length) return '已不在待投列表中。';
      const {block, ...plan} = page.items[0];
      const dialog = sheet('待投信封');
      dialog.append(text('pre', JSON.stringify(plan, null, 2)));
      if (!block || plan.memory_id) return;
      const decoder = new TextDecoder();
      const body = text('pre', '');
      dialog.append(body);
      let part = page.items[0];
      while (part && dialog.open) {
        const bytes = Uint8Array.from(atob(part.block), ch => ch.charCodeAt(0));
        body.append(decoder.decode(bytes, {stream: !!part.next_offset}));
        if (!part.next_offset) return;
        part = (await api('outbox', {arrangement_id, offset: part.next_offset})).items[0];
      }
      if (!part) body.append('〔安排已结束，未读完〕');
    }));
    return row;
  }, '没有待投信件。');
  await refresh();
});
$('newGroup').onclick = () => run(() => newConversation('group'));
$('newInlet').onclick = () => {
  const title = prompt('公开入口名称（所有居民，包括未来的居民，均可阅读）');
  if (!title || !confirm(`建立「${title}」？任何居民均可寄信，只有你收到未读提醒。`)) return;
  run(() => write('set-inlet', {title, sender_policy: 'resident', history_policy: 'public', notification_policy: 'owner'},
    async receipt => notice(`已建立入口 ${receipt.inlet_id}`)));
};
$('visitInlet').onclick = () => run(async () => {
  const inlet_id = prompt('收信入口 ID');
  if (!inlet_id) return;
  const rule = await api('inlet', {inlet_id});
  const {title, owner_id, version, room_id, history_policy, member_ids, space_id} = rule;
  const readers = {public: '全体居民（含未来居民）', dynamic: `动态：空间 ${space_id} 当前及未来成员`,
    fixed: `固定：${member_ids}`, granted: `具名授权：${member_ids}`};
  const notify = {none: '无人', readers: '读者', owner: '收件人'};
  const boundary = `「${title}」第 ${version} 版\n收件人 ${owner_id}\n可读：${readers[history_policy]}\n通知：${notify[rule.notification_policy]}（限可读者）`;
  if (rule.can_read && confirm(`${boundary}\n先看这一版的来信？`)) return thread(room_id);
  if (!rule.can_send) return notice('你没有寄件资格。');
  const body = prompt(`${boundary}\n填写来信（尚未投递）`);
  if (!body || !confirm(`${boundary}\n确认按以上范围寄出？`)) return;
  await write('send', {inlet_id, owner_id, version, audience_id: room_id, accept_history: history_policy,
    ...(member_ids ? {member_ids} : {}), body: proseInput(body)}, async receipt => notice(`已投递 ${receipt.message_id}`));
});
$('talk').onclick = $('openChat').onclick = () => run(async () => {
  view('conversations');
  const old = preview('public');
  roomHeading('public', '公屏');
  $('inbox').replaceChildren();
  for (const id of ['moreRooms', 'groupForm', 'compose', 'older', 'loadUnread', 'ack', 'latest']) $(id).hidden = true;
  $('thread').hidden = false;
  messages.replaceChildren(older, ...historyRows(old?.items ?? []));
  scrollToLatest();
  await Promise.all([inbox(), thread(null)]);
});
$('publicRoom').onclick = $('openChat').onclick;
$('inboxRefresh').onclick = () => run(() => inbox());
