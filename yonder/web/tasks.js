import {$, text, money, states, workStates, accessLabel, taskLabels, parseLabels} from './ui.js';
import {active, api, finish, hold, member, notice, pending, preview, remember, run, unlockAfterReceipt, write} from './runtime.js';
import {advanced, view, renderAccount} from './account.js';
import {list} from './listings.js';
import {renderClosing, attemptCard, card, review, reviewTime} from './cards.js';
import {budgetButton} from './market.js';
import {newConversation, showProfile, bindDirectory} from './chat.js';

export {childJobs, show, openEditor, reviewChanged};

let task;

function abandonRule() {
  return '提交前可留明文失败经验主动放弃，仅发布者和本轮接单者可查，节点和备份可读。无裁全退押，不记违约。';
}
const communicationLabels = {
  contact_method: '通讯方式', collaboration_window: '协作时段', expected_duration: '预计时长',
  response_expectation: '响应预期', offline_plan: '失联安排',
};

function showCommunication(notes) {
  $('communication').hidden = !notes;
  const box = $('communicationNotes');
  box.replaceChildren();
  if (!notes) return;
  for (const [key, label] of Object.entries(communicationLabels)) {
    if (notes[key]) box.append(text('strong', label), text('pre', notes[key]));
  }
}
function timedOptions(terms) {
  const options = {duration_seconds: terms.duration_seconds, extension_seconds: terms.extension_seconds,
    review_seconds: terms.review_seconds, fallback_seconds: terms.dispute.fallback_seconds};
  if (terms.subcontract) options.allow_subcontract = true;
  if (terms.penalty) options.penalty = true;
  return options;
}
function fallbackTerms({fallback_seconds}, official) {
  const source = official ? '初赏退回预算，预算关闭则回基金' : '初赏退回发布者';
  return `立案后 ${fallback_seconds || 259200} 秒初审截止，复审从申诉起等长。` +
    '初审多数、三票分歧或期满未决（含缺席）后 48 小时内可申诉一次；复审无多数维持有效初裁。' +
    `交付后无和解和有效裁决时，${source}。所有和解、无裁及非完整履约裁决均将追加与历史罚押退回原主。本轮全退押。`;
}
function signedTerms(row) {
  const {terms, jury_ready} = row;
  const shortage = jury_ready === false ? '按你接单复核，目前独立志愿者不足三人。' : '';
  return shortage + `约定受益人 ${terms.license_rule.beneficiary_id}。` + timedTerms(timedOptions(terms), terms.official, terms.sponsorship_count);
}
function timedTerms(data, official, sponsored = false) {
  const gate = data.penalty ? '明示未交付扣罚：签约须三名独立志愿者。放弃或超时自动立案，终裁违约才记责。放弃按各段实押减去未用部分（向下取整）为上限，超时最多全扣。可重开才转入赏金，否则全退押。本人重接成功只返还本人罚押一次，不算报酬。' :
    official || sponsored ? '公款或含公众追加：须有三名独立志愿者。' : '个人出资且无追加：独立志愿者不足三人仍可签约。';
  const arbitration = gate + '异议立即抽三席，核验到期未验收也自动立案抽席，向待投席位开放明文交付和异议；同一任务树相关方回避，另抽补位。两票整票一致形成初裁；复审另抽三人，可读申诉理由。复审整票多数立即结算，无多数维持有效初裁。仅完整履约付追加和历史罚押，部分履约须列许可项目。拒付且终裁认定故意虚假交付记违约，不扣押。人手不足，做完也可能无裁、无报酬。';
  const seconds = data.duration_seconds || 86400;
  return `限时 ${seconds} 秒 · 单人独占，接单起计，核实停机据实顺延。截止前提交即停表，超时无裁全退押。` +
    `接单者可在提交和截止前多次延期，每次从原截止点延长 ${data.extension_seconds || seconds} 秒，须追加与累计押金等额的 G，押金翻倍。累计工期不超过 7 天，执行不超过首发后 30 天。` +
    abandonRule() +
    (data.allow_subcontract ? '允许接单者自筹分包，关联公开、独立结算，主单责任不变，不授权转发资料。' : '不允许分包。') +
    `提交后 ${data.review_seconds || 259200} 秒内可验收或由任一方提出异议，个人离线照计。沉默不付款。异议不可撤回，冻结验收。和解仅分配初赏。` +
    arbitration + fallbackTerms(data, official) +
    '待接、争议和结算后合同对成员公开，执行与待验收期间仅双方可查，网页交付为明文，服务端可读，向双方展示。付款前仅核验与举证，实付才授非独占使用权，验收和完整履约覆盖整份交付，和解及部分履约仅限列项，不含公开或向上游转授。' +
    (official ? '受益人为本公会，不是验收人个人。' : '受益人为本单发布者。') + '首发待接 14 天，重开最多 7 天，待接可撤，到期或剩余时间不足一轮时按来源退款。手动验收付赏金、退全部押金。';
}

$('reload').onclick = () => run(() => task.state === 'submitted' ?
  refreshDelivery(task.task_id, task.attempt_id) : show(task.task_id));
