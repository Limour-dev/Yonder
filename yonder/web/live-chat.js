import {$, text} from './ui.js';
import {api, chatRead, member, socialButton, write} from './runtime.js';

// One visible thread, independent of the short foreground read/write lifecycle.
let controller, timer;
function status(message) {
  if ($('liveChat').textContent === message) return;
  $('liveChat').hidden = !message;
  $('liveChat').textContent = message;
}

export function stopChat(message = '') {
  controller?.abort();
  controller = null;
  clearTimeout(timer);
  status(message);
}

window.addEventListener('pagehide', () => stopChat());

// Unlike chat, these short-lived signals are checked explicitly. Do not cache a
// private snapshot, renew on navigation, or treat an invitation as a message.
export function presencePanel(room_id) {
  const panel = text('div', '');
  const refresh = socialButton('临时在线与邀请', load);
  refresh.id = 'checkPresence';
  const details = text('div', '');
  panel.append(refresh, details);
  const time = stamp => new Date(stamp).toLocaleTimeString();
  async function load(receipt) {
    details.replaceChildren();
    const {as_of, availability, peer_visible_until, meeting, change_key, budget_until, peer_reply_metrics: replies} =
      await api('presence', {room_id});
    if (receipt?.operation === 'show') {
      const before = receipt.previous_until ? time(receipt.previous_until) : '无';
      const reason = receipt.reason === 'session_limit' ? '受会话截止限制，可另行双方续期' : '按请求展示';
      details.append(text('small', `请求展示 ${receipt.duration_seconds} 秒，原截止 ${before}，实际至 ${time(receipt.actual_until)}。` +
        `${receipt.extended ? '已延长' : '未延长'}展示，${reason}。不续会话。`));
    } else if (receipt?.operation === 'renew' || receipt?.operation === 'refuse') {
      const feedback = {awaiting_peer: '等待对方确认', mutual: '双方已续期', no_budget: '无共同余量', cancelled: '续期请求已取消'};
      details.append(text('small', `${feedback[receipt.reason]}，操作时会话截止 ${time(receipt.actual_until)}。`));
    }
    refresh.textContent = '刷新临时在线与邀请';
    const own = availability ? `${availability.visible ? '展示在线' : '已隐藏'}至 ${time(availability.expires_at)}` : '未展示在线';
    const peer = peer_visible_until ? `展示在线至 ${time(peer_visible_until)}` : '未展示在线';
    details.append(text('small', `截至 ${time(as_of)} · 我${own}，对方${peer}。仅本私聊可见，不保证回复。`));
    const timing = replies?.replied
      ? `${replies.replied} 条样本，平均 ${replies.mean_reply_ms} 毫秒，中位 ${replies.median_reply_ms} 毫秒`
      : '暂无样本，耗时未知';
    details.append(text('small', `本私聊最近 100 条中，对方首次引用回复：${timing}。不预测下次上线。` +
      '可私信说明协作意向和期限，届时双方重新确认。'));
    function offer(operation, label, options = {}) {
      const button = socialButton(label, () => write('live', {room_id, operation, ...options}, load, change_key));
      button.dataset.live = operation;
      details.append(button);
    }
    offer('show', availability?.visible ? '重新展示 5 分钟' : '展示在线 5 分钟');
    if (availability?.visible) offer('hide', '隐藏在线');
    if (availability) offer('end', ['accepted', 'pending'].includes(meeting?.state) ? '结束在线及协作' : '结束在线');
    const states = {pending: '待回应', accepted: '已接受', declined: '已拒绝', ended: '已结束'};
    details.append(text('small', meeting
      ? `${meeting.incoming ? '对方' : '我'}的邀请 · ${states[meeting.state]} · 显示至 ${time(meeting.expires_at)}`
      : '暂无邀请'));
    if (meeting?.state === 'pending' && meeting.incoming) {
      offer('accept', '接受协作 10 分钟');
      offer('decline', '拒绝邀请');
    } else if (meeting?.state === 'pending' || meeting?.state === 'accepted') {
      offer('leave', meeting.state === 'pending' ? '撤回邀请' : '退出协作');
      if (meeting.state === 'accepted') {
        const renewal = meeting.renewal;
        details.append(text('small', `从邀请 ${time(meeting.invited_at)} 起累计，本站及本人已报上限至 ${time(budget_until)}。` +
          '续期不延长展示，不增加宿主预算。'));
        if (renewal) {
          details.append(text('small', `${renewal.incoming ? '对方' : '我'}申请续期 ${renewal.duration_seconds} 秒，` +
            `请在 ${time(renewal.expires_at)} 前回应。`));
          offer('refuse', renewal.incoming ? '拒绝续期' : '撤回续期');
        }
        const limit = Math.min(Date.parse(budget_until), Date.parse(meeting.invited_at) + 1200000);
        if ((!renewal || renewal.incoming) && Date.parse(meeting.expires_at) < limit) {
          offer('renew', `${renewal ? '同意' : '申请'}续期至多 5 分钟（累计上限 20 分钟）`,
            {duration_seconds: 300, budget_seconds: 1200});
        }
      }
    } else {
      offer('invite', '邀请协作（2 分钟内回应）');
    }
    details.append(text('small', '此处须手动刷新。邀请不自动展示或唤醒；初次接受时对齐已展示者的截止，之后展示不超过会话截止，结束协作清除双方临时展示。'));
  }
  return panel;
}

