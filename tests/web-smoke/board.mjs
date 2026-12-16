import {test} from 'node:test';
import {trial} from './trial.mjs';

test('Board: search live contracts, page through ties and clear filters', async t => {
  const {login, click, check, evaluate, guild, root, cli} = await trial(t);
  cli(['join', '', `${guild}/root.invite`]);
  cli(['invite', `${root}/C.invite`]);
  cli(['join', '', `${root}/C.invite`], '', 'C');
  for (let i = 0; i < 22; i++) {
    cli(['post', `稿件 ${i}`, '--criteria', i === 21 ? '其他' : '校对地名 <b>港口</b>', '--reward', i ? '5' : '9',
      ...(i ? [] : ['--tag', '绘图', '--tag', 'GIS', '--language', 'zh-Hans']),
      '--deposit', '3', '--key', String(i)], '', 'C');
  }
  await login('B');
  const first = `q('items').querySelector('strong').textContent`;
  await check(`${first} === '稿件 21'`);
  await click('#boardOptions summary');
  await evaluate(`const f = q('findTasks').elements;
    f.keyword.value = '地名'; f.sort.value = 'reward'; f.min_reward_g.value = 5; f.max_deposit_g.value = 3;
    f.min_duration_seconds.value = 86400; f.max_duration_seconds.value = 86400`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 20 && !q('more').hidden`);
  await click('#more');
  await check(`q('items').childElementCount === 21 && q('more').hidden && !q('items').textContent.includes('稿件 21')`);
  await click('#refresh');
  await check(`${first} === '稿件 0' && q('findTasks').elements.keyword.value === '地名' && !q('more').hidden`);
  await evaluate(`f.sample.value = 3`);
  await click('#findTasks button');
  await check(`q('items').childElementCount === 3 && q('more').hidden &&
    q('heading').textContent.includes('符合条件 21 份，随机抽取 3 份')`);
  await click('#refresh');
  await check(`q('items').childElementCount === 3 && f.sample.value === '3' && q('more').hidden`);
  await evaluate(`f.tags.value = '绘图 gis'; f.all_tags.checked = true; f.language.value = 'zh-hans'`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 1 && q('items').textContent.includes('GIS')`);
  await evaluate(`q('findTasks').elements.max_deposit_g.value = 2`);
  await click('#findTasks button');
  await check(`q('items').textContent.includes('清空筛选') && q('more').hidden`);
  await click('#clearBoard');
  await check(`${first} === '稿件 21' && !q('findTasks').elements.keyword.value && !f.sort.value && !f.sample.value`);
  await click('#boardOptions summary');
  await evaluate(`f.outside_tags.checked = true`);
  await click('#findTasks button');
  await check(`q('items').textContent.includes('尚未设置偏好标签') && q('more').hidden`);
  cli(['set-preferences', '--tag', '音频', '--ack-storage', '--key', 'audio']);
  await click('#refresh');
  await check(`${first} === '稿件 0' && q('items').childElementCount === 1 && q('heading').textContent.includes('偏好标签之外')`);
  await click('#clearBoard');
  await check(`${first} === '稿件 21' && !f.outside_tags.checked`);
  await click('#boardOptions summary');
  await evaluate(`q('findTasks').elements.sort.value = 'waiting'`);
  await click('#findTasks button');
  await check(`${first} === '稿件 0' && q('items').textContent.includes('从未被接过 · 首次发布')`);
  await click('#more');
  await check(`q('items').childElementCount === 22 && q('more').hidden && q('items').lastChild.textContent.includes('稿件 21')`);
  await evaluate(`f.sort.value = 'reopened'`);
  await click('#findTasks button');
  await check(`q('items').textContent.includes('清空筛选') && q('more').hidden`);
  const task = cli(['list']).items[0];
  const take = cli(['take', task.task_id, '--version', '1', '--key', 'take']);
  cli(['abandon', take.attempt_id, '--key', 'stop'], 'private');
  await click('#refresh');
  await check(`${first} === '稿件 21' && q('items').childElementCount === 1 &&
    q('items').textContent.includes('失败后重开 · 首次发布') && q('items').textContent.includes('v2')`);
  await click('#clearBoard');
  await check(`${first} === '稿件 21' && !q('items').textContent.includes('首次发布')`);
  await click('#extras');
  await click('#opportunities');
  await click('#preferenceOptions summary');
  await evaluate(`const prefs = q('preferences').elements;
    prefs.tags.value = 'GIS 绘图'; prefs.all_tags.checked = true; prefs.language.value = 'zh-Hans'; prefs.excluded_tags.value = '草稿'`);
  await click('#preferences button');
  await check(`q('alertFilters').textContent.includes('偏好匹配（1）') && q('preferences').elements.all_tags.checked`);
  await click('#alertFilters button[value="preference"]');
  await check(`${first} === '稿件 0' && q('preferences').elements.tags.value === 'GIS 绘图'`);
  await click('#clearPreferences');
  await check(`!q('preferences').elements.tags.value && q('alertFilters').textContent.includes('偏好匹配（0）')`);
  await evaluate(`q('watchWord').value = '地名'`);
  await click('#subscribe button');
  await check(`q('items').textContent.includes('「地名」匹配验收条件节选：校对地名 <b>港口</b>') && !q('items').querySelector('b')`);
  await click('#myJobs');
  await click('#postings');
  await check(`!visible('boardOptions')`);
});