// A child draft belongs to one attempt, not whichever detail was viewed last.
let draftParent, draftBudget;
function openEditor(parent = null, target = '', budget = null) {
  if (pending || active?.exclusive) return false;
  const form = $('post');
  if (advanced) $('timing').open = true;
  if (target || budget?.budget_id !== draftBudget?.budget_id || parent?.attempt_id !== draftParent?.attempt_id) {
    if ([...new FormData(form).values()].some(Boolean) && !confirm('清空已有草稿并起草新委托？')) return false;
    form.reset();
    form.elements.target_member_id.value = target;
    form.querySelector('details').open = Boolean(target);
  }
  if (active) finish(active);
  draftParent = parent;
  draftBudget = budget;
  $('editorTitle').textContent = parent ? '自筹发布子单' : '发布委托';
  $('parentContext').hidden = $('budget').hidden = !parent;
  $('projectContext').hidden = !budget;
  if (budget) {
    $('timing').open = true;
    $('editorTitle').textContent = '发布官方委托';
    $('projectContext').textContent = `预算 ${budget.budget_id} · 起草时可用 ${money(budget.available_g)} · \u2068${budget.title}\u2069。你负责验收，初赏从预算托管，退款归公。须填写执行时限。`;
  }
  $('partners').replaceChildren();
  if (parent) {
    $('parentTitle').textContent = parent.title;
    $('parentRef').textContent = parentReference(parent);
  }
  previewTerms();
  view('editor');
  notice('');
  return true;
}
function parentReference(row) {
  return `父单 ${row.task_id} · v${row.version} · 父尝试 ${row.attempt_id} · 执行截止 ${row.deadline_at}`;
}
$('create').onclick = () => openEditor();
$('subcontract').onclick = () => run(async () => {
  const {task_id, attempt_id} = task;
  const row = await api('show', {task_id, with_account: true});
  if (!row.can_subcontract || row.attempt_id !== attempt_id) throw Error('父尝试已变化或不能再分包，请刷新详情。');
  openEditor({...row, available: row.wallet.available_g});
});

async function choosePartner(before = 0) {
  const page = await api('inbox', {before});
  const partners = $('partners');
  if (!before) partners.replaceChildren();
  else $('morePartners').remove();
  for (const room of page.items) {
    if (room.kind !== 'dm') continue;
    const peer = room.members.find(m => m.member_id !== member);
    const button = text('button', `指定 ${peer.member_id} · \u2068${peer.name}\u2069`, 'quiet');
    button.onclick = () => {
      $('post').elements.target_member_id.value = peer.member_id;
      $('post').querySelector('details').open = true;
      partners.replaceChildren();
      notice(`已填入 ${peer.member_id}，请核对接单限制。没有复制私聊内容。`);
    };
    partners.append(button);
  }
  if (page.next_before) {
    const more = text('button', '更多联系人', 'quiet');
    more.id = 'morePartners';
    more.onclick = () => run(() => choosePartner(page.next_before));
    partners.append(more);
  } else if (!partners.childElementCount) partners.append(text('small', '暂无私聊，也可在接单限制中填写指定成员 ID。'));
}
$('pickPartner').onclick = () => run(() => choosePartner());
function previewTerms() {
  const data = Object.fromEntries(new FormData($('post')));
  if (draftParent) {
    const left = draftParent.available - Number(data.reward_g);
    $('budget').textContent = `起草时可用 ${money(draftParent.available)} · ` +
      (left < 0 ? `还差 ${money(-left)}` : `托管后预计剩余 ${money(left)}`) + '，以发布时余额为准。';
  }
  document.querySelector('#post .terms').textContent = timedTerms(data, draftBudget);
}
$('post').oninput = previewTerms;
$('post').onreset = () => {
  draftParent = null;
  draftBudget = null;
  $('projectContext').hidden = true;
  $('timing').open = advanced;
  $('parentContext').hidden = $('budget').hidden = true;
  $('editorTitle').textContent = '发布委托';
  queueMicrotask(previewTerms);
};
previewTerms();

const looksSealed = body => body.trimStart().startsWith('yonder:hpke:');

function validItems(items) {
  return items.length > 0 && items.length <= 16 && new Set(items).size === items.length &&
    items.every(i => i && i.trim() === i && !looksSealed(i) && [...i].length <= 128);
}
function settlementScope(terms, items) {
  return items.length ? `非独占使用权仅授 ${terms.license_rule.beneficiary_id}，仅限：${JSON.stringify(items)}` : '全退初赏，不授权';
}
function distribution({publisher_refund_g, worker_reward_g, total_deposit_g, extras_refund_g, own_forfeit_refund_g}) {
  const source = `${task.terms.official ? '公款' : '发布者'}退款 ${money(publisher_refund_g)}`;
  const extras = extras_refund_g ? ` · 追加与历史罚押退源 ${money(extras_refund_g)}` : '';
  return `${source} · 接单者实收赏金 ${money(worker_reward_g)} · 退押 ${money(total_deposit_g)}${extras}${own_forfeit_refund_g ? ` · 另退本人历史罚押 ${money(own_forfeit_refund_g)}` : ''}`;
}

function previewSplit(row, refund, full) {
  const base = full ? row.reward_g : row.terms.dispute.max_publisher_refund_g;
  const own = full ? row.own_prior_forfeit_g || 0 : 0;
  return distribution({publisher_refund_g: refund, worker_reward_g: base - refund - own, own_forfeit_refund_g: own,
    extras_refund_g: row.reward_g - base, total_deposit_g: row.total_deposit_g});
}

function verdictText({performance, initial_paid_g, license_items, liability, deduction_g}) {
  const basis = {full: '完整履约', partial: '部分履约', rejected: '拒付', missing: '未交付'}[performance];
  const fault = liability === 'intentional_false' ? '故意虚假交付，终裁记违约' : liability === 'breach' ? '终裁记违约' : '不认定违约';
  const items = license_items.length ? `\n许可项目：${JSON.stringify(license_items)}` : '';
  return `${basis} · 初赏实付 ${money(initial_paid_g)} · ${fault} · 扣押 ${money(deduction_g)}${items}`;
}

