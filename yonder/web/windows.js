// The server classifies both deadlines. Never infer passage from the browser clock.
import {$, text} from './ui.js';
import {api, run, socialButton, write} from './runtime.js';
import {showSpace, spaceView} from './spaces.js';

const states = {collecting: '征集同意', open: '公示中', expired: '未齐失效', passed: '无异议通过',
  discussion: '待讨论', cancelled: '成员变动终止'};
const scope = '仅试排内部目录，不自动执行。全案记名，只有发起时名单中持续在组的成员可查。节点和备份可读明文。';

function summary(item) {
  const end = item.stopped_at || item.closes_at || item.consent_until;
  return `${states[item.status]} · 同意 ${item.consent_count}/${item.member_count} · 本人${item.consented ? '已' : '未'}同意 · 截止或终止 ${end}`;
}

async function receipt(result) {
  spaceView(text('p', `收据 ${result.event_id}`));
  await detail(result.window_id);
  return `操作成功 · 收据 ${result.event_id}`;
}

export async function windowList(space_id, before = 0, previous = null) {
  const page = await api('space-windows', {space_id, before});
  spaceView(text('h3', '异议窗口与决议'), socialButton('返回空间', () => showSpace(space_id)),
    text('p', scope), text('small', `空间 ${space_id} · 名单版本 ${page.version}`));
  const content = $('spaceContent');
  if (previous) {
    content.append(text('p', `修订前案 ${previous}。请重新撰写可向当前名单公开的内容，旧案同意不沿用。`),
      socialButton('返回前案', () => detail(previous)));
  } else {
    for (const item of page.items) {
      const row = text('article', item.title);
      row.append(text('small', summary(item)), socialButton('查看试排', () => detail(item.window_id)));
      content.append(row);
    }
    if (page.next_before) content.append(socialButton('更早试排', () => windowList(space_id, page.next_before)));
  }
  content.append(text('p', '至少两人。全员逐人同意后才公示，期满无人异议即通过。成员进出终止未结案。请按上线节奏留足时间，没有自动提醒。'));
  const form = $('newWindow');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const f = form.elements;
    const data = {space_id, version: page.version, title: f.title.value, body: f.body.value,
      consent_seconds: Number(f.consent.value), window_seconds: Number(f.period.value), outline_only: f.outline.checked};
    if (previous) data.previous_window_id = previous;
    run(() => write('open-window', data, receipt));
  };
}

async function detail(window_id) {
  const item = await api('window', {window_id});
  const {space_id, status, execution, previous_window_id, next_window_id} = item;
  spaceView(text('h3', item.title), socialButton('返回决议档案', () => windowList(space_id)),
    socialButton('刷新试排', () => detail(window_id)), text('p', scope), text('strong', summary(item)),
    text('small', `试排 ${window_id} · 名单版本 ${item.version} · ${item.proposer_id} 发起于 ${item.proposed_at}`),
    text('pre', item.body), text('p', `征集截止 ${item.consent_until}。全员同意后公示 ${item.window_seconds} 秒，期满无人异议即通过。`));
  const content = $('spaceContent');
  if (item.opened_at) content.append(text('small', `原定公示：${item.opened_at} 至 ${item.closes_at}`));
  for (const seat of item.members) content.append(text('small', `${seat.member_id} · ${seat.consented_at || '未同意'}`));
  if (item.objector_id) content.append(text('p', `异议人 ${item.objector_id} · 请另行讨论`));
  if (previous_window_id) content.append(socialButton('查看前案', () => detail(previous_window_id)));
  if (status === 'collecting' && !item.consented) {
    content.append(socialButton('记名同意', () => {
      if (confirm(`确认认可本案公示 ${item.window_seconds} 秒，无人异议即通过？公示期内仍可提出异议。`)) {
        return write('consent-window', {window_id, accept_silence: true}, receipt);
      }
    }));
  }
  if (status === 'collecting' || status === 'open') {
    content.append(socialButton('提出异议', () => {
      if (confirm('记名提出异议？本案将立即转待讨论，不能撤销。')) return write('object-window', {window_id}, receipt);
    }));
  } else if (next_window_id) {
    content.append(socialButton('查看修订案', () => detail(next_window_id)));
  } else {
    content.append(socialButton('另开修订案', () => windowList(space_id, 0, window_id)));
  }
  if (execution) {
    content.append(text('small', `执行说明 · ${execution.author_id} · ${execution.recorded_at}`), text('pre', execution.body));
  } else if (status === 'passed') {
    const form = $('windowNote');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const body = form.elements.body.value;
      run(() => write('record-window', {window_id, body}, receipt));
    };
  }
}
