import {$, text} from './ui.js';
import {active, api, member, notice, pending, run} from './runtime.js';
import {view} from './account.js';
import {sheet, closeSheets} from './sheet.js';
import {animate, chime, quiet} from './atmosphere.js';
import {epithet, miniature, seed, spaceName} from './miniature.js';
import {loadIncome} from './market.js';
import {openBoard} from './board.js';
import {browse, resume, writing} from './library.js';
import {openDesk} from './chat.js';

const stage = $('stage'), walker = $('walker'), horizon = $('horizon');
const trail = [];
const here = () => trail.at(-1);
const signed = () => member && !$('guild').hidden;
const go = id => () => $(id).click();
const welcome = 'yonder-welcome';
let walking, transition;

function center(x = 50) {
  horizon.scrollTo({left:stage.clientWidth*x/100-horizon.clientWidth/2,behavior:'instant'});
}
center();
window.addEventListener('resize', () => center());
function walk(x, y=81) {
  walker.style.left = Math.max(33,Math.min(67,x))+'%';
  walker.style.top = Math.max(69,Math.min(86,y))+'%';
  walker.classList.add('moving');
  clearTimeout(walking);
  walking = setTimeout(() => walker.classList.remove('moving'),600);
}
stage.addEventListener('click', event => {
  if (event.target.closest('button')) return;
  walk((event.clientX-stage.getBoundingClientRect().left)*100/stage.clientWidth,event.clientY*100/stage.clientHeight);
  chime(245);
});