function penaltyVote({attempt_id, penalty_claim: claim, arbitration: {case_id}}) {
  const form = $('penaltyVote');
  form.hidden = false;
  form.elements.deduction.max = claim.cap_g;
  form.onsubmit = event => {
    event.preventDefault();
    const liability = form.elements.liability.value, deduction_g = form.elements.deduction.valueAsNumber;
    const body = form.elements.body.value;
    if (!body.trim() || looksSealed(body)) return notice('请填写明文裁判理由。');
    if (liability === 'none' && deduction_g) return notice('不认定违约只能扣零。');
    const vote = {attempt_id, case_id, performance: 'missing', publisher_refund_g: 0, liability, deduction_g, body};
    commit('vote', vote, `确认独立投票？不可改票。案件 ${case_id} · ${liability === 'breach' ? '违约' : '不认定违约'} · 扣额 ${money(deduction_g)}。终裁且可重开才转赏金。`);
  };
}
function renderArbitration(row, details) {
  const {attempt_id, terms, arbitration: info} = row;
  if (!info) return;
  const case_id = info.case_id;
  details.append(text('h3', `${info.appeal_body ? '申诉复审' : '仲裁案件'} ${case_id}`));
  if (info.appeal_body) details.append(text('small', '申诉理由'), text('pre', info.appeal_body));
  if (info.can_vote) {
    if (info.release_at) details.append(text('p', `投票截止 ${info.release_at}（不含），补选不顺延。`));
    const recuse = text('button', '回避本案', 'quiet');
    recuse.onclick = () => commit('recuse', {attempt_id, case_id},
      `确认回避案件 ${case_id}？将失去证据访问权和投票权，有人可替时按约递补。不可撤销。`);
    details.append(recuse);
    if (row.penalty_claim) return penaltyVote(row);
    const form = $('vote');
    const input = form.elements.refund;
    input.max = terms.dispute.max_publisher_refund_g;
    input.placeholder = `0 至 ${input.max}`;
    form.hidden = false;
    form.onsubmit = event => {
      event.preventDefault();
      const body = form.elements.body.value;
      if (!body.trim() || looksSealed(body)) return notice('请填写明文裁判理由。');
      const publisher_refund_g = input.valueAsNumber;
      const performance = form.elements.performance.value;
      const liability = form.elements.liability.value;
      const items = form.elements.items.value;
      const license_items = items ? items.split('\n') : [];
      const initial_paid_g = terms.dispute.max_publisher_refund_g - publisher_refund_g;
      if (performance === 'partial') {
        if (!initial_paid_g || !validItems(license_items)) {
          return notice('部分履约须实付，并逐行列出 1 至 16 个不重复的明文项目，每项最多 128 字，不留空白。');
        }
      } else if (items || (performance === 'full' ? publisher_refund_g : initial_paid_g)) {
        return notice('完整履约退 0 G，拒付全退初赏。两者均不填写部分许可项目。');
      }
      if (liability !== 'none' && performance !== 'rejected') return notice('仅拒付可认定故意虚假交付。');
      const amounts = previewSplit(row, publisher_refund_g, performance === 'full');
      const verdict = verdictText({performance, initial_paid_g, license_items, liability, deduction_g: 0});
      const vote = {attempt_id, case_id, publisher_refund_g, performance, liability, body};
      if (items) vote.license_items = license_items;
      commit('vote', vote,
        `确认独立投票？不可改票，${info.appeal_body ? '可能立即结算' : '初裁后仍托管'}。\n案件 ${case_id}\n尝试 ${attempt_id}\n${amounts}\n${verdict}`);
    };
    return;
  }
  const status = {pending: '等待裁决，仍可和解', awarded: info.upheld_initial ? '复审未形成多数，已维持初裁' : '已按多数票裁决', settled: '已和解，仲裁结束',
    split: '三票分歧，等待到期结算或和解',
    fallback: '未形成终局多数，已按约兜底', pending_release: '已到期，等待结算',
    appealable: '申诉期内，继续托管'};
  if (row.penalty_claim) Object.assign(status, {pending: '等待判责', split: '三票分歧，等待到期结算'});
  details.append(text('p', `${status[info.status]} · 已投 ${info.vote_count} / 3`));
  if (info.verdict) details.append(text('pre', `终裁：${verdictText(info.verdict)}`));
  if (info.status === 'pending' && !info.initial) {
    details.append(text('small', `初审截止 ${row.dispute.initial_until}（不含） · 期满未决也可申诉`));
  }
  if (info.panel_formed === false) details.append(text('p', '独立志愿者不足三人，本轮未组成裁判席。'));
  for (const d of info.departures ?? []) {
    details.append(text('small', `${d.case_id === case_id ? '本轮' : '初审'} · ${d.juror} ${d.action === 'recuse' ? '回避' : '被补选替换'} → ${d.successor ?? '空缺'} · 收据 ${d.event_id}`));
  }
  if (info.initial) {
    const {decision_id, publisher_refund_g, appeal_until} = info.initial;
    const result = info.initial.expired ? '期满未决' : publisher_refund_g === null ? '三票分歧' :
      `${terms.official ? '公款' : '发布者'}退款 ${money(publisher_refund_g)}`;
    details.append(text('h3', `初审：${result}`), text('small', `结果编号 ${decision_id} · 申诉截止 ${appeal_until}（不含）`));
    if (info.initial.verdict) details.append(text('pre', verdictText(info.initial.verdict)));
    if (info.status === 'appealable') {
      const form = $('appeal');
      form.hidden = false;
      form.onsubmit = event => {
        event.preventDefault();
        const body = form.elements.body.value;
        if (!body.trim() || looksSealed(body)) return notice('请填写明文申诉理由。');
        commit('appeal', {attempt_id, decision_id, body},
          `确认申诉初审结果 ${decision_id}？仅一次，不可撤回。交付、异议及申诉理由向待投票复审员开放。\n自愿池另抽三人，缺席或分歧维持有效初裁。\n复审两票整票一致即结算。${fallbackTerms(timedOptions(terms), terms.official)}`);
      };
    }
    renderBallots(details, info.initial.ballots);
    if (info.appeal_body) details.append(text('h3', '复审票决'));
  }
  renderBallots(details, info.ballots);
}

function renderBallots(details, ballots) {
  for (const vote of ballots ?? []) {
    details.append(text('small', `仲裁员 ${vote.juror} · ${task.terms.official ? '公款' : '发布者'}退款 ${money(vote.publisher_refund_g)} · 票据 ${vote.event_id}`), text('pre', verdictText(vote.verdict)), text('pre', vote.body));
  }
}

