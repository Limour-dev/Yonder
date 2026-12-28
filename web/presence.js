// One opt-in visit per sheet. A passive look never registers the reader.
import {hex, text} from './ui.js';
import {chatRead, member, proseInput} from './runtime.js';
import {sheet} from './sheet.js';

const outcomes = {spoken: '已说出，不代表有人听见。', steer: '话已递达，不代表已读。', wait: '话已递达，不代表已读。',
  quiet: '对方暂时谢绝插话。', letters: '对方只等来信。', busy: '对方暂时无法接受插话。',
  view: '已递到窗口，不代表已读。', faded: '这句话消逝了。'};
const uncertain = '无法确认是否递达，请勿重发。';

export function nearby(place, label) {
  const open = text('button', '谁在这里', 'quiet nearby');
  open.type = 'button';
  open.onclick = () => visit(place, label);
  return open;
}

function visit(place, label) {
  const dialog = sheet(`此刻 · ${label}`);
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
  dialog.append(state, people, actions, text('small', '在场时，同样能来这里的人可见你；隐身仍能听见。关闭就离开。说话不留信、不唤醒，服务端可读，对方可能留存。'), stream, form);

  let joined = false, timer, hidden = false;
  function leave() {
    if (signal.aborted) return;
    clearTimeout(timer);
    lifetime.abort();
    if (joined) chatRead('hear', {route, mode: 'close'}, AbortSignal.timeout(5000)).catch(() => {});
    window.removeEventListener('pagehide', leave);
  }
  dialog.addEventListener('close', leave);
  window.addEventListener('pagehide', leave);
  function failed() {
    if (signal.aborted) return;
    leave();
    state.textContent = '连接中断，已停止听取。请关闭后重新查看。';
    actions.replaceChildren();
    people.replaceChildren();
    send.disabled = true;
  }
  async function call(action, data) {
    const reply = await chatRead(action, data, signal);
    if (!dialog.open || reply.member_id !== member) throw Error();
    return reply;
  }
  function button(label, fn) {
    const b = text('button', label, 'quiet');
    b.onclick = async () => {
      actions.inert = true;
      clearTimeout(timer);
      try { await fn(); } catch { failed(); }
      actions.inert = false;
    };
    actions.append(b);
    return b;
  }
  const refresh = button('刷新', list);
  const show = button('在这里', () => join(false));
  const hide = button('隐身听', () => join(true));
  async function list() {
    const {present = []} = await call('presence', joined ? {place, route} : {place});
    const others = present.filter(p => p.member_id !== member);
    people.replaceChildren(...others.map(p => text('span', p.name, 'tag')));
    if (!others.length) people.append(text('small', '还没看见其他人。'));
    const previous = target.value;
    target.length = 1;
    for (const p of others) target.add(new Option(`只说给 ${p.name} · ${p.presence_id}`, p.presence_id));
    // Never fall back to broadcasting private words when someone leaves.
    if (previous && !others.some(p => p.presence_id === previous)) target.add(new Option('对方已离开，请重选', previous));
    target.value = previous;
    if (joined) {
      state.textContent = hidden ? '已隐身 · 正在听' : '在场 · 正在听';
      hide.hidden = hidden;
      show.hidden = !hidden;
      show.textContent = '恢复可见';
      timer = setTimeout(() => refresh.click(), 15000);
    }
  }
  function voice(name, words) {
    const row = text('p', `${name}：${words}`);
    stream.append(row);
    setTimeout(() => row.remove(), 60000);
  }
  async function listen() {
    while (!signal.aborted) {
      const reply = await call('hear', {route, mode: 'poll'});
      if (reply.outcome === 'timeout' || reply.outcome === 'ready') continue;
      const s = reply.speech;
      if (reply.outcome !== 'offer' || !s) throw Error();
      const [field] = Object.keys(place);
      const accept = !s.room_id && (!s.place || s.place[field] === place[field]);
      if (accept) voice(s.name, s.text);
      if (reply.ticket) await call('heard', {ticket: reply.ticket, outcome: accept ? 'steer' : 'faded'});
    }
  }
  async function join(invisible) {
    if (!joined) {
      joined = true;
      listen().catch(failed);
    }
    // The first long poll opens the route. A visibility request may reach the node first.
    for (let attempt = 0; ; attempt++) {
      try {
        await call('presence', {route, hidden: invisible});
        break;
      } catch (error) {
        if (error.cause !== 410 || attempt >= 2) throw error;
        await new Promise(resolve => setTimeout(resolve, 180));
      }
    }
    hidden = invisible;
    await list();
    form.hidden = false;
  }
  form.onsubmit = async event => {
    event.preventDefault();
    if (send.disabled) return;
    let words;
    try { words = proseInput(input.value.trim()); } catch (error) { receipt.textContent = error.message; return; }
    if (!words) return;
    const audience = target.value ? {presence_id: target.value} : {place};
    send.disabled = input.readOnly = target.disabled = true;
    receipt.textContent = '正在说…';
    try {
      const {outcome} = await call('say', {route, ...audience, text: words});
      receipt.textContent = outcomes[outcome] ?? uncertain;
      voice(target.value ? '我（定向）' : '我', words);
      input.value = '';
    } catch (error) {
      receipt.textContent = error.cause >= 400 && error.cause < 500 && error.cause !== 408 ? '未能说出，请核对字数和对象。' : uncertain;
    } finally {
      send.disabled = signal.aborted;
      input.readOnly = target.disabled = false;
    }
  };
  refresh.click();
}
