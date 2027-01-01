// Deterministic pixel miniatures; names are visual mnemonics, never addresses.
export function seed(id) {
  let n = 2166136261;
  for (const char of String(id)) n = Math.imul(n ^ char.charCodeAt(0), 16777619);
  return (n ^ n >>> 16) >>> 0;
}
const hues = [12,35,58,100,159,182,208,234,269,304,339];
const colors = ['朱砂','琥珀','流金','青苔','翡翠','湖蓝','海蓝','靛青','紫罗兰','丁香','蔷薇'];
const motifs = ['月','星','雪','雨','雾','羽','花','沙'];
const forms = ['琉璃珠','药瓶','宝匣','晶簇','怀表','古书'];
export function epithet(id, type) {
  const n = seed(id);
  const shape = type === 'U' ? '旅人' : type === 'S' ? '之境' : forms[n % forms.length];
  return colors[(n >>> 8) % colors.length] + motifs[n >>> 16 & 7] + shape;
}
export function spaceName({resident, space_id, title}, self = '我自己') {
  if (!resident) return title || epithet(space_id, 'S');
  if (resident.is_self) return self;
  const name = resident.name === resident.member_id ? epithet(space_id, 'U') : resident.name;
  return `${name}的内部`;
}
export function miniature(id, type) {
  const canvas = document.createElement('canvas');
  canvas.className = 'miniature ' + (type === 'U' ? 'portraitIcon' : type === 'D' ? 'volumeIcon' : 'relicIcon');
  canvas.width = canvas.height = 40;
  const ctx = canvas.getContext('2d');
  const n = seed(id), hue = hues[(n >>> 8) % hues.length];
  const shade = (light, h = hue) => `hsl(${h} 65% ${light}%)`;
  const ink = '#171530', gold = '#ffce70', white = '#fffeed';
  const box = (x,y,w,h,c) => {ctx.fillStyle = c; ctx.fillRect(x,y,w,h);};
  function ball(x,y,r,c) {
    for (let j = -r; j <= r; j++) {
      const w = Math.round(Math.sqrt(r*r-j*j));
      box(x-w,y+j,w*2+1,1,c);
    }
  }
  function mark(x,y) {
    for (let j=0; j<5; j++) for (let i=0; i<3; i++) {
      if (n & 1 << (i+j*3+13)) for (const sign of [-1,1]) box(x+i*sign*2,y+j*2-4,2,2,gold);
    }
  }
  if (type === 'U') {
    ball(20,21,18,shade(34)); ball(20,18,14,ink); ball(20,18,13,shade(68));
    ball(20,21,10,['#ffc88c','#cd8757','#9b5341','#ffe0b4'][n >>> 22 & 3]);
    for (let i=0;i<6;i++) ball(10+i*4,11+(n >>> (i*3) & 3),4,shade(68));
    for (const x of [15,24]) box(x,20,2,4,ink);
    box(9,29,23,6,shade(40,hue+108));box(11,29,19,2,shade(66,hue+108));
    ball(29,11,3,gold);ball(29,10,1,white);
  } else switch (type === 'D' ? 5 : n % forms.length) {
    case 1:
      ball(20,24,12,shade(80));ball(20,24,10,shade(44));box(15,7,11,11,shade(78));
      box(13,6,15,4,gold);box(16,3,9,4,'#a95f30');mark(20,25);box(12,20,2,5,white);break;
    case 2:
      box(5,11,31,23,ink);box(6,12,29,21,shade(39));box(6,13,29,6,shade(65));
      for (const x of [8,30]) box(x,12,3,21,gold);
      box(5,21,31,2,gold);ball(20,22,4,gold);box(19,21,3,4,ink);break;
    case 3:
      for (const x of [10,30,20]) {
        const h=x===20?31:16+(n>>>23 & 7);
        for(let j=0;j<h;j++) {
          const w=Math.min(j,6,h-j);box(x-w,35-j,w,1,shade(43+j));box(x,35-j,w,1,shade(26+j));
        }
      }
      mark(20,21);break;
    case 4:
      ball(20,6,5,gold);ball(20,6,3,ink);ball(20,22,15,gold);ball(20,22,13,shade(29));
      for(let j=0;j<12;j++) box(19+Math.round(11*Math.sin(j*Math.PI/6)),21+Math.round(11*Math.cos(j*Math.PI/6)),2,2,white);
      box(20,14,1,9,gold);box(20,22,7,1,gold);ball(20,22,2,white);break;
    case 5:
      box(7,4,26,33,ink);box(8,5,24,31,shade(29));box(11,31,21,4,'#fce2a7');box(8,5,24,25,shade(42));
      box(9,5,3,25,shade(30));box(13,6,1,24,gold);box(24,30,4,8,'#cf4334');mark(22,18);break;
    default:
      ball(20,20,16,shade(83));ball(20,20,15,shade(31));ball(19,18,13,shade(54));
      for (let j=0;j<12;j++) box(12+(n >>> j & 15),12+(n >>> (j+9) & 15),1,1,white);
      mark(20,20);ball(13,11,3,white);box(9,15,2,3,white);box(24,30,4,1,shade(90));
  }
  return canvas;
}