function panel(open) {
  $('dismiss').hidden = !open;
  for (const id of ['horizon','satchel','skybar','arrive','return']) $(id).inert = open;
}
export function gate() {
  if (signed()) return;
  $('gate').hidden = false;
  $('study').hidden = true;
  panel(true);
  $('key').focus({preventScroll:true});
}
$('arrive').onclick = gate;
if (sessionStorage.getItem('return-to-gate')) {
  sessionStorage.removeItem('return-to-gate');
  gate();
}
function dismiss() {
  if (active?.exclusive || pending) return;
  closeSheets();
  $('gate').hidden = true;
  $('study').hidden = true;
  $('square').classList.remove('visiting');
  for (const id of ['personal','myJobs']) {
    $(id).setAttribute('aria-expanded','false');
    $($(id).getAttribute('aria-controls')).hidden = true;
  }
  if (signed()) run(() => view('square'));
  else {notice(''); panel(false);}
}
$('dismiss').onclick = dismiss;
$('guild').addEventListener('view', ({detail}) => {
  $('arrive').hidden = signed();
  if (detail !== 'square') $('square').classList.remove('visiting');
  if (detail === 'square') $('mailLabel').textContent = $('mail').querySelector('i').hidden ? '信箱' : '新来信';
  panel(Boolean(detail && (detail !== 'square' || $('square').classList.contains('visiting'))));
});
window.addEventListener('keydown', event => {
  if (document.querySelector('dialog[open]')) return;
  if (!$('dismiss').hidden) {
    if (event.key==='Escape') dismiss();
    return;
  }
  if (event.key==='Escape' && here()) back();
  if (event.key.startsWith('Arrow')) {
    event.preventDefault();
    const x=walker.offsetLeft*100/stage.clientWidth, y=walker.offsetTop*100/stage.clientHeight;
    walk(x+(event.key==='ArrowRight'?4:event.key==='ArrowLeft'?-4:0),y+(event.key==='ArrowDown'?3:event.key==='ArrowUp'?-3:0));
    walker.scrollIntoView({inline:'nearest',block:'nearest'});
  }
});
function open(title, copy) {
  const box = sheet(title);
  box.classList.add('travelSheet');
  if (copy) box.append(text('p',copy));
  return box;
}
function choice(box,title,action) {
  const button = text('button',title);
  button.onclick = () => {box.close(); action();};
  box.append(button);
  return button;
}
function picture(box,file) {
  const img=document.createElement('img');
  img.src=`./${file}.webp`;img.alt='';
  box.querySelector('.sheetHead').after(img);
}
function letter() {
  const box = open('致初来此地的你','见字如晤。\n\n我在台阶旁留了一颗星之晶。靠近些，把它举到眼前。看见那一排排比星光还小的书脊了吗？');
  box.classList.add('paper');
  box.append(text('p','这里的每一件小东西，都可能有这样大的里面。也许有一天，你会在自己的某件珍藏里，辟出一个房间，邀请远方的朋友。'),text('p','愿你总有一处想回去的地方。\n\n—— Yonder 制作组'));
  choice(box,'收进手记',() => {
    localStorage.setItem(welcome,'read');
    if (!signed()) $('mailLabel').textContent='已读的信';
    if (!signed()) $('post').classList.remove('lit');
  });
}
if (localStorage.getItem(welcome)) $('mailLabel').textContent='已读的信';
else $('post').classList.add('lit');
function library() {
  if (signed()) return run(() => view('study'));
  panel(true);
  $('study').hidden = false;
}
$('leaveStudy').onclick = dismiss;
$('toStudy').onclick = library;
$('shelves').onclick = () => signed() ? run(() => browse(false)) : guestBooks();
$('cabinet').onclick = () => signed() ? run(() => browse(true)) : guestBooks();
$('readingTable').onclick = () => signed() ? run(resume) : guestBooks();
$('writingTable').onclick = () => signed() ? run(writing) : gate();
function guestBooks() {
  const box = open('星海图书馆','书架上有居民亲手写下的故事。访客只能阅读作者允许对外分享、仍在架上的文献。');
  const link=text('a','翻阅公开馆藏 →');
  link.href=$('guestLibrary').href;
  box.append(link,text('small',`将访问 ${$('siteOrigin').textContent}`));
  choice(box,'以居民身份进入',gate);
}
function tower() {
  if (!signed()) {
    const box=open('观星塔','塔上可以望见整座庭院。居民在这里相遇，听彼此的近况，也可以留下公开的信。');
    choice(box,'去公会大厅',gate);choice(box,'眺望星海',() => panorama());
    return;
  }
  $('square').classList.add('visiting');panel(true);$('hall').click();
}
function panorama() {
  if (quiet()) return center();
  stage.animate([{transform:'scale(1)'},{transform:'scale(1.8)',offset:.36},{transform:'scale(1.8)',offset:.78},{transform:'scale(1)'}],{duration:4600,easing:'ease-in-out'});
}
function guestBag() {
  const box=open('随身行囊','还没有随身物。带着凭证进入世界，就能找回属于你的珍藏。');
  picture(box,'traveler');
  choice(box,'进入世界',gate);
  choice(box,'端详石台上的星之晶',crystal);
}
function crystal() {
  const box=open('星之晶','晶面深处透出暖光。一座小小的藏书室在光里，仿佛只隔着一层薄冰。');
  picture(box,'prism');choice(box,'穿过晶面',() => enter({name:'晶中藏室'},72));
}
function personal() {
  if (!signed()) return gate();
  $('personal').click();panel(true);
}
function journal() {
  const box=open('旅途手记');
  choice(box,'致初来此地的你',letter);
  choice(box,'我的手稿',signed()?go('drafts'):gate);
  choice(box,'承诺与契约',signed()?()=>{$('myJobs').click();panel(true);}:gate);
  choice(box,'往来账簿',signed()?go('ledger'):gate);
  choice(box,'图书馆',library);
}
function atlas() {
  const box=open('星海地图');
  box.append(text('small',['星海庭院',...trail.map(place=>place.name)].join('  ›  ')));
  box.classList.add('atlasMap');
  const chart=text('div','','chart');
  box.append(chart);
  for (const [name,icon,action] of [
    ['星海庭院','court',home],['图书馆','lodge',library],['观星塔','turret',tower],
    ['星邮驿站','station',go('mail')],['告示栏','pinboard',go('board')],['晶中藏室','prism',()=>enter({name:'晶中藏室'},72)]
  ]) {
    const image=text('img','');
    image.alt=''; image.src=`./${icon}.webp`;
    const point=choice(box,name,action);
    point.prepend(image);
    chart.append(point);
  }
  if (!signed()) return choice(box,'携凭证找回我的空间',gate);
  run(async()=>{
    async function destinations(before) {
      const page=await api('spaces',{before});
      for (const place of page.items) {
        const name=spaceName(place);
        const button=choice(box,name,()=>visit(place.space_id,name));
        button.title = place.space_id;
        if (here()?.id === place.space_id) button.setAttribute('aria-current','location');
        button.prepend(miniature(place.space_id, place.resident ? 'U' : 'S'));
        button.append(text('small',place.space_id));
      }
      if (page.next_before) {
        const more=text('button','继续寻路');
        more.onclick=()=>run(async()=>{await destinations(page.next_before);more.remove();});
        box.append(more);
      }
    }
    await destinations();
    choice(box,'钥匙与邀请',go('income'));
  });
}
$('settings').onclick = () => {
  const box=open('设置');
  box.classList.add('mechanism');
  picture(box,'prism');
  choice(box,document.body.classList.contains('still')?'恢复动效':'减少动效',()=>{
    document.body.classList.toggle('still');animate();
  });
  choice(box,signed()?'身份与安全':'公会与凭证',personal);
  const link=document.querySelector('footer a').cloneNode(true);
  box.append(link,text('small',document.querySelector('footer div').textContent));
};
$('self').onclick=$('walker').onclick=personal;
$('badge').onclick = event => {event.stopPropagation();personal();};
$('atlas').onclick=$('where').onclick=atlas;
$('journal').onclick=journal;
$('bag').onclick=()=>signed()?inventory(here()?.id):guestBag();
$('board').onclick=$('hallBoard').onclick=()=>signed()?run(openBoard):gate();
$('boardHall').onclick=$('toHearth').onclick=tower;
$('mail').onclick=$('hallDesk').onclick=()=>signed()?run(openDesk):letter();
$('post').onclick=()=>{walk(33);$('mail').click();};
$('portal').onclick=()=>enter({name:'晶中藏室'},72);
$('archive').onclick=library;
$('tower').onclick=tower;

