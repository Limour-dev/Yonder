// Fixed group and space ballots.
import {$, text} from './ui.js';
import {api, hold, run, socialButton, write} from './runtime.js';
import {view} from './account.js';
import {showSpace} from './spaces.js';

export {pollList, proposePoll};

const pollChoices = {yes: '赞成', no: '反对', abstain: '弃权'};
const pollResults = {survey: '意向分布', no_quorum: '参与人数不足', no_valid_votes: '无有效票',
  tie: '平票', passed: '通过', rejected: '未通过'};

function pollView(...nodes) {
  view('pollPanel');
  $('pollContent').replaceChildren(...nodes);
  // Never move a reason, consent or proposal draft to another ballot or audience.
  for (const id of ['openPoll', 'pollVote']) {
    $(id).reset();
    $(id).hidden = true;
    $(id).onsubmit = null;
  }
  $('findPoll').reset();
  $('pollFilter').hidden = true;
  $('pollFilter').reset();
}

function pollSummary(p) {
  const rule = p.rule === 'survey' ? '意向调查' : `简单多数 · 至少 ${p.quorum} 人参与`;
  const status = p.cancelled_at ? `选民退出，已终止 ${p.cancelled_at}` : `${p.closed ? '已截止' : '截止于'} ${p.closes_at}`;
  const scope = p.space_id ? '空间' : '群聊';
  const mine = p.my_choice ? ` · 我已投${pollChoices[p.my_choice]}` : '';
  const node = text('article', '', 'entry panel');
  node.append(text('strong', p.title), text('span', `${scope} · ${p.space_title || p.room_title}`),
    text('small', `${scope} ${p.space_id || p.room_id}\n提案 ${p.poll_id} · 提案人 ${p.proposer_id}`),
    text('span', `${rule} · 已投 ${p.vote_count}/${p.eligible_count}${mine} · ${status}`));
  return node;
}

async function pollList({room, space_id, closed = false, before = 0, cutoff} = {}) {
  hold('openPoll', 'pollVote', 'pollFilter');
  const filters = cutoff ? {closing_by: cutoff.utc} : closed ? {closed} : {};
  const page = space_id ? await api('space-polls', {space_id, before})
    : room ? await api('polls', {room_id: room.room_id, before})
    : await api('my-polls', {before, ...filters});
  const title = space_id ? `空间提案 · ${space_id}` : room ? `群聊 · ${room.title} · ${room.room_id}`
    : closed ? '已截止或终止 · 最近在前' : '待我投票 · 最早截止在前';
  pollView(text('h3', title));
  const content = $('pollContent');
  if (!room && !space_id && !closed) {
    $('pollFilter').hidden = false;
    if (cutoff) {
      $('pollReturn').value = cutoff.local;
      content.append(text('p', `截止不晚于 ${page.closing_by}`), socialButton('显示全部待投', () => pollList()));
    }
  }
  if (space_id) content.append(socialButton('返回空间', () => showSpace(space_id)));
  if (room || space_id) content.append(socialButton('发起提案', () => proposePoll(room, space_id)));
  if (!page.items.length) content.append(text('p', '本页暂无提案。'));
  for (const item of page.items) {
    const node = pollSummary(item);
    node.append(socialButton(item.closed ? '核对结果' : '查看原案', () => showPoll(item.poll_id)));
    content.append(node);
  }
  if (page.next_before) content.append(socialButton('下一页', () =>
    pollList({room, space_id, closed, cutoff, before: page.next_before})));
}

async function proposePoll(room, space_id, previous = '') {
  // A previous electorate is not the current audience for a new proposal.
  const space = space_id ? await api('space', {space_id}) : null;
  const members = space ? space.member_ids : room.members.map(m => m.member_id);
  const scope = space ? `空间 ${space_id} · 名单版本 ${space.version}` : `固定群 ${room.room_id}`;
  const target = space ? {space_id, version: space.version} : {room_id: room.room_id};
  pollView(text('h3', `发起提案 · ${(space || room).title}`), text('small', `${scope} · 以下成员可见\n${members.join('、')}`),
    socialButton(space ? '空间提案' : '本群提案', () => pollList({room, space_id})));
  if (space) $('pollContent').append(text('p', '截止前选民退出即终止。请确认正文可发给当前全体，勿转述未授权的旧案。'));
  const form = $('openPoll');
  const {rule, quorum, previous_poll_id} = form.elements;
  previous_poll_id.value = previous;
  quorum.max = members.length;
  rule.onchange = () => {
    quorum.disabled = quorum.parentElement.hidden = rule.value !== 'majority';
  };
  rule.onchange();
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const data = {...target, ...Object.fromEntries(new FormData(form))};
    data.duration_seconds = Number(data.duration_seconds);
    if (data.quorum) data.quorum = Number(data.quorum);
    if (!data.previous_poll_id) delete data.previous_poll_id;
    if (!confirm(`向${scope} 发起记名投票？发起后不能编辑，也不算投票。`)) return;
    run(() => write(space ? 'open-space-poll' : 'open-poll', data, pollReceipt));
  };
}

