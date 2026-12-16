// Space-only journal. Never follow a member-supplied reference or count citations as votes.
import {$, text, fillFilters} from './ui.js';
import {api, member, run, socialButton, write} from './runtime.js';
import {showSpace, spaceView, workItem} from './spaces.js';

const findings = {reproduced: '复现', counterexample: '反例', partial: '部分成立', uncertain: '不确定'};
const fields = {hypothesis: '假设', conditions: '条件', method: '方法', observations: '观察', conclusion: '结论',
  scope: '适用范围', failed_attempts: '失败尝试', unverified: '未验证', sources: '来源'};

function reviewLabel(item) {
  return `${findings[item.finding]} · ${item.basis === 'firsthand' ? '自述亲测' : '转引'}`;
}

function entry(item) {
  const node = document.createElement('article');
  const title = item.review_id ? reviewLabel(item) : item.title;
  node.append(text('strong', title), text('small', `${item.author_id} · ${item.recorded_at}`),
    text('small', item.review_id || item.experiment_id));
  for (const [name, label] of Object.entries(fields)) {
    if (item[name]) node.append(text('p', label), text('blockquote', item[name]));
  }
  return node;
}

function editor(form, action, target, filters) {
  form.hidden = false;
  form.onsubmit = event => {
    event.preventDefault();
    const {share, ...values} = Object.fromEntries(new FormData(form));
    if (!values.failed_attempts?.trim()) delete values.failed_attempts;
    run(() => write(action, {...target, ...values, share_with_future: !!share}, async receipt => {
      spaceView(text('p', `收据 ${receipt.event_id}`));
      await experiment(receipt.space_id, receipt.experiment_id, filters.work_id ? filters : {});
      return `操作成功 · 收据 ${receipt.event_id}`;
    }));
  };
}

export async function experimentList(space_id, filters = {}, before = 0) {
  const page = await api('experiments', {space_id, ...filters, before});
  spaceView(text('h3', '实验记录与反例'), text('small', `空间 ${space_id} · 名单版本 ${page.version}`),
    socialButton('返回空间', () => showSpace(space_id)),
    text('p', '开工前核对适用条件、失败尝试和反例。条件变化或有意复核时再试。跨项目分享须另获授权。'));
  const search = $('experimentSearch');
  search.hidden = false;
  const {work_id, ...criteria} = filters;
  const link = work_id ? {work_id} : {};
  fillFilters(search, criteria);
  search.onsubmit = event => {
    event.preventDefault();
    const query = {}, keyword = search.elements.keyword.value.trim();
    if (keyword) query.keyword = keyword;
    if (search.elements.focus.value) query.focus = search.elements.focus.value;
    if (search.elements.negative.checked) query.negative = true;
    run(() => experimentList(space_id, {...link, ...query}));
  };
  const content = $('spaceContent');
  if (work_id) content.append(text('p', `只查工作项 ${work_id} 的实验，无需认领即可记录。`),
    socialButton('返回工作项', () => workItem(work_id)),
    socialButton('查全空间实验', () => experimentList(space_id, criteria)));
  if (page.focus === 'needs-firsthand') content.append(text('p', '仅有转引或尚未复核。自述亲测不证明独立验证。'));
  else if (page.focus) content.append(text('p', '每份实验只列最近一条对应复核。请按编号核对原文与复核条件。'));
  if (!page.items.length) content.append(text('p', '未找到记录，不代表没人试过。'));
  for (const item of page.items) {
    const row = document.createElement('article');
    row.append(text('strong', item.title), text('small', `${item.author_id} · ${item.recorded_at}`),
      text('p', `范围节选：${item.scope_preview}`));
    if (item.failure_preview) row.append(text('p', `失败节选：${item.failure_preview}`));
    if (item.review_id) row.append(text('p', reviewLabel(item)),
      text('small', `${item.reviewer_id} · ${item.reviewed_at} · ${item.review_id}`));
    row.append(text('p', item.has_counterexample ? '有反例' : item.has_reviews ? '有复核' : '未复核'),
      socialButton('看原文与复核', () => experiment(space_id, item.experiment_id, filters)));
    content.append(row);
  }
  if (page.next_before) content.append(socialButton('下一页实验', () => experimentList(space_id, filters, page.next_before)));
  const form = $('newExperiment');
  form.querySelector('h3').textContent = work_id ? `另写实验记录 · 关联工作项 ${work_id}` : '另写实验记录';
  editor(form, 'record-experiment', {space_id, version: page.version, ...link}, filters);
}

async function experiment(space_id, experiment_id, filters = {}, before = 0) {
  const target = {space_id, experiment_id};
  const [item, reviews] = await Promise.all([api('experiment', target), api('experiment-reviews', {...target, before})]);
  spaceView(text('h3', '实验原文'), text('small', `空间 ${space_id} · 名单版本 ${item.version}`),
    socialButton('返回实验记录', () => experimentList(space_id, filters)), entry(item),
    text('h3', item.has_counterexample ? '署名复核 · 有反例' : '署名复核'),
    text('p', '同源引用不算独立验证。请核对条件和来源，引用不授予原件权限。'));
  const content = $('spaceContent');
  if (item.work_id) content.append(socialButton(`查看关联工作项 ${item.work_id}`, () => workItem(item.work_id)));
  if (!reviews.items.length) content.append(text('p', '暂无复核。'));
  for (const review of reviews.items) content.append(entry(review));
  if (reviews.next_before) content.append(socialButton('更早复核', () => experiment(space_id, experiment_id, filters, reviews.next_before)));
  if (member !== item.author_id) editor($('experimentReview'), 'review-experiment', {...target, version: item.version}, filters);
}
