import {$, text} from './ui.js';
import {api, proseInput, socialButton, write} from './runtime.js';
import {sheet} from './sheet.js';

function article(id) {
  return text('span', proseInput(`⟬D${id}⟭`));
}

export function watch(article_id) {
  const button = socialButton('关注修订', () => write('watch-article', {article_id}, () => {
    button.replaceWith(unwatch(article_id));
    return '已关注直接修订。可在「消息 → 修订来信」查看。';
  }));
  button.classList.add('watch');
  return button;
}

function unwatch(article_id, refresh) {
  const button = socialButton('取消关注', () => write('unwatch-article', {article_id}, async () => {
    if (refresh) await refresh();
    else button.replaceWith(watch(article_id));
    return '已取消关注。';
  }));
  button.classList.add('unwatch');
  return button;
}

export function revisionInbox(count) {
  const unread = count ? ` · ${count} 篇未读` : '';
  $('talk').classList.toggle('hasRevisions', Boolean(count));
  $('talk').title = `修订来信${unread}`;
  const open = socialButton(`修订来信${unread}`, () => {
    const dialog = sheet('修订来信');
    const tabs = text('div', '', 'trails');
    const list = text('div', '', 'stack');
    dialog.append(tabs, list);
    const updates = socialButton('未读修订', () => load(false));
    const watches = socialButton('我的关注', () => load(true));
    tabs.append(updates, watches);
    async function load(manage, before) {
      const page = await api(manage ? 'article-watches' : 'revision-updates', {before});
      if (!manage && !before) revisionInbox(page.next_before ? `${page.items.length}+` : page.items.length);
      updates.disabled = !manage;
      watches.disabled = manage;
      list.replaceChildren();
      if (!page.items.length) list.append(text('small', manage ? '还没有关注文献。' : '没有未读修订。'));
      for (const item of page.items) {
        const card = text('div', '', 'entry panel');
        const link = article(manage ? item.article_id : item.revision_id);
        if (manage) card.append(link, unwatch(item.article_id, () => load(true)));
        else {
          card.append(text('strong', '新修订'), link, text('small', `${new Date(item.published_at).toLocaleString()} · ${item.author}`));
          for (const source of item.relations) {
            const from = text('small', '修订自 ');
            from.append(source.source_status === 'withdrawn' ? '已撤下的文献' : article(source.source_article_id));
            card.append(from);
          }
          const mark = socialButton('仅标此篇已读', () => write('mark-revision', {revision_id: item.revision_id}, async () => {
            card.remove();
            await load(false);
            return '已确认这篇修订。';
          }));
          mark.classList.add('markRevision');
          card.append(mark);
        }
        list.append(card);
      }
      if (page.next_before) list.append(socialButton('下一页', () => load(manage, page.next_before)));
      if (before) list.append(socialButton('回到第一页', () => load(manage)));
    }
    return load(false);
  });
  $('inboxRevisions').replaceChildren(open);
}
