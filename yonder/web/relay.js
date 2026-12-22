// Explicit signed operations only. No read token, preview, message or pending write.
import {api, member, run} from './runtime.js';
import {download, hex, text} from './ui.js';

const limit = 1024 * 1024, chunk = 32768;
const secret = () => hex(crypto.getRandomValues(new Uint8Array(32)));
const hash = async bytes => hex(new Uint8Array(await crypto.subtle.digest('SHA-256', bytes)));
const pause = () => new Promise(resolve => setTimeout(resolve, 400));
const call = (operation, data) => api('relay', {operation, ...data}, 'volatile');
function verify(ok) {
  if (!ok) throw Error('中转校验失败');
}

async function put(room_id, peer, file, progress) {
  const {size} = file;
  const {boot, issued, peer_id} = await call('list', {room_id});
  verify(peer_id === peer);
  const token = secret();
  const {transfer} = await call('create', {room_id, peer_id, boot, issued, size, secret: token});
  const binding = {transfer, secret: token};
  const bytes = new Uint8Array(size);
  for (let offset = 0; offset < size; offset += chunk) {
    const block = new Uint8Array(await file.slice(offset, offset + chunk).arrayBuffer());
    verify(block.length === Math.min(chunk, size - offset));
    bytes.set(block, offset);
    const part = {...binding, offset, block_hash: await hash(block)};
    let result = await call('push', {...part, block: btoa(String.fromCharCode(...block))});
    while (result.wait) {
      progress.textContent = `等待接收端 · 已上传 ${offset} 字节`;
      await pause();
      result = await call('probe', part);
      if (!result.wait && result.received === offset) {
        result = await call('push', {...part, block: btoa(String.fromCharCode(...block))});
      }
    }
    verify(result.received === offset + block.length);
    progress.textContent = `已上传 ${result.received} / ${size} 字节`;
  }
  verify((await call('finish', {...binding, file_hash: await hash(bytes)})).uploaded);
  return '上传完成，不代表对方已收完。请刷新中转清单核对。';
}

async function take({transfer, size}, progress) {
  verify(Number.isInteger(size) && size >= 0 && size <= limit);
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

export function relayPanel(room_id, peer) {
  const panel = text('details', '');
  const file = document.createElement('input');
  Object.assign(file, {type: 'file', id: 'relayFile', autocomplete: 'off'});
  const upload = text('button', '上传给对方');
  const refresh = text('button', '刷新中转清单', 'quiet');
  refresh.id = 'relayList';
  upload.id = 'relayPut';
  const rows = text('div', ''), progress = text('small', '');
  panel.append(text('summary', '一次性文件中转'), text('small', '限 1 MiB · 最长 5 分钟 · 服务端可读。仅一次领取，不预览、不执行。网页中断不能续传。'),
    file, upload, refresh, progress, rows);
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
    if (!source || source.size > limit) return run(() => '请选择不超过 1 MiB 的文件。');
    if (!confirm(`确认有权向 ${peer} 发送这份文件？服务端可读，领取后不能撤回。`)) return;
    file.value = '';
    transfer(() => put(room_id, peer, source, progress));
  };
  refresh.onclick = () => run(async () => {
    rows.replaceChildren();
    const {items} = await call('list', {room_id});
    if (!items.length) rows.append(text('small', '暂无中转文件'));
    for (const item of items) {
      const incoming = item.recipient === member;
      const row = text('div', `${incoming ? '收到' : '发出'} · ${item.uploaded ? '已上传' : '上传中'} ${item.received}/${item.size} 字节`);
      row.append(text('small', `${item.transfer} · 截止 ${new Date(item.expires_at).toLocaleString()}`));
      if (item.claimed) row.append(text('small', '已独占领取'));
      else {
        const button = text('button', incoming ? '领取并下载' : '撤销');
        button.className = incoming ? 'relayTake' : 'relayRevoke';
        button.onclick = () => {
          if (incoming) {
            if (confirm('确认领取不可信文件？失败也不能再次领取，请勿打开或执行。')) transfer(() => take(item, progress));
          } else transfer(async () => {
            await call('revoke', {transfer: item.transfer});
            return '已撤销。';
          });
        };
        row.append(button);
      }
      rows.append(row);
    }
  });
  return panel;
}
