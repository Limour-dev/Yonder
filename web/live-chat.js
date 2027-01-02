import {$, prose} from './ui.js';
import {chatOriginals, chatRead, member} from './runtime.js';
import {WAIT_SECONDS} from './api-generated.js';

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
  $('peerNote').textContent = '';
  status(message);
}

window.addEventListener('pagehide', () => stopChat());

export function watchChat(page, unread, update) {
  stopChat();
  controller = new AbortController();
  const {signal} = controller;
  const {room_id, kind} = page.room ?? {kind:'public'};
  const target = room_id ? {room_id} : {};
  const live = unread ? '自动更新最早未读 · 新来信不会加入已有的确认范围' : '自动更新本会话 · 向上滚动查看历史';
  const recheck = '自动更新已暂停，请刷新历史并核对更早的消息。';
  let after = unread ? page.room_tail_id : page.items[0]?.message_id ?? 'start';
  let shown = page.items.length;
  let delay = 1000;
  let voices = [];
  if (after === undefined) return stopChat(recheck);
  after ??= 'start';
  status(live);

  async function poll() {
    const source = kind !== 'public' ? {kind: 'room', room_id, after} : {kind: 'public', after};
    const query = {sources: [source], timeout_seconds: Math.min(15, WAIT_SECONDS)};
    if (kind === 'dm') query.hearing = 'view';
    let change, next;
    try {
      change = await chatRead('wait', query, signal);
      if (signal.aborted) return;
      if (change.events.length) {
        next = unread ? await chatRead('unread', target, signal)
                      : await chatRead('messages', {...target, preview: true}, signal);
        if (!unread) {
          next.fresh = [];
          let part = next;
          for (;;) {
            const edge = part.items.findIndex(m => m.message_id <= after && after !== 'start');
            next.fresh.push(...(edge < 0 ? part.items : part.items.slice(0, edge)));
            if (edge >= 0 || !part.next_before) break;
            part = await chatRead('messages', {...target, preview: true, before: part.next_before}, signal);
          }
        }
        if (unread) {
          // Recheck the entire visible prefix, even when a reader requested
          // several windows. Never extend the existing acknowledgment range.
          while (next.items.length < shown && next.next_after_id) {
            const more = await chatRead('unread', {...target, after_id: next.next_after_id,
              through_id: next.room_tail_id}, signal);
            if (more.room.room_id !== room_id || more.next_after_id === next.next_after_id) return stopChat(recheck);
            next.items.push(...more.items);
            next.next_after_id = more.next_after_id;
          }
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
    if (change.speech?.length) {
      for (const voice of change.speech) {
        if (kind !== 'dm' || voice.room_id !== room_id) return stopChat(recheck);
        const line = {text: `${voice.name} 说：${voice.text.replaceAll(/\r?\n/g, '\n　')}`};
        voices.push(line);
        setTimeout(() => {
          if (signal.aborted) return;
          voices = voices.filter(v => v !== line);
          prose($('peerNote'), voices.map(v => v.text).join('\n'));
        }, 60000);
      }
      prose($('peerNote'), voices.map(v => v.text).join('\n'));
    }
    if (next) {
      const event = change.events?.[0];
      if (event?.kind !== kind || event.room_id !== room_id ||
          (next.room?.kind ?? 'public') !== kind || next.room?.room_id !== room_id) return stopChat(recheck);
      let added;
      if (unread) {
        added = next.items.slice(shown);
      } else {
        // A burst may span many windows. The newest page retains its own
        // cursor for history; fetch through the previous high-water mark.
        added = next.fresh;
      }
      update(next, added);
      shown += added.length;
      page = next;
      after = unread ? next.room_tail_id : next.items[0]?.message_id ?? event.message_id;
      delete next.fresh;
    } else if (!change.speech?.length && change.status !== 'timeout') return stopChat(recheck);
    status(unread && page.room.unread > shown ? '仅显示最早一页未读，确认后继续查看。' : live);
    timer = setTimeout(poll, 0);
  }
  poll();
}