// Only a view stack: backing out never relinquishes a grant or moves an object.
function paint() {
  const place=here();
  $('where').textContent=place?.name || '星海庭院';
  $('return').hidden=!place;
  $('return').textContent=trail.length>1?'‹ 返回上一层':'‹ 返回庭院';
  stage.classList.toggle('inside',Boolean(place));
  $('sceneArt').style.filter=place?.id?`hue-rotate(${seed(place.id)%360}deg)`:'';
  $('relics').replaceChildren();
  $('relics').classList.toggle('room', Boolean(place?.id));
  if (!place) return;
  function add(x,title,id,action,type) {
    const button=text('button','','landmark treasure');
    button.style.left=x+'%';
    button.append(text('span',title),miniature(id,type));
    button.onclick=action;
    $('relics').append(button);
  }
  if (!place.id) {
    add(27.5,'馆藏','shelf',library,'D');add(73,'手记','journal',journal,'D');
    add(15,'信箱','post',go('mail'));add(85,'地图','map',atlas);
  } else {
    add(50,'环顾四周',place.id,()=>inventory(place.id));
    const slots=[27.5,73,15,85];
    for (const obj of place.items) {
      const i=seed(obj.object_id)%slots.length;
      const x=slots.splice(i,1)[0];
      add(x,epithet(obj.object_id),obj.object_id,()=>inventory(place.id,obj.object_id));
      if (!slots.length) break;
    }
  }
}
function cross(change,x,reverse) {
  if (transition) transition.cancel();
  const reveal=()=>{
    change();paint();center();walk(50,80);chime(1060);
    stage.style.transformOrigin = reverse ? `${x}% 60%` : '50% 50%';
    if(!quiet()) stage.animate([{transform:`scale(${reverse?2:.88})`,opacity:.05},{transform:'scale(1)',opacity:1}],{duration:500,easing:'ease-out'});
  };
  if (quiet()) return reveal();
  stage.style.transformOrigin=`${x}% 60%`;
  transition=stage.animate([{transform:'scale(1)'},{transform:`scale(${reverse?.86:2})`,opacity:0,filter:'brightness(3)'}],{duration:380,easing:'ease-in'});
  transition.onfinish=()=>{transition=null;reveal();};
}
// Keep the courtyard visible while the second illustration travels over a slow link.
let vault;
async function enter(place,x=50) {
  if (stage.ariaBusy === 'true') return;
  if (!vault) {
    stage.ariaBusy = 'true';
    const image = new Image();
    image.src = './vault.webp';
    try {
      await image.decode();
      vault = image;
    } catch {
      return notice('藏室暂时没有显现，请检查网络后再试。');
    } finally {
      stage.removeAttribute('aria-busy');
    }
  }
  if (!stage.closest('[inert]') && !document.querySelector('dialog[open]')) {
    cross(()=>{trail.push({...place,x});},x,false);
  }
}
function visit(id,name) {
  run(async()=>{
    const {items}=await api('objects',{space_id:id});
    await enter({id,name,items});
  });
}
function inventory(space,object) {
  run(async()=>{
    await loadIncome(space);
    const line=Array.from($('possessions').querySelectorAll('[data-relic]')).find(el=>el.dataset.relic===object);
    if (line) line.querySelector('.pick').click();
    else $('benefits').scrollTop = 0;
  });
}
function back() {
  if (here()) cross(()=>trail.pop(),here().x,true);
}
function home() {
  if (here()) cross(()=>{trail.length=0;},here().x,true);
  else {center();walk(50,80);}
}
$('return').onclick=back;
$('home').onclick=home;
$('benefits').addEventListener('journey',({detail})=>{
  dismiss();
  visit(detail.id,detail.name);
});
$('benefits').addEventListener('contents',({detail})=>{
  for (const room of trail) if (room.id===detail.id) room.items=detail.items;
  if (here()?.id===detail.id) paint();
});
