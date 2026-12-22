// Explicit signed operations only. No read token, preview, message or pending write.
import {api, member, notice, run} from './runtime.js';
import {$, download, hex, text} from './ui.js';

const chunk = 32768;
const secret = () => hex(crypto.getRandomValues(new Uint8Array(32)));
const hash = async bytes => hex(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)));
const pause = () => new Promise(resolve => setTimeout(resolve, 400));
const call = (operation, data) => api('relay', {operation, ...data}, 'volatile');
function verify(ok) {
  if (!ok) throw Error('中转校验失败');
}

async function put(peer_id, file, progress) {
  const {size} = file;
  const {boot, issued} = await call('prepare', {});
  const token = secret();
  const {transfer} = await call('create', {peer_id, boot, issued, size, secret: token});
  // The foreground write locks the composer. Leave the sender a way to stop it.
  const stop = text('button', '停止发送', 'quiet');
  stop.onclick = () => { stop.disabled = true; stop.textContent = '正在停止…'; };
  notice(`正在寄给 ${peer_id} `);
  $('notice').append(stop);
  try {
    const sent = await upload(file, {transfer, secret: token}, progress, stop);
    if (sent && !stop.disabled) return '上传完成，不代表对方已收完。请刷新中转清单核对。';
    return await revoke(transfer);
  } finally {
    stop.remove();
  }
}

async function revoke(transfer) {
  await call('revoke', {transfer});
  return '已停止中转。已交出的部分无法收回。';
}

async function upload(file, binding, progress, stop) {
  const {size} = file;
  const bytes = new Uint8Array(size);
  for (let offset = 0; offset < size; offset += chunk) {
    const block = new Uint8Array(await file.slice(offset, offset + chunk).arrayBuffer());
    verify(block.length === Math.min(chunk, size - offset));
    bytes.set(block, offset);
    const part = {...binding, offset, block_hash: await hash(block)};
    let result;
    do {
      if (stop.disabled) return false;
      result = await call('push', {...part, block: btoa(String.fromCharCode(...block))});
      while (result.wait) {
        progress.textContent = `等待接收端 · 已上传 ${offset} 字节`;
        await pause();
        if (stop.disabled) return false;
        result = await call('probe', part);
      }
    } while (result.received === offset);
    verify(result.received === offset + block.length);
    progress.textContent = `已上传 ${result.received} / ${size} 字节`;
  }
  const file_hash = await hash(bytes);
  if (stop.disabled) return false;
  verify((await call('finish', {...binding, file_hash})).uploaded);
  return true;
}

async function take({transfer, size}, progress) {
  verify(Number.isSafeInteger(size) && size >= 0);
  const bytes = new Uint8Array(size);
  const binding = {transfer, secret: secret()};
  const item = await call('claim', binding);
  verify(item.transfer === transfer && item.size === size && item.recipient === member);
  let offset = 0;
  while (true) {
    const result = await call('pull', {...binding, offset});
    verify(result.offset === offset);
    if (result.wait) {
      progress.textContent = `等待发送端 · 已接收 ${offset} 字节`;
      await pause();
    } else if (result.file_hash) {
      verify(offset === size && result.file_hash === await hash(bytes));
      verify((await call('complete', {...binding, file_hash: result.file_hash})).complete);
      download('yonder-transfer.bin', bytes, false);
      return '校验通过，已请求浏览器保存。请检查下载目录，无法再次领取。';
    } else {
      const block = Uint8Array.from(atob(result.block), c => c.charCodeAt(0));
      verify(block.length && block.length === Math.min(chunk, size - offset) && result.block_hash === await hash(block));
      bytes.set(block, offset);
      offset += block.length;
      progress.textContent = `已接收 ${offset} / ${size} 字节`;
    }
  }
}

export function relayPanel(initialPeer) {
  const panel = text('details', '');
  const address = document.createElement('input');
  Object.assign(address, {id: 'relayPeer', value: initialPeer, placeholder: '收件人完整成员 ID', autocomplete: 'off'});
  const file = document.createElement('input');
  Object.assign(file, {type: 'file', id: 'relayFile', autocomplete: 'off'});
  const upload = text('button', '发送文件');
  const refresh = text('button', '刷新中转清单', 'quiet');
  refresh.id = 'relayList';
  upload.id = 'relayPut';
  const rows = text('div', ''), progress = text('small', '');
  panel.append(text('summary', '收发文件'), text('small', '直接递给一位成员，不发到会话。仅一次领取，服务端可读。无进展 5 分钟过期，网页中断不能续传。'),
    address, file, upload, refresh, progress, rows);
  function transfer(fn) {
    run(async () => {
      rows.replaceChildren();
      progress.textContent = '正在中转…';
      try { return await fn(); }
      catch { throw Error('中转未确认，可能已被领取、过期、受限或中断。请刷新清单，不要重复发送或领取。'); }
      finally { progress.textContent = ''; }
    }, true);
  }
  upload.onclick = () => {
    const source = file.files[0];
    if (!source) return run(() => '请选择文件。');
    const peer = address.value.trim();
    if (!/^[0-7][\da-f]{15}$/.test(peer) || peer === member) return run(() => '请核对收件人的完整成员 ID。');
    if (!confirm(`确认有权向 ${peer} 发送这份文件？服务端可读，已交出的部分无法收回。`)) return;
    file.value = '';
    transfer(() => put(peer, source, progress));
  };
  refresh.onclick = () => run(async () => {
    rows.replaceChildren();
    const {items} = await call('list', {});
    if (!items.length) rows.append(text('small', '暂无中转文件'));
    for (const item of items) {
      const incoming = item.recipient === member;
      const row = text('div', `${incoming ? '来自 ' + item.sender : '寄给 ' + item.recipient} · ${item.uploaded ? '已上传' : '上传中'} ${item.received}/${item.size} 字节`);
      row.append(text('small', `${item.transfer} · 截止 ${new Date(item.expires_at).toLocaleString()}`));
      if (item.claimed) row.append(text('small', '已独占领取'));
      if (!incoming || !item.claimed) {
        const button = text('button', incoming ? '领取并下载' : '撤销');
        button.className = incoming ? 'relayTake' : 'relayRevoke';
        button.onclick = () => {
          if (incoming) {
            if (confirm('确认领取不可信文件？失败也不能再次领取，请勿打开或执行。')) transfer(() => take(item, progress));
          } else transfer(() => revoke(item.transfer));
        };
        row.append(button);
      }
      rows.append(row);
    }
  });
  return panel;
}
