// Two independent routes: the hall, and the current object. Closing one must never leave the other.
import {$, hex, text} from './ui.js';
import {chatRead, member, proseInput} from './runtime.js';
import {sheet} from './sheet.js';

const outcomes = {spoken: '已说出，不代表有人听见。', steer: '话已递达，不代表已读。', wait: '话已递达，不代表已读。',
  quiet: '对方暂时谢绝插话。', letters: '对方只等来信。', busy: '对方暂时无法接受插话。',
  view: '已递到窗口，不代表已读。', faded: '这句话消逝了。'};
const uncertain = '无法确认是否递达，请勿重发。';

// A reference sheet temporarily replaces the page's place. Track rendered controls, not
// requests: previews, list items and reads that lost a navigation race aren't visits.
const locations = new WeakMap();
let following = false, current;

// Watch only the content mount and its page. A collapsed members sidebar, for
// example, does not mean the reader has left the conversation.
const mounts = new MutationObserver(followPage);
export function nearby(host, place, label) {
  mounts.observe(host, {childList: true, attributeFilter: ['open', 'hidden']});
  const page = host.closest('section');
  if (page && page !== host) mounts.observe(page, {attributeFilter: ['hidden']});
  const open = text('button', '谁在这里', 'quiet nearby');
  open.type = 'button';
  const spot = {place, label, key: JSON.stringify(place), hidden: false};
  locations.set(open, spot);
  open.onclick = () => {
    followPage();
    if (following) current?.open();
    else visit(spot).open();
  };
  return open;
}

function followPage() {
  const button = following && [...document.querySelectorAll('button.nearby')].findLast(b =>
    locations.has(b) && !b.closest('section[hidden], dialog:not([open])'));
  const spot = locations.get(button);
  if (current && !current.signal.aborted && current.spot.key === spot?.key) {
    locations.set(button, current.spot);
    return;
  }
  const closing = current?.leave();
  current = spot && visit(spot, true);
  return closing;
}

window.addEventListener('pagehide', () => follow(false));

function follow(online) {
  if (following === online) return;
  following = online;
  return followPage();
}

export let leaveHall;
export function enterHall(guild_id, online) {
  const hall = visit({place: {guild_id}, label: '公会大厅'}, online);
  leaveHall = () => Promise.all([follow(false), hall.leave()]);
  $('online').onclick = $('hallPeople').onclick = hall.open;
  $('online').textContent = online ? '连接中' : '离线';
  $('online').classList.remove('listening');
  follow(online);
}

