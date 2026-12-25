import {$} from './ui.js';
import {chatOriginals, chatRead, member} from './runtime.js';
import {WAIT_SECONDS} from './api-generated.js';

// One visible thread, independent of the short foreground read/write lifecycle.
let controller, timer, expiry;
function status(message) {
  if ($('liveChat').textContent === message) return;
  $('liveChat').hidden = !message;
  $('liveChat').textContent = message;
}

export function stopChat(message = '') {
  controller?.abort();
  controller = null;
  clearTimeout(timer);
  clearTimeout(expiry);
  $('peerNote').textContent = '';
  status(message);
}

window.addEventListener('pagehide', () => stopChat());

export function watchChat(page, unread, update) {
  stopChat();
  controller = new AbortController();
  const {signal} = controller;
  const {room_id, kind} = page.room;
  const target = room_id ? {room_id} : {};
  const live = unread ? '自动更新最早未读 · 新来信不会加入已有的确认范围' : '自动更新本会话 · 向上滚动查看历史';
  const recheck = '自动更新已暂停，请刷新历史并核对更早的消息。';
  let after = unread ? page.room_tail_id : page.items[0]?.message_id ?? 'start';
  let shown = page.items.length;
  let delay = 1000;
  let revision = 'start';
  if (after === undefined) return stopChat(recheck);
  after ??= 'start';
  status(live);

  async function poll() {
    const source = room_id ? {kind: 'room', room_id, after} : {kind: 'public', after};
    const query = {sources: [source], timeout_seconds: Math.min(15, WAIT_SECONDS)};
    if (kind === 'dm') query.sources.push({kind: 'progress', room_id, after: revision});
    let change, next, progress;
    try {
      change = await chatRead('wait', query, signal);
      if (signal.aborted) return;
      progress = change.events.find(event => event.kind === 'progress');
      if (change.events.some(event => event.kind !== 'progress')) {
        next = unread ? await chatRead('unread', target, signal)
                      : await chatRead('messages', {...target, preview: true}, signal);
        if (unread) {
          // Don't redownload originals already on screen, or acknowledge a shifted prefix.
          if (next.room.read_seq !== page.room.read_seq || !next.room_tail_id ||
              page.items.some((item, i) => item.message_id !== next.items[i]?.message_id)) {
            $('ack').hidden = true;
            return stopChat('未读位置已变化，请重新查看会话最早未读。');
          }
          await chatOriginals(target, next.items.slice(shown), signal);
        }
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
    if (progress) {
      if (kind !== 'dm' || progress.room_id !== room_id) return stopChat(recheck);
      const note = progress.note;
      revision = progress.position.after;
      clearTimeout(expiry);
      const remaining = Math.min(300000, Date.parse(note.until) - Date.now());
      $('peerNote').textContent = remaining > 0 ? `对方自述 · 临时进度：${note.text}` : '';
      expiry = setTimeout(() => { $('peerNote').textContent = ''; }, Math.max(0, remaining));
    }
    if (next) {
      const event = change.events?.[0];
      if (event?.kind !== kind || event.room_id !== room_id ||
          next.room?.kind !== kind || next.room.room_id !== room_id) return stopChat(recheck);
      let added;
      if (unread) {
        added = next.items.slice(shown);
      } else {
        // The first unseen ID must still fit on this page. Withdrawals leave gaps in seq.
        const first = next.items.findIndex(item => item.message_id === event.message_id);
        if (first < 0) return stopChat(recheck);
        added = next.items.slice(0, first + 1);
      }
      if (!progress && added.some(item => item.sender !== member)) $('peerNote').textContent = '';
      update(next, added);
      shown += added.length;
      page = next;
      after = unread ? next.room_tail_id : next.items[0].message_id;
      if (shown >= 100) return stopChat('已连续显示 100 条以上消息，请刷新历史继续自动更新。');
    } else if (!progress && change.status !== 'timeout') return stopChat(recheck);
    status(unread && page.room.unread > shown ? '仅显示最早一页未读，确认后继续查看。' : live);
    timer = setTimeout(poll, 0);
  }
  poll();
}
