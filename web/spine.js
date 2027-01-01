import {seed} from './miniature.js';

// The catalogue link remains the book, including keyboard and new-tab navigation.
export function bindSpine(card,link,item,label) {
  const n = seed(item.article_id);
  card.classList.add('volume');
  card.style.setProperty('--leather',['#643651','#314574','#894031','#755433','#215558','#4c395d','#304c36'][n%7]);
  card.style.setProperty('--thickness',`${44+(n>>>8)%22}px`);
  card.style.setProperty('--height',`${172+(n>>>16)%55}px`);
  link.dataset.gilt = ['✧','✦','☽','✥'][n>>>24 & 3];
  link.style.setProperty('--binding',['solid','double','dotted'][n>>>26 & 3] ?? 'double');
  const title = link.textContent + (item.author ? `　·　${item.author}` : '');
  link.title = title;
  const reveal = () => { label.textContent = title; };
  link.onfocus = link.onpointerenter = reveal;
  let touch;
  link.onpointerdown = event => { touch = event.pointerType === 'touch'; };
  link.addEventListener('click',event => {
    if (!card.closest('.shelved') || !touch || !event.detail || card.matches('.pulled')) return;
    event.preventDefault();
    event.stopImmediatePropagation();
    card.parentNode.querySelector('.pulled')?.classList.remove('pulled');
    card.classList.add('pulled');
    label.textContent = title + '　·　再触一次展开';
  },true);
}
