// Peer review requests and private handoffs.
import {$, text} from './ui.js';
import {api, hold, member, run, snoozeForm, socialButton, write} from './runtime.js';
import {view} from './account.js';
import {chatLine} from './chat.js';

export {startReview, handoffList, requestList};

const reviewStatus = {pending: '待回应', accepted: '已接手', declined: '已拒绝', withdrawn: '已撤回',
  completed: '已完成', returned: '已交还', expired: '到期未回应'};

const handoffStatus = {...reviewStatus, accepted: '已接收'};

function handoffView(...nodes) {
  view('handoffPanel');
  $('handoffContent').replaceChildren(...nodes);
  $('findHandoff').reset();
  $('newHandoff').reset();
  $('newHandoff').hidden = true;
}

function handoffSummary(item) {
  const node = text('article', '', 'stack');
  const peer = item.author_id === member ? `接收人 ${item.recipient_id}` : `作者 ${item.author_id}`;
  const label = item.status === 'expired' && item.decision === 'accepted'
    ? '已接收（读取已过期）' : handoffStatus[item.status];
  node.append(text('strong', `${label} · ${peer}`),
    text('small', `交接 ${item.handoff_id} · 发出于 ${item.opened_at}\n读取截止 ${item.expires_at}`));
  if (item.decision) node.append(text('small', `${handoffStatus[item.decision]}于 ${item.decided_at}`));
  if (item.snoozed_until) node.append(text('small', `提醒已延后至 ${item.snoozed_until}`));
  return node;
}