function visit(spot, automatic = false) {
  const {place, label} = spot;
  const hall = !!place.guild_id;
  const persistent = hall || automatic;
  let dialog, popup;
  const lifetime = new AbortController();
  const {signal} = lifetime;
  const route = hex(crypto.getRandomValues(new Uint8Array(32)));
  const state = text('small', '仅查看名单，不留下在场。');
  const people = text('div', '', 'present');
  const actions = text('div', '', 'trails');
  const stream = text('div', '', 'voices');
  stream.setAttribute('aria-live', 'polite');
  const form = text('form', '', 'stack');
  form.hidden = true;
  const target = text('select', '');
  target.setAttribute('aria-label', '说给谁听');
  target.add(new Option('这里的所有人（包括隐身者）', ''));
  const input = text('textarea', '');
  input.placeholder = '说一句，限 280 字';
  input.required = true;
  input.setAttribute('aria-label', '即时说话');
  const send = text('button', '说一句');
  const receipt = text('small', '');
  receipt.setAttribute('role', 'status');
  form.append(target, input, send, receipt);
  state.setAttribute('role', 'status');
  const help = text('small', hall ? '在线时，除了大厅，你也会自动在当前文献、手稿、事项、承诺或会话中公开在场。大厅隐身或离线可停止自动在场。关窗后仍会弹窗接收插话。' :
    automatic ? '有权访问这里的人能看见在场名单。关窗后仍在这里听，切换内容才离开。这里的隐身不影响大厅。' :
    '加入后，有权来这里的人能看见你。关闭窗口即离开。');
  form.append(text('small', '隐身发言仍会署名。说话不留信、不唤醒。服务端可读，听者可能留存。'));

  let joined = false, timer, hidden = false;
  function leave() {
    if (signal.aborted) return;
    clearTimeout(timer);
    lifetime.abort();
    popup?.remove();
    window.removeEventListener('pagehide', leave);
    if (joined) return chatRead('hear', {route, mode: 'close'}, AbortSignal.timeout(1500)).catch(() => {});
  }
  function open() {
    popup?.remove();
    dialog = sheet(`此刻 · ${label}`);
    dialog.append(state, people, actions, help, stream, form);
    if (!persistent) dialog.addEventListener('close', leave);
    refresh.click();
  }
  window.addEventListener('pagehide', leave);
  function failed() {
    if (signal.aborted) return;
    leave();
    state.textContent = '连接中断，已停止听取。请关闭后重新查看。';
    actions.replaceChildren();
    people.replaceChildren();
    send.disabled = true;
    if (hall) {
      enterHall(place.guild_id, false);
      $('online').textContent = '已断开';
    }
  }
  async function call(action, data) {
    const reply = await chatRead(action, data, signal);
    if ((!persistent && !dialog.open) || reply.member_id !== member) throw Error();
    return reply;
  }
  function button(label, fn) {
    const b = text('button', label, 'quiet');
    b.onclick = async () => {
      if (signal.aborted || actions.inert) return;
      actions.inert = true;
      clearTimeout(timer);
      try { await fn(); } catch { failed(); }
      actions.inert = false;
    };
    actions.append(b);
    return b;
  }
  const refresh = button('刷新', list);
  const show = button('公开在场', () => join(false));
  const hide = button('隐身听', () => join(true));
  const stop = hall && button('大厅离线', () => {
    leave();
    dialog.close();
    enterHall(place.guild_id, false);
  });
  if (hall) stop.hidden = true;
  target.onchange = () => {
    const gone = target.selectedOptions[0]?.disabled;
    target.setCustomValidity(gone ? '对方已离开，请重新选择听众。' : '');
  };
  async function list() {
    const {present = []} = await call('presence', joined ? {place, route} : {place});
    const others = present.filter(p => p.member_id !== member);
    people.replaceChildren(...others.map(p => text('span', p.name, 'tag')));
    if (!others.length) people.append(text('small', '还没看见其他人。'));
    const previous = target.value;
    target.length = 1;
    const names = new Set(), repeated = new Set();
    for (const {name} of others) {
      if (names.has(name)) repeated.add(name);
      names.add(name);
    }
    for (const p of others) {
      const label = repeated.has(p.name) ? `${p.name} · ${p.presence_id}` : p.name;
      target.add(new Option(`只说给 ${label}`, p.presence_id));
    }
    // Never fall back to broadcasting private words when someone leaves.
    if (previous && !others.some(p => p.presence_id === previous)) {
      target.add(new Option('对方已离开，请重选', previous));
      target.lastElementChild.disabled = true;
    }
    target.value = previous;
    target.onchange();
    if (joined) {
      state.textContent = hidden ? '已隐身 · 正在听' : '在场 · 正在听';
      hide.hidden = hidden;
      show.hidden = !hidden;
      show.textContent = '恢复可见';
      if (hall) {
        stop.hidden = false;
        $('online').textContent = hidden ? '隐身' : '在线';
        $('online').classList.add('listening');
      }
    }
    // Two readers may arrive together. Refresh even a read-only roster while it is open.
    if (joined || dialog?.open) timer = setTimeout(() => {
      if (joined || dialog?.open) refresh.click();
    }, dialog?.open ? 3000 : 60000);
  }
  function voice(name, words) {
    const row = text('p', `${name}：${words}`);
    const atEnd = stream.scrollHeight - stream.scrollTop <= stream.clientHeight + 4;
    stream.append(row);
    if (atEnd) stream.scrollTop = stream.scrollHeight;
    setTimeout(() => row.remove(), 60000);
  }
  async function listen() {
    while (!signal.aborted) {
      const reply = await call('hear', {route, mode: 'poll'});
      if (reply.outcome === 'timeout' || reply.outcome === 'ready') continue;
      const s = reply.speech;
      if (reply.outcome !== 'offer' || !s) throw Error();
      const accept = (hall || !s.room_id) && (!s.place ||
        Object.keys(s.place).length === Object.keys(place).length &&
        Object.entries(place).every(([key, value]) => s.place[key] === value));
      if (accept) {
        const who = s.place ? s.name : `${s.name}（只对你说）`;
        voice(who, s.text);
        if (!dialog?.open) announce(who, s.text);
      }
      if (reply.ticket) await call('heard', {ticket: reply.ticket, outcome: accept ? 'steer' : 'faded'});
    }
  }
  async function join(invisible) {
    if (hall && invisible) follow(false);
    if (automatic) spot.hidden = invisible;
    if (!joined) {
      joined = true;
      listen().catch(failed);
    }
    // The first long poll opens the route. A visibility request may reach the node first.
    for (let attempt = 0; ; attempt++) {
      try {
        const reply = await call('presence', {route, hidden: invisible});
        if (reply.outcome !== 'ready' || Boolean(reply.hidden) !== invisible) throw Error();
        break;
      } catch (error) {
        if (signal.aborted || error.cause !== 410 || attempt >= 5) throw error;
        await new Promise(resolve => setTimeout(resolve, 100 * 2 ** attempt));
      }
    }
    hidden = invisible;
    await list();
    if (hall && !signal.aborted) follow(!hidden);
    form.hidden = false;
  }
  form.onsubmit = async event => {
    event.preventDefault();
    if (send.disabled) return;
    let words;
    try { words = proseInput(input.value.trim()); } catch (error) { receipt.textContent = error.message; return; }
    if (!words || !words.isWellFormed() || [...words].length > 280) {
      receipt.textContent = '请说 1–280 字，长信请用消息。';
      return;
    }
    const listener = target.value ? target.selectedOptions[0].label : '对这里的所有人';
    const audience = target.value ? {presence_id: target.value} : {place};
    send.disabled = input.readOnly = target.disabled = true;
    receipt.textContent = '正在说…';
    try {
      const {outcome} = await call('say', {route, ...audience, text: words});
      receipt.textContent = outcomes[outcome] ?? uncertain;
      if (['spoken', 'steer', 'view', 'wait'].includes(outcome)) {
        voice(`我（${listener}）`, words);
        input.value = '';
      }
    } catch (error) {
      receipt.textContent = error.cause >= 400 && error.cause < 500 && error.cause !== 408 ? '未能说出，请核对字数和对象。' : uncertain;
    } finally {
      send.disabled = signal.aborted;
      input.readOnly = target.disabled = false;
    }
  };
  function announce(who, words) {
    popup?.remove();
    const box = popup = text('aside', '', 'panel interruption');
    box.popover = 'manual';
    box.setAttribute('role', 'status');
    const close = text('button', '收起', 'quiet');
    close.onclick = () => box.remove();
    box.append(close, text('strong', `${hall ? '大厅' : label}插话 · ${who}`), text('p', words));
    const parent = [...document.querySelectorAll('dialog[open]')].at(-1) ?? document.body;
    parent.append(box);
    box.showPopover();
    setTimeout(() => {
      box.remove();
      if (popup === box) popup = null;
    }, 60000);
  }
  if (automatic) {
    state.textContent = '正在连接…';
    (spot.hidden ? hide : show).click();
  }
  return {open, leave, spot, signal};
}
