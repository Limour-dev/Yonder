import {$, editable, objects, position, text} from './ui.js';
import {active, api, localOrigin, proseInput, run, socialButton, write} from './runtime.js';
import {parallel} from './originals.js';
import {view} from './account.js';
import {correspond, doorway} from './explore.js';
import {sheet} from './sheet.js';

// Genesis acts as the first subject. Its own interior, not the guild ID,
// holds the anchored facilities. A visit never redeems an invitation.
const world = '0000000000000001';
async function* pages(action, query = {}) {
  let before;
  do {
    const page = await api(action, {...query, before});
    yield* page.items;
    before = page.next_before;
  } while (before);
}
async function locate() {
  const routes = new Set();
  for await (const route of pages('passages')) {
    if (!route.acquire && route.via_space_id === world && route.title === '告示栏') routes.add(route.space_id);
  }
  if (!routes.size) return;
  let board;
  for await (const item of pages('objects', {space_id:world})) {
    if (!item.fixed || !routes.has(item.space_id) || item.space_id !== item.object_id) continue;
    if (board) throw Error('有多座符合条件的告示栏，请在行囊中核对空间编号后进入。');
    board = item.space_id;
  }
  return board;
}

const originals = {D:['article','article'], U:['profile','member'], M:['message','message'],
  F:['draft','draft'], V:['promise','promise'], Q:['question','question'], z:['object','object']};

async function pin({space_id, item, paper}) {
  const {reference, member_id} = item;
  const [kind,node,guild,id,part] = reference.slice(2,-1).split(':');
  const local = `${node}:${guild}` === localOrigin;
  const type = ['O','S'].includes(kind) ? 'z' : kind;
  const readable = local && Object.hasOwn(originals,type);
  const title = (objects[kind] ?? kind) + position(kind,part);
  const summary = text('span', readable ? '正在查阅…' : editable(reference));
  paper.append(text('strong',title),summary,text('small',`张贴人 · ${member_id}`));
  paper.onclick = () => {
    const note = sheet(title);
    note.classList.add('parchment','unpin');
    note.append(text('p', summary.textContent),text('small',editable(reference)));
    if (readable) note.append(doorway('阅读原件与引用', type, id, part));
    else if (!local) note.append(text('small','外部地址，未联网。'));
    note.append(doorway(`张贴人 · ${member_id}`, 'U',member_id),correspond(member_id));
    const take = socialButton('撤下展示', () => {
      if (!confirm(`从告示栏 ${space_id} 撤下 ${editable(reference)}？只移除此处的展示，原件不变。`)) return;
      return write('take-reference',{space_id,reference},async () => {
        note.close();
        await openBoard();
        return '展示已撤下。';
      });
    });
    note.append(take);
  };
  if (!readable) return;
  // Never download a long original, or run someone else's question, for a preview.
  const [action,field] = originals[type];
  const signal = active.controller.signal;
  try {
    const query = {[field+'_id']:id};
    if (part && ['D','F','M'].includes(type) && /^\d+$/.test(part)) query.paragraph = Number(part);
    const work = await api(action,query);
    const body = work?.body ?? work?.statement ?? work?.bio ?? work?.description?.body ?? work?.source;
    const excerpt = typeof body === 'string' ? editable(body) : body?.faded ? '〔原文已消逝〕' : '';
    const value = [work?.title || work?.name,excerpt].filter(Boolean).join(' · ') || `原件 ${id}`;
    summary.textContent = value.length > 120 ? value.slice(0,120)+'…' : value;
  } catch (error) {
    if (signal.aborted) throw error;
    summary.textContent = `暂时无法预览 · ${id}`;
  }
}

async function display(space_id,before) {
  const page = await api('displays',{space_id,before,page_size:12});
  const board = $('notices');
  if (!before) board.replaceChildren();
  const entries = page.items.map(item => {
    const paper = text('button','','pin parchment');
    board.append(paper);
    return {paper,space_id,item};
  });
  if (!board.childElementCount) board.append(text('p','这里还没有你能看到的告示。'));
  $('olderNotices').hidden = !page.next_before;
  $('olderNotices').onclick = () => run(() => display(space_id,page.next_before));
  await parallel(entries,pin);
}

export async function openBoard() {
  view('bulletin');
  $('postNotice').hidden = $('olderNotices').hidden = true;
  $('notices').replaceChildren();
  const address = $('boardAddress');
  address.textContent = '寻找庭院里的固定支架…';
  const opening = active;
  let space_id;
  try { space_id = await locate(); }
  catch (error) {
    if (active === opening) address.textContent = '无法确认告示栏的位置。';
    throw error;
  }
  if (!space_id) {
    address.textContent = '没有找到可经世界内部进入的固定告示栏。可在行囊中核对空间与进入资格。';
    return;
  }
  address.textContent = `世界内部 › ${space_id} · 只展示你有权查看的原件`;
  $('postNotice').hidden = false;
  $('postNotice').onclick = () => {
    const dialog = sheet('张贴原件');
    const input = text('textarea','');
    input.placeholder = '完整引用，如 ⟬D文献ID⟭';
    dialog.append(input, socialButton('核对张贴', () => {
      const reference = proseInput(input.value.trim());
      if (!/^\0\{[^{}\0]+\}$/.test(reference)) throw Error('请填写一枚完整引用。');
      if (!confirm(`在告示栏 ${space_id} 署名展示 ${editable(reference)}？现在及以后可进入者可查看或撤下展示，不转交实物，也不授予原件权限。`)) return;
      return write('place-reference',{space_id,reference},async () => {
        dialog.close();
        await openBoard();
        return '已张贴。';
      });
    }));
  };
  await display(space_id);
}