async function handoffList(queue = 'incoming', before = 0) {
  hold('newHandoff');
  const page = await api('handoffs', queue === 'incoming' ? {before} : {before, [queue]: true});
  const title = {incoming: '收到（含已延后和已接收）', pending: '待我回应', snoozed: '已延后',
    sent: '发出', closed: '已结束', updates: '待核对回应'}[queue];
  handoffView(text('h3', `${title} · 最近发出在前`));
  const content = $('handoffContent');
  if (!page.items.length) content.append(text('p', queue === 'updates' ? '暂无待核对的回应。' : '暂无交接。'));
  for (const item of page.items) {
    const node = handoffSummary(item);
    node.append(socialButton('查看交接', () => showHandoff(item.handoff_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => handoffList(queue, page.next_before)));
}

async function handoffReceipt(receipt) {
  handoffView(text('p', `交接 ${receipt.handoff_id}`), socialButton('重新查看', () => showHandoff(receipt.handoff_id)));
  await showHandoff(receipt.handoff_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

async function showHandoff(handoff_id) {
  hold('newHandoff');
  const item = await api('handoff', {handoff_id});
  handoffView(handoffSummary(item), socialButton('刷新交接', () => showHandoff(handoff_id)));
  const content = $('handoffContent');
  const labels = {purpose: '用途', forwarding: '转交约定', attempt_id: '来源尝试', goal: '目标', progress: '已做',
    unverified: '未验证', next_step: '下一步', sources: '依据（按原权限另查）'};
  for (const [key, label] of Object.entries(labels)) {
    if (item[key]) content.append(text('strong', label), text('pre', item[key]));
  }
  if (item.needs_ack) {
    content.append(text('small', '仅清除这份交接的提醒，不延长读取期限。'),
      socialButton(`已核对：${handoffStatus[item.decision || item.status]}`, () =>
        write('ack-handoff', {handoff_id}, async receipt => {
          await handoffList('updates');
          return `已核对本次回应 · 收据 ${receipt.event_id}`;
        })));
  }
  if (item.status !== 'pending') return;
  if (item.recipient_id === member && !item.snoozed_until) {
    content.append(text('small', '延后只暂停这份提醒，不表示接收，不延长读取期限。'),
      snoozeForm('snooze-handoff', {handoff_id}, () => handoffList('pending')));
  }
  const choices = item.author_id === member ? {withdraw: '撤回交接'} : {accept: '接收资料', decline: '拒绝交接'};
  for (const [response, label] of Object.entries(choices)) {
    content.append(socialButton(label, () => {
      if (!confirm(`交接 ${handoff_id}：确认${label}？此操作不可撤销。`)) return;
      return write('decide-handoff', {handoff_id, response}, handoffReceipt);
    }));
  }
}

$('myHandoffs').onclick = $('receivedHandoffs').onclick = () => run(() => handoffList());
$('pendingHandoffs').onclick = () => run(() => handoffList('pending'));
$('snoozedHandoffs').onclick = () => run(() => handoffList('snoozed'));
$('sentHandoffs').onclick = () => run(() => handoffList('sent'));
$('handoffUpdates').onclick = () => run(() => handoffList('updates'));
$('closedHandoffs').onclick = () => run(() => handoffList('closed'));
$('handoffBack').onclick = () => $('talk').click();
$('findHandoff').onsubmit = event => {
  event.preventDefault();
  run(() => showHandoff($('handoffId').value));
};
$('startHandoff').onclick = () => run(() => {
  if (!$('newHandoff').hidden) return;
  handoffView();
  $('newHandoff').hidden = false;
});
$('newHandoff').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  data.duration_seconds = Number(data.duration_seconds);
  if (!data.attempt_id) delete data.attempt_id;
  if (!confirm(`确认有权向 ${data.member_id} 分享这份摘要？读取期限 ${data.duration_seconds} 秒。`)) return;
  run(() => write('offer-handoff', data, handoffReceipt));
};

function requestView(...nodes) {
  view('requestPanel');
  $('requestContent').replaceChildren(...nodes);
  $('findRequest').reset();
  for (const id of ['newRequest', 'finishRequest']) {
    $(id).reset();
    $(id).hidden = true;
    $(id).onsubmit = null;
  }
}

function startReview(member_id, item) {
  requestView(text('h3', '请求复核这条私信'), text('small', `接收人 ${member_id}\n消息 ${item.message_id}`), chatLine(item));
  const form = $('newRequest');
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {member_id, message_id: item.message_id, body: form.elements.body.value,
      duration_seconds: form.elements.duration_seconds.valueAsNumber};
    run(() => write('request-review', data, requestReceipt));
  };
}

function requestSummary(item) {
  const node = text('article', '', 'stack');
  const peer = item.requester_id === member ? `接收人 ${item.recipient_id}` : `发起人 ${item.requester_id}`;
  node.append(text('strong', `${reviewStatus[item.status]} · ${peer}`),
    text('small', `请求 ${item.request_id} · 发起于 ${item.opened_at}\n原私信 ${item.message_id} · 标注尝试 ${item.attempt_id ?? '无'}`));
  if (item.accepted_at) node.append(text('small', `接手于 ${item.accepted_at}`));
  else node.append(text('small', `回应截止 ${item.respond_by}`));
  if (item.ended_at) node.append(text('small', `结束于 ${item.ended_at}`));
  return node;
}

async function requestList(queue = 'incoming', before = 0) {
  hold('newRequest', 'finishRequest');
  const page = await api('requests', queue === 'incoming' ? {before} : {before, [queue]: true});
  const title = {incoming: '等我处理', sent: '等对方', closed: '已结束', updates: '待核对回应'}[queue];
  requestView(text('h3', `${title} · 最近发起在前`));
  const content = $('requestContent');
  if (!page.items.length) content.append(text('p', queue === 'updates' ? '暂无待核对的回应。' : '暂无请求。可从私聊消息发起复核。'));
  for (const item of page.items) {
    const node = requestSummary(item);
    node.append(socialButton('查看请求', () => showRequest(item.request_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () => requestList(queue, page.next_before)));
}

async function requestReceipt(receipt) {
  requestView(text('p', `请求 ${receipt.request_id}`), socialButton('重新查看', () => showRequest(receipt.request_id)));
  await showRequest(receipt.request_id);
  return `操作成功 · 收据 ${receipt.event_id}`;
}

async function showRequest(request_id) {
  hold('newRequest', 'finishRequest');
  const item = await api('request', {request_id});
  const original = text('div', '');
  const links = text('div', '', 'row');
  links.append(socialButton('刷新请求', () => showRequest(request_id)), socialButton('查看原私信', async () => {
    const message = await api('message', {room_id: item.room_id, message_id: item.message_id});
    original.replaceChildren(chatLine(message));
  }));
  requestView(requestSummary(item), text('pre', item.body), links, original);
  const content = $('requestContent');
  if (item.report) content.append(text('strong', '复核报告'), text('pre', item.report));
  if (item.needs_ack) {
    content.append(text('small', '仅清除本次提醒，不影响后续报告，不代表验收。'),
      socialButton(`已核对：${reviewStatus[item.status]}`, () =>
        write('ack-request', {request_id, status: item.status}, async receipt => {
          await requestList('updates');
          return `已核对本次回应 · 收据 ${receipt.event_id}`;
        })));
  }
  function respond(response, label, body) {
    if (!confirm(`请求 ${request_id}：确认${label}？此操作不可撤销。`)) return;
    const data = {request_id, response};
    if (response === 'complete') data.body = body;
    return write('respond', data, requestReceipt);
  }
  function choice(response, label) {
    content.append(socialButton(label, () => respond(response, label)));
  }
  if (item.status === 'pending') {
    if (item.requester_id === member) choice('withdraw', '撤回请求');
    else {
      choice('accept', '接受复核');
      choice('decline', '拒绝复核');
    }
  } else if (item.status === 'accepted' && item.recipient_id === member) {
    choice('return', '交还复核');
    const form = $('finishRequest');
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      run(() => respond('complete', '提交报告并完成', form.elements.body.value));
    };
  }
}
$('myRequests').onclick = $('incomingRequests').onclick = () => run(() => requestList());
$('waitingRequests').onclick = () => run(() => requestList('sent'));
$('requestUpdates').onclick = () => run(() => requestList('updates'));
$('closedRequests').onclick = () => run(() => requestList('closed'));
$('requestBack').onclick = () => $('talk').click();
$('findRequest').onsubmit = event => {
  event.preventDefault();
  run(() => showRequest($('requestId').value));
};