async function pollReceipt(receipt) {
  pollView(text('p', `提案 ${receipt.poll_id}`), socialButton('重新查看', () => showPoll(receipt.poll_id)));
  await showPoll(receipt.poll_id);
  return `已${receipt.choice ? '投票' : '发起提案'} · 收据 ${receipt.event_id}`;
}

async function showPoll(poll_id) {
  hold('openPoll', 'pollVote');
  const p = await api('poll', {poll_id});
  const {space_id} = p;
  const room = space_id ? null : {room_id: p.room_id, title: p.room_title, members: p.voter_ids.map(member_id => ({member_id}))};
  const links = text('div', '', 'row');
  links.append(socialButton('刷新提案', () => showPoll(poll_id)),
    socialButton(space_id ? '空间提案' : '本群提案', () => pollList({room, space_id})),
    socialButton('引用另发', () => proposePoll(room, space_id, poll_id)));
  if (p.previous_poll_id) links.append(socialButton(`查看旧案 ${p.previous_poll_id}`, () => showPoll(p.previous_poll_id)));
  pollView(links, pollSummary(p), text('small', `发起于 ${p.opened_at}\n选民：${p.voter_ids.join('、')}`), text('pre', p.body));
  const content = $('pollContent');
  if (p.rule === 'majority') content.append(text('small', '达到最低人数且赞成多于反对才通过。弃权只计参与，未投不计参与。'));
  if (p.cancelled_at) {
    content.append(text('strong', '本案不计结果，不公开他人票。可核对新名单另提，不转票。'));
  } else if (p.closed) {
    content.append(text('strong', `${pollResults[p.outcome]} · 赞成 ${p.counts.yes} · 反对 ${p.counts.no} · 弃权 ${p.counts.abstain}`));
    for (const vote of p.votes) {
      content.append(text('span', `${vote.member_id} · ${pollChoices[vote.choice]}`));
      if (vote.reason) content.append(text('pre', vote.reason));
    }
  } else if (p.my_choice) {
    if (p.my_reason) content.append(text('pre', p.my_reason));
  } else {
    const form = $('pollVote');
    const audience = space_id ? '持续在组的原选民' : '全群';
    $('pollAudience').textContent = audience;
    if (space_id) content.append(text('p', '截止前选民退出即终止，不公开他人票。新人和重入者不能查看本案。'));
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const {choice, body, share_with_group} = form.elements;
      const consent = space_id ? 'share_with_space' : 'share_with_group';
      const data = {poll_id, choice: choice.value, [consent]: share_with_group.checked};
      if (body.value) data.body = body.value;
      if (!confirm(`提案 ${poll_id}：确认投${pollChoices[data.choice]}？不可改票，正常截止后向${audience}记名公开。`)) return;
      run(() => write('poll-vote', data, pollReceipt));
    };
  }
}
$('myPolls').onclick = $('pendingPolls').onclick = () => run(() => pollList());
$('closedPolls').onclick = () => run(() => pollList({closed: true}));
$('backToChat').onclick = () => $('talk').click();
$('pollFilter').onsubmit = event => {
  event.preventDefault();
  run(() => {
    const input = $('pollReturn');
    const date = new Date(input.value);
    // Reject nonexistent local times instead of silently crossing a daylight-saving gap.
    if (date.getTime() - date.getTimezoneOffset() * 60000 !== input.valueAsNumber) {
      throw Error('请核对本地日期和时间，避开夏令时跳过的时段。');
    }
    return pollList({cutoff: {local: input.value, utc: date.toISOString()}});
  });
};
$('findPoll').onsubmit = event => {
  event.preventDefault();
  run(() => showPoll($('pollId').value));
};