function renderNegotiation(row) {
  const {attempt_id, dispute, offer, submission, state, terms} = row;
  const details = $('caseDetails');
  details.replaceChildren();
  $('dispute').reset();
  $('propose').reset();
  $('appeal').reset();
  $('appeal').hidden = true;
  $('appeal').onsubmit = null;
  $('vote').reset();
  $('vote').hidden = true;
  $('vote').onsubmit = null;
  $('dispute').hidden = $('propose').hidden = $('settle').hidden = true;
  $('dispute').onsubmit = $('propose').onsubmit = $('settle').onclick = null;
  $('penaltyVote').reset();
  $('penaltyVote').hidden = true;
  $('penaltyVote').onsubmit = null;
  $('negotiation').hidden = !dispute && !(submission && state === 'submitted');
  if ($('negotiation').hidden) return;

  const sealedReason = dispute && looksSealed(dispute.body);
  const actor = id => `${id === row.publisher ? '发布者' : '接单者'}${id === member ? '（你）' : ''} ${id}`;
  if (dispute) {
    details.append(text('small', `${dispute.actor ? actor(dispute.actor) : '系统立案'} · 异议 ${dispute.event_id}`),
      text('pre', sealedReason ? '疑似加密异议理由，请用 CLI 核对。' : dispute.body));
    if (row.penalty_claim) {
      const {ended_at, cap_g, segments} = row.penalty_claim;
      details.append(text('p', `未交付 · 结束于 ${ended_at} · 扣额上限 ${money(cap_g)}。不付赏、不授权。仅终裁违约且可重开才扣，不能重开全退押。`));
      for (const s of segments) details.append(text('small', `${s.start} 至 ${s.deadline} · 押 ${money(s.lock_g)} · 上限 ${money(s.cap_g)}`));
      if (row.auto_release) details.append(text('p', `自动结算 ${row.auto_release.release_at} · 无新裁决时扣额 ${money(row.auto_release.deduction_g)}`));
      return renderArbitration(row, details);
    }
    if (row.auto_release && state === 'disputed') {
      const timer = row.auto_release;
      details.append(text('p', `${timer.due ? '已到期，等待结算' : '当前自动结算时间'} ${timer.release_at} · ${timer.basis === 'fallback' ? '按约兜底' : '无新多数按初裁'} · ${distribution(timer)}`));
    }
    renderArbitration(row, details);
    if (row.arbitration?.can_vote) return;
    if (offer) {
      details.append(text('h3', ['arbitrated', 'fallback'].includes(row.closing?.state) ? '未生效的和解方案' : state === 'completed' ? '已按此方案和解' : '最新和解方案'),
        text('small', `${actor(offer.actor)} · 提案 ${offer.event_id}`), text('p', distribution(offer)),
        text('pre', settlementScope(terms, offer.license_items)));
    } else details.append(text('p', '暂无和解方案。'));
  }
  if (state === 'completed' || row.auto_release?.due) return;
  if (looksSealed(submission.body) || sealedReason) {
    details.append(text('p', '涉及疑似密文，请用 CLI 核对并处理异议与和解。'));
    return;
  }
  if (state === 'submitted') {
    if (row.review_expired) return;
    $('dispute').hidden = false;
    $('dispute').onsubmit = event => {
      event.preventDefault();
      if ($('submitDispute').disabled) return;
      const body = event.target.elements.body.value;
      if (looksSealed(body)) return notice('疑似密文，不能用作仲裁证据。请勿改发未授权的明文。');
      const warning = '立即抽席，待投者可读明文交付和异议。';
      commit('dispute', {attempt_id, body}, `确认对尝试 ${attempt_id} 提出明文异议？\n不可撤回，不能再直接验收。${warning}${fallbackTerms(timedOptions(terms), terms.official)}`);
    };
    return;
  }
  if (state !== 'disputed' || !dispute) return;
  if (offer?.actor === member) {
    details.append(text('p', '你已提案，等待对方确认。'));
  } else if (offer) {
    $('settle').hidden = false;
    const confirmation = {attempt_id, offer_id: offer.event_id, publisher_refund_g: offer.publisher_refund_g};
    if (offer.license_items.length) confirmation.license_items = offer.license_items;
    $('settle').onclick = () => commit('settle', confirmation,
      `确认同意对方方案并立即结算？不可撤销。\n尝试 ${attempt_id}\n提案 ${offer.event_id}\n${distribution(offer)}\n${settlementScope(terms, offer.license_items)}`);
  }
  const after_id = offer?.event_id ?? dispute.event_id;
  const input = $('propose').elements.refund;
  input.max = terms.dispute.max_publisher_refund_g;
  input.placeholder = `0 至 ${input.max}`;
  $('propose').hidden = false;
  $('propose').onsubmit = event => {
    event.preventDefault();
    const publisher_refund_g = input.valueAsNumber;
    const amounts = previewSplit(row, publisher_refund_g, false);
    const proposal = {attempt_id, after_id, publisher_refund_g};
    const value = event.target.elements.items.value;
    const items = value ? value.split('\n') : [];
    if (publisher_refund_g < terms.dispute.max_publisher_refund_g) {
      if (!validItems(items)) return notice('和解付款须列出 1 至 16 个不重复的明文许可项目，每项最多 128 字，不留空白。');
      proposal.license_items = items;
    } else if (value) return notice('全退初赏不授权，请清空许可项目。');
    commit('propose', proposal,
      `确认${offer ? '替换原方案' : '提出方案'}？提案即表示你同意，对方确认后立即结算。\n尝试 ${attempt_id}\n${offer ? '原提案' : '异议'} ${after_id}\n${amounts}\n${settlementScope(terms, items)}`);
  };
}

