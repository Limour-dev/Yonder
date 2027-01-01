import {$, text} from './ui.js';
import {active, api, proseInput, run, socialButton, write} from './runtime.js';
import {sheet} from './sheet.js';

function article(id) {
  return text('span', proseInput(`⟬D${id}⟭`));
}

// A paragraph, its full text and the shelf can all be open at once.
function sync(article_id, watched) {
  for (const button of document.querySelectorAll('[data-watch]')) {
    if (button.dataset.watch === article_id) paint(button, watched);
  }
}

function paint(button, watched) {
  button.classList.toggle('watch', !watched);
  button.classList.toggle('unwatch', watched);
  button.textContent = watched ? '取消关注' : '关注修订';
  button.title = watched ? '不再接收这篇文献的直接修订' : '这篇文献有直接修订时，在消息中提醒我';
}

function control(article_id, watched, refresh) {
  const button = socialButton('', () => {
    const remove = button.classList.contains('unwatch');
    return write(remove ? 'unwatch-article' : 'watch-article', {article_id}, async () => {
      sync(article_id, !remove);
      if (refresh) await refresh();
      return remove ? '已取消关注。' : '已关注直接修订。可在「消息 → 修订来信」查看。';
    });
  });
  button.dataset.watch = article_id;
  paint(button, watched);
  return button;
}

// The article itself carries no watch flag. Consult IDs only, never fetch the
// originals on the watch list. A partial list can't prove absence.
async function lookup(article_id, all) {
  let before;
  do {
    const page = await api('article-watches', {before});
    if (page.items.some(item => item.article_id === article_id)) return true;
    before = page.next_before;
  } while (all && before);
  return before ? null : false;
}

export async function watch(article_id) {
  // Reuse the state on the page beneath a new sheet, not a persistent cache.
  const current = [...document.querySelectorAll('[data-watch]')].find(button =>
    button.dataset.watch === article_id && !button.closest('[hidden], dialog:not([open])'));
  if (current) return control(article_id, current.classList.contains('unwatch'));
  const {signal} = active.controller;
  let watched;
  try {
    watched = await lookup(article_id, false);
  } catch {
    signal.throwIfAborted();
    // A failed lookup must not prevent reading the work.
  }
  if (watched != null) {
    sync(article_id, watched);
    return control(article_id, watched);
  }
  const check = socialButton('查看关注状态', async () => {
    const found = await lookup(article_id, true);
    sync(article_id, found);
    check.replaceWith(control(article_id, found));
  });
  return check;
}

export function revisionInbox(count) {
  const unread = count ? `${count} 篇未读` : '';
  $('talk').classList.toggle('hasRevisions', Boolean(count));
  $('talk').title = unread ? `修订来信 · ${unread}` : '修订来信';
  $('revisionCount').textContent = unread;
  $('post').classList.toggle('revision', Boolean(count));
}

$('inboxRevisions').querySelector('button').onclick = () => run(async () => {
  const dialog = sheet('修订来信');
  const tabs = text('div', '', 'trails');
  const list = text('div', '', 'stack');
  const updates = socialButton('未读修订', () => load(false));
  const watches = socialButton('我的关注', () => load(true));
  tabs.append(updates, watches);
  dialog.append(tabs, list);

  async function load(manage, before) {
    const page = await api(manage ? 'article-watches' : 'revision-updates', {before});
    if (!manage && !before) revisionInbox(page.next_before ? `${page.items.length}+` : page.items.length);
    updates.setAttribute('aria-pressed', String(!manage));
    watches.setAttribute('aria-pressed', String(manage));
    list.replaceChildren();
    if (!page.items.length) list.append(text('small', manage ? '还没有关注文献。' : '没有未读修订。'));
    for (const item of page.items) {
      const card = text('div', '', 'entry panel');
      if (manage) {
        sync(item.article_id, true);
        card.classList.add('watchRow');
        card.append(article(item.article_id), control(item.article_id, true, () => load(true)));
      } else {
        const heading = text('strong', '新修订　');
        heading.append(article(item.revision_id));
        card.append(heading, text('small', `${new Date(item.published_at).toLocaleString()} · ${proseInput(`⟬U${item.author}⟭`)}`));
        for (const source of item.relations) {
          const from = text('small', '修订自 ');
          from.append(article(source.source_article_id));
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
    dialog.scrollTop = 0;
  }
  await load(false);
});