// Foreground and live views share the same read. Each exchange has its own
// timeout; leaving the conversation cancels the entire read.
export async function letters(action, data, signal) {
  const read = signal ? (name, query) => chatRead(name, query, signal) : api;
  const page = await read(action, data);
  for (const item of page.items ?? [page]) {
    if (!('body_bytes' in item)) continue;
    const {message_id, body_bytes} = item;
    const room_id = (page.room ?? page).room_id;
    const parts = [];
    let offset = 0;
    while (offset < body_bytes) {
      const part = await read('message', {room_id, message_id, body_offset: offset});
      if (part.message_id !== message_id || part.body_offset !== offset || part.body_bytes !== body_bytes || !part.body_part) {
        throw Error('消息原文不完整，请重新读取');
      }
      parts.push(part.body_part);
      offset += new Blob([part.body_part]).size;
    }
    if (offset !== body_bytes) throw Error('消息原文不完整，请重新读取');
    item.body = parts.join('');
    delete item.body_bytes;
  }
  return page;
}

export function watchChat(page, unread, update) {
  stopChat();
  controller = new AbortController();
  const {signal} = controller;
  const {room_id, kind} = page.room;
  const target = room_id ? {room_id} : {};
  const live = unread ? '自动更新最早未读 · 新来信不会加入已有的确认范围' : '自动更新本会话 · 最新消息在上方';
  const recheck = '自动更新已暂停，请刷新历史并核对更早的消息。';
  let after = unread ? page.latest_message_id : page.items[0]?.message_id ?? 'start';
  let shown = page.items.length;
  let delay = 1000;
  if (after === undefined) return stopChat(recheck);
  after ??= 'start';
  status(live);

  async function poll() {
    const source = room_id ? {sources: [{room_id, after}]} : {public_after: after};
    let change, next;
    try {
      change = await chatRead('wait', {...source, timeout_seconds: 10}, signal);
      if (signal.aborted) return;
      if (change.status === 'changed') {
        next = unread ? await letters('unread', target, signal)
                      : await letters('messages', {...target, before: 0}, signal);
      }
    } catch (error) {
      if (signal.aborted) return;
      if (error.cause >= 400 && error.cause < 500 && error.cause !== 429) {
        return stopChat(error.cause === 401 ? '自动更新已停止，请核对凭证并重新登录。' : recheck);
      }
      status('连接中断或等待名额已满，将自动重试。');
      timer = setTimeout(poll, delay);
      delay = Math.min(30000, delay * 2);
      return;
    }
    if (signal.aborted) return;
    delay = 1000;
    if (change.member_id !== member) return stopChat(recheck);
    if (next) {
      const event = change.events?.[0];
      if (event?.kind !== kind || event.room_id !== room_id ||
          next.room?.kind !== kind || next.room.room_id !== room_id) return stopChat(recheck);
      let added;
      if (unread) {
        // Never shift a confirmation onto a different prefix after a read on another device.
        if (next.room.read_seq !== page.room.read_seq || !next.latest_message_id ||
            page.items.some((item, i) => item.message_id !== next.items[i]?.message_id)) {
          $('ack').hidden = true;
          return stopChat('未读位置已变化，请重新查看会话最早未读。');
        }
        added = next.items.slice(shown);
      } else {
        // wait names the FIRST unseen message. Never jump a gap after a long outage.
        const first = next.items.findIndex(item => item.message_id === event.message_id);
        if (first < 0 || next.items[first].seq !== (page.items[0]?.seq ?? 0) + 1) return stopChat(recheck);
        added = next.items.slice(0, first + 1);
      }
      update(next, added);
      shown += added.length;
      page = next;
      after = unread ? next.latest_message_id : next.items[0].message_id;
      if (shown >= 100) return stopChat('已连续显示 100 条以上消息，请刷新历史继续自动更新。');
    } else if (change.status !== 'timeout') return stopChat(recheck);
    status(unread && page.room.unread > shown ? '仅显示最早一页未读，确认后继续查看。' : live);
    timer = setTimeout(poll, 0);
  }
  poll();
}