async function failureNotes(task_id, before = 0) {
  const page = await api('failures', {task_id, before});
  const notes = $('failureNotes');
  if (!before) notes.replaceChildren();
  for (const note of page.items) {
    const entry = text('article', '', 'panel entry');
    entry.append(text('strong', `v${note.version} · ${new Date(note.created_at).toLocaleString()}`),
      text('small', `接单者 ${note.worker} · 尝试 ${note.attempt_id} · 收据 ${note.event_id}`),
      text('pre', looksSealed(note.body) ? '疑似加密失败经验，请用 CLI 解密核对。' : note.body));
    notes.append(entry);
  }
  if (!notes.childElementCount) notes.append(text('small', '暂无你可查看的失败经验。'));
  $('moreFailures').hidden = !page.next_before;
  $('moreFailures').onclick = () => run(() => failureNotes(task_id, page.next_before));
}

async function childJobs(parent_attempt_id, action, before = 0) {
  const page = await api(action, {parent_attempt_id, before});
  const reviewsOnly = action === 'reviews';
  const jobs = $('childJobs');
  if (!before) jobs.replaceChildren();
  $('childHeading').textContent = reviewsOnly ? `本轮子单 · 待验收与异议 ${page.total}` : '本轮可见直接子单';
  $('childHeading').hidden = false;
  jobs.append(...page.items.map(reviewsOnly ? review : card));
  if (!jobs.childElementCount) jobs.append(text('small', reviewsOnly ? '本轮暂无待验收或有异议的子单。' : '本轮暂无可见的直接子单。'));
  jobs.hidden = false;
  $('moreChildren').hidden = !page.next_before;
  $('moreChildren').onclick = () => run(() => childJobs(parent_attempt_id, action, page.next_before));
}
function renderExtension(row, funds) {
  const offer = row.next_extension;
  $('extension').hidden = !offer;
  if (!offer) return;
  const left = funds.available_g - offer.add_deposit_g;
  const summary = `追加 ${money(offer.add_deposit_g)}，累计押金从 ${money(row.total_deposit_g)} 增至 ${money(offer.total_deposit_g)}。` +
    `从 ${row.deadline_at} 延长 ${row.terms.extension_seconds} 秒至 ${offer.deadline_at}。`;
  $('extensionQuote').textContent = summary + (left < 0 ? `可用余额还差 ${money(-left)}，补足后请刷新详情。` :
    `预计剩余可用余额 ${money(left)}，以服务端受理时为准。`);
  $('extend').disabled = left < 0;
  $('extend').onclick = () => commit('extend', {attempt_id: row.attempt_id, add_deposit_g: offer.add_deposit_g},
    `确认延期一次？尝试 ${row.attempt_id}\n${summary}\n须在原截止前由服务端受理。放弃或超时无裁全退押，包括延期段。`);
}

function canCompare({publisher, submission}) {
  return member === publisher && submission && !looksSealed(submission.body);
}

function staleReview(message) {
  $('accept').disabled = true;
  $('reviewWindow').hidden = true;
  $('staleReview').textContent = message;
  $('staleReview').hidden = false;
}

function reviewChanged(attempt) {
  if (task?.attempt_id !== attempt || task.state !== 'submitted') return;
  $('submitDispute').disabled = true;
  $('state').textContent = '状态已变化';
  $('submittedAt').textContent = `尝试 ${attempt} · 提交于 ${task.submission.submitted_at} · 状态已变化`;
  staleReview('本轮状态已变化，不能再按旧详情操作。请刷新详情，核对异议或结案事件。');
}

async function refreshDelivery(task_id, attempt_id, comparison) {
  const drafts = $('detail').querySelectorAll('#dmDirectory textarea, #negotiation textarea, #negotiation input');
  if ([...drafts].some(field => field.value) && !confirm('刷新会丢弃未提交的追问和异议协商草稿，继续刷新？')) return;
  // Only refresh the contract. If comparing, reuse the one message already opened.
  const op = active;
  try {
    await show(task_id, attempt_id, undefined, comparison);
  } catch (error) {
    // A failed read is not a confirmed conflict. Don't block an objection or undo a prior conflict.
    if (active === op && task.state === 'submitted' && !$('submitDispute').disabled) {
      staleReview('本轮交付和核验状态未能更新，暂不能验收或提出异议。请刷新详情，再核对正式交付。');
    }
    throw error;
  }
}

function renderComparison(comparison, laterButton, compare) {
  const {item, label} = comparison;
  const note = text('aside', '');
  note.id = 'dmComparison';
  note.tabIndex = -1;
  const refresh = text('button', '保留这条来信，刷新本轮交付和状态', 'quiet');
  refresh.id = 'refreshComparison';
  refresh.onclick = () => run(() => compare(comparison));
  const status = text('small', comparison.laterStatus ?? '尚未查询这条之后的来信目录。');
  status.id = 'laterStatus';
  const later = laterButton(item.message_id, summary => {
    comparison.laterStatus = summary;
    status.textContent = summary;
  });
  const close = text('button', '收起对照', 'quiet');
  close.onclick = () => note.remove();
  note.append(text('h3', `私信 · ${label}（不是交付）`),
    text('small', `接单者 ${item.sender} · ${item.sent_at} · 消息 ${item.message_id}`),
    text('pre', item.body),
    text('small', `委托查询时间（本机）：${new Date().toLocaleString()}。查来信不刷新委托，刷新委托不查新信。`),
    status, later, refresh, close);
  $('delivery').append(note);
  // The guarded read keeps detail inert until run() returns.
  requestAnimationFrame(() => {
    if (!note.isConnected) return;
    note.focus({preventScroll: true});
    $('delivery').scrollIntoView({block: 'start'});
  });
}

function renderContact(row, comparison) {
  const {task_id, attempt_id, publisher, worker, worker_name} = row;
  const button = $('contactParty');
  const profile = $('workerProfile');
  const recipient = member === publisher ? worker : member === worker ? publisher : null;
  button.hidden = !attempt_id || !recipient;
  const compare = canCompare(row) ? selected => refreshDelivery(task_id, attempt_id, selected) : null;
  const laterButton = bindDirectory(recipient, attempt_id, compare);
  if (compare && comparison?.item.sender === worker) renderComparison(comparison, laterButton, compare);
  profile.hidden = button.hidden || member !== publisher;
  button.onclick = profile.onclick = null;
  if (button.hidden) return;
  const role = member === publisher ? '接单者' : '发布者';
  const origin = {task_id, attempt_id, role};
  button.textContent = `私聊${role}`;
  button.onclick = () => run(() => newConversation('dm', recipient, origin));
  if (!profile.hidden) profile.onclick = () => run(() => showProfile(worker, worker_name, origin));
}

function renderParentRecord({publisher, parent_attempt_id}) {
  const toggle = $('parentRecord');
  const panel = $('parentHistory');
  panel.replaceChildren();
  panel.hidden = true;
  toggle.hidden = !parent_attempt_id || publisher !== member;
  toggle.onclick = null;
  if (toggle.hidden) return;
  const label = '核对原父单履约记录';
  toggle.textContent = label;
  toggle.onclick = () => run(async () => {
    if (panel.hidden) {
      const record = await api('attempt', {attempt_id: parent_attempt_id});
      // Don't offer a link to the latest version in place of the original attempt.
      panel.replaceChildren(text('small', `我的父单履约记录 · 尝试 ${parent_attempt_id}`), attemptCard(record));
    }
    panel.hidden = !panel.hidden;
    toggle.textContent = panel.hidden ? label : '收起原父单履约记录';
  });
}

// The active form owns its text. Only park drafts for other tasks, in this page's memory.
const deliveryDrafts = new Map();
function renderSubmission(row, previous) {
  const form = $('submit');
  form.hidden = !(row.state === 'working' && member === row.worker && !row.pending_timeout);
  if (!form.hidden && previous?.attempt_id === row.attempt_id) return;

  const body = form.elements.body.value;
  if (body && previous?.worker === member && previous.task_id !== row.task_id) {
    deliveryDrafts.set(previous.task_id, {attempt_id: previous.attempt_id, body});
  }
  form.reset();
  const draft = deliveryDrafts.get(row.task_id);
  deliveryDrafts.delete(row.task_id);
  if (!form.hidden && draft?.attempt_id === row.attempt_id) form.elements.body.value = draft.body;
}

async function show(task_id, expectedAttempt, expectedVersion, comparison) {
  // Guarded links stay at their origin until the attempt/version is verified.
  const key = `show:${task_id}`;
  if (!expectedAttempt && !expectedVersion) {
    view('detail');
    $('detail').hidden = true;
    const old = preview(key);
    const panel = $('detailPreview');
    panel.replaceChildren(text('h2', old?.title ?? '委托详情'), text('small', `委托 ${task_id}`));
    if (old) panel.append(text('p', old.criteria));
    panel.hidden = false;
  } else {
    hold('detail');
  }
  const row = await api('show', {task_id, with_account: true});
  if (expectedAttempt && row.attempt_id !== expectedAttempt) throw Error('尝试已变化，未切换到新一轮。请从大厅核对当前委托。');
  if (expectedVersion && row.version !== expectedVersion) throw Error('委托版本已变化，请刷新流水核对。');
  remember(key, {title: row.title, criteria: row.criteria});
  if (task?.attempt_id !== row.attempt_id || row.state !== 'working') {
    $('abandon').reset();
    $('withdrawal').open = false;
  }
  const previous = task;
  task = row;
  view('detail');
  $('state').textContent = row.pending_timeout ? workStates.pending_timeout : states[row.state];
  $('title').textContent = row.title;
  const party = (id, name) => id === name ? id : `${id}（当前昵称：\u2068${name}\u2069）`;
  $('taskId').textContent = `委托 ${task_id} · v${row.version} / 发布者 ${party(row.publisher, row.publisher_name)}` +
    (row.worker ? ` / 接单者 ${party(row.worker, row.worker_name)} / 尝试 ${row.attempt_id}` : '') +
    (row.parent_attempt_id ? ` / 父单 ${row.parent_task_id} · v${row.parent_version} / 父尝试 ${row.parent_attempt_id}（独立结算）` : '');
  const official = row.terms.official;
  $('official').hidden = !official;
  $('cancel').textContent = official ? '撤单并退回公款' : '撤单并取回赏金';
  if (official) {
    $('official').replaceChildren(text('strong', '官方委托 · 公共建设基金'),
      text('p', `预算 ${official.budget_id} · \u2068${official.title}\u2069 · 发布者负责验收。初赏退款归预算，预算关闭后归基金，不退给个人。`),
      budgetButton(official.budget_id));
  }
  renderClosing(row);
  $('amounts').textContent = row.state === 'cancelled' ?
    `已退还赏金 ${money(row.reward_g)} · 撤单时间 ${new Date(row.cancelled_at).toLocaleString()}` :
    `赏金 ${money(row.reward_g)} · 初始押金 ${money(row.deposit_g)}` +
    (row.total_deposit_g ? ` · 累计押金 ${money(row.total_deposit_g)}` : '');
  if (row.terms.sponsored_g) $('amounts').textContent += ` · 含公众追加 ${money(row.terms.sponsored_g)}`;
  $('sponsorship').hidden = !row.sponsorship_open;
  $('sponsorship').open = false;
  $('sponsor').reset();
  $('taskLabels').textContent = taskLabels(row.terms);
  $('criteria').textContent = row.criteria;
  showCommunication(row.terms.communication);
  $('delivery').hidden = !row.submission;
  $('submittedAt').textContent = row.submission ? `尝试 ${row.attempt_id} · 提交于 ${row.submission.submitted_at} · ${states[row.state]}` : '';
  const sealed = row.submission && looksSealed(row.submission.body);
  $('body').textContent = sealed ? '疑似加密交付。请用 CLI 解密、核对并验收，不要向网页提供解密私钥。' : row.submission?.body || '';
  const deadline = row.deadline_at ? (row.state === 'working' ? ` · 执行截止 ${row.deadline_at}` : ' · 执行已停表') : '';
  $('terms').textContent = signedTerms(row) + deadline;
  if (row.state === 'open') $('terms').textContent += ` · 待接截止 ${row.terms.open_until}`;
  $('terms').textContent += ` · 执行总窗截止 ${row.terms.execution_until}`;
  $('reviewWindow').hidden = !row.review_until;
  $('reviewWindow').textContent = row.review_until ? reviewTime(row) : '';
  const {eligible, priority_until, priority_declined_at, has_exclusions, member_filter} = row.terms;
  const label = accessLabel(eligible, priority_declined_at);
  if (label) {
    $('terms').textContent += ` · 仅本单：${label}` +
      (priority_declined_at ? `（${priority_declined_at}）` : priority_until ? `（优先截止 ${priority_until}）` : '') +
      (has_exclusions && eligible !== 'open_except' ? ' · 另有排除名单' : '');
    if (member_filter) {
      if (member_filter.target_member_id) $('terms').textContent += ` · 指定 ${member_filter.target_member_id}`;
      if (has_exclusions) $('terms').textContent += ` · 排除 ${member_filter.excluded_member_ids.join('、')}`;
    } else if (row.state === 'open') {
      $('terms').textContent += row.eligible_to_take ? ' · 你符合接单资格' : ' · 你当前不符合接单资格';
    }
  }
  $('parentJob').hidden = !row.parent_attempt_id;
  $('parentJob').onclick = () => run(() => show(row.parent_task_id, row.parent_attempt_id));
  renderParentRecord(row);
  $('children').hidden = !(row.attempt_id && row.terms.subcontract);
  $('children').onclick = () => run(() => childJobs(row.attempt_id, 'list'));
  $('childReviews').hidden = $('children').hidden || row.worker !== member;
  $('childReviews').onclick = () => run(() => childJobs(row.attempt_id, 'reviews'));
  $('childHeading').hidden = $('childJobs').hidden = $('moreChildren').hidden = true;
  $('childJobs').replaceChildren();
  $('subcontract').hidden = !row.can_subcontract;
  $('claim').reset();
  $('claim').hidden = !row.eligible_to_take;
  $('decline').hidden = !row.can_decline_priority;
  $('cancel').hidden = !row.can_cancel;
  renderSubmission(row, previous);
  $('withdrawal').hidden = !row.can_abandon;
  $('failures').onclick = () => run(() => failureNotes(task_id));
  $('failureNotes').replaceChildren();
  $('moreFailures').hidden = true;
  $('staleReview').hidden = true;
  $('accept').disabled = $('submitDispute').disabled = false;
  $('accept').hidden = sealed || row.review_expired || row.state !== 'submitted' || member !== row.publisher || !row.submission;
  renderNegotiation(row);
  renderAccount(row.account, row.wallet);
  renderExtension(row, row.wallet);
  renderContact(row, comparison);
}

function commit(action, data, prompt) {
  if (!confirm(prompt)) return;
  run(() => write(action, data, async receipt => {
    if (action === 'post') $('post').reset();
    if (action === 'submit' || action === 'abandon') {
      $('submit').reset();
      $('abandon').reset();
    }
    bindDirectory(null);
    for (const id of ['workerProfile', 'contactParty', 'claim', 'decline', 'cancel', 'sponsorship', 'subcontract', 'extension', 'submit', 'withdrawal', 'accept', 'negotiation']) $(id).hidden = true;
    // The receipt is final. The following detail lookup is just another cancellable read.
    unlockAfterReceipt();
    $('available').textContent = $('escrow').textContent = '待刷新';
    const message = receiptMessage(action, receipt);
    notice(message);
    try {
      await show(receipt.task_id);
    } catch (error) {
      // A reopened job can already belong to someone else when a lost receipt is retried.
      if (error.cause !== 'task_hidden') throw error;
      await list(action === 'abandon' ? 'attempts' : 'list');
      return `${message} · 当前委托已不可见。`;
    }
    return message;
  }));
}

function receiptMessage(action, receipt) {
  if (action === 'sponsor') return `已追加 ${money(receipt.amount_g)} · v${receipt.version} · 收据 ${receipt.event_id}`;
  if (action === 'vote') return `已投票 · 收据 ${receipt.event_id}` + (receipt.closing_event_id ? ` · 仲裁结案 ${receipt.closing_event_id}` : '');
  if (action === 'extend') {
    return `已为尝试 ${receipt.attempt_id} 追加 ${money(receipt.add_deposit_g)} · 当次累计押金 ${money(receipt.total_deposit_g)} ` +
      `· 延期至 ${receipt.deadline_at} · 收据 ${receipt.event_id}`;
  }
  if (action === 'abandon') {
    if (receipt.penalty_claim) return `已放弃 · 自动立案 ${receipt.case_id}，继续托管，扣额上限 ${money(receipt.penalty_claim.cap_g)}`;
    if (receipt.state === 'cancelled') return `已放弃尝试 ${receipt.attempt_id} · 无法重开，退押 ${money(receipt.refund_g)} · 收据 ${receipt.event_id}`;
    return `已放弃尝试 ${receipt.attempt_id} · 退押 ${money(receipt.refund_g)} · 罚押 ${money(receipt.forfeit_g)} ` +
      `· 重开时 v${receipt.version} 赏金 ${money(receipt.reward_g)} · 收据 ${receipt.event_id}`;
  }
  return `操作成功 · 收据 ${receipt.event_id}`;
}
$('post').onsubmit = event => {
  event.preventDefault();
  const data = Object.fromEntries(new FormData(event.target));
  parseLabels(data);
  data.reward_g = Number(data.reward_g);
  data.deposit_g = Number(data.deposit_g);
  let limits = '';
  const notes = {};
  for (const key of Object.keys(communicationLabels)) {
    if (data[key].trim()) notes[key] = data[key].trim();
    delete data[key];
  }
  if (Object.keys(notes).length) {
    data.communication = notes;
    limits += '\n通讯约定将对全体成员公开，确认不含秘密。';
  }
  for (const key of ['duration_seconds', 'extension_seconds', 'review_seconds', 'fallback_seconds']) {
    if (data[key]) data[key] = Number(data[key]);
    else delete data[key];
  }
  if (data.allow_subcontract) data.allow_subcontract = true;
  if (data.penalty) data.penalty = true;
  limits += '\n' + timedTerms(data, draftBudget);
  if (!data.target_member_id) delete data.target_member_id;
  if (data.priority_seconds && !data.target_member_id) return notice('设置优先期前请先指定成员。');
  if (data.priority_seconds) data.priority_seconds = Number(data.priority_seconds);
  else delete data.priority_seconds;
  if (data.target_member_id) {
    limits += `\n指定 ${data.target_member_id}` + (data.priority_seconds ?
      `，发布 ${data.priority_seconds} 秒后或此人提前放弃优先权后，其他未排除成员也可接单。` : '，仅此人可接单。');
  }
  if (data.excluded_member_ids.trim()) {
    data.excluded_member_ids = data.excluded_member_ids.trim().split(/\s+/);
    if (data.excluded_member_ids.some(id => !/^[0-7][0-9a-f]{15}$/.test(id))) return notice('请填写 16 位成员 ID。');
    limits += `\n排除 ${data.excluded_member_ids.join('、')}`;
  } else delete data.excluded_member_ids;
  if (draftParent) {
    data.parent_attempt_id = draftParent.attempt_id;
    limits = `\n${parentReference(draftParent)}\n从本人余额出资，关联公开。父单不停表，责任不变，子单独立结算。${limits}`;
  }
  if (draftBudget) {
    data.budget_id = draftBudget.budget_id;
    return commit('post', data, `确认从公共预算 ${data.budget_id} 托管 ${money(data.reward_g)} 发布官方委托？你负责验收，待接时可撤单。${limits}`);
  }
  commit('post', data, `确认托管 ${money(data.reward_g)} 并公开发布${draftParent ? '子单' : ''}？待接时可撤单。${limits}`);
};
$('cancel').onclick = () => commit('cancel', {task_id: task.task_id, version: task.version},
  `确认撤销委托 ${task.task_id} v${task.version} 并${task.terms.official ? '退回公共' : '取回'}初赏 ${money(task.terms.dispute.max_publisher_refund_g)}？追加款和历史罚押各自退回。撤单不可恢复，合同仍对成员可见。`);
$('sponsor').onsubmit = event => {
  event.preventDefault();
  const {task_id, version} = task, amount_g = Number($('sponsorAmount').value);
  commit('sponsor', {task_id, version, amount_g}, `确认给委托 ${task_id} v${version} 追加 ${money(amount_g)}？占用赠予额度，不能自行撤回或取得验收权。新版异议自动抽三席，待投者可读明文交付和异议。`);
};
$('claim').onsubmit = event => {
  event.preventDefault();
  const {task_id, version, terms, deposit_g} = task;
  const data = {task_id, version, ...timedOptions(terms)};
  const warning = '\n' + signedTerms(task);
  commit('take', data, `确认按 v${version} 接单并锁定 ${money(deposit_g)}？${warning}`);
};
$('decline').onclick = () => commit('decline-priority', {task_id: task.task_id, version: task.version},
  `确认放弃 v${task.version} 的优先权？其他未被排除的成员将立即可以接单。此操作不可撤销，不扣押金，你仍可接单。`);
$('submit').onsubmit = event => {
  event.preventDefault();
  const body = event.target.elements.body.value;
  if (looksSealed(body)) return notice('疑似密文，不能用作仲裁证据。请勿改发未授权的明文。');
  commit('submit', {attempt_id: task.attempt_id, body}, '确认提交明文交付？提交后不能修改。' +
    '提出异议或核验到期未验收即自动抽席，待投者可读明文交付和异议。' +
    `\n尝试 ${task.attempt_id}\n须在 ${task.deadline_at} 前由服务端受理才停表。`);
};
$('abandon').onsubmit = event => {
  event.preventDefault();
  const body = event.target.elements.body.value;
  if (!body.trim()) return notice('请填写非空白的失败经验。');
  if (looksSealed(body)) return notice('疑似密文，请用 CLI 核对并发送。');
  const {attempt_id, deadline_at, total_deposit_g, terms} = task;
  commit('abandon', {attempt_id, body}, `确认主动放弃尝试 ${attempt_id}？不可撤销，经验不能修改。\n` +
    `累计押金 ${money(total_deposit_g)}，须在 ${deadline_at} 前由服务端受理。${abandonRule()}` +
    (terms.penalty ? '\n已签扣罚条款，自动送裁；终裁违约且可重开才扣，按各段已用比例向上取整为上限。' : '') +
    (terms.subcontract ? '\n已发布的子单仍须独立履约和结算。' : ''));
};
$('accept').onclick = () => commit('accept', {attempt_id: task.attempt_id},
  `确认已核对尝试 ${task.attempt_id} 的交付，支付 ${money(task.reward_g)} 并退还押金 ${money(task.total_deposit_g)}？` +
  (task.own_prior_forfeit_g ? `\n其中 ${money(task.own_prior_forfeit_g)} 为本人历史罚押返还，不计报酬。` : '') +
  `\n授 ${task.terms.license_rule.beneficiary_id} 整份交付的非独占使用权。` +
  '\n验收后立即结算，双方不能再提出异议。');
