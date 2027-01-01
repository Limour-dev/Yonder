import {$} from './ui.js';

const canvas = $('motes'), ctx = canvas.getContext('2d');
const reduce = matchMedia('(prefers-reduced-motion:reduce)');
export const quiet = () => reduce.matches || document.body.classList.contains('still');
const sparks = Array.from({length:130}, () => [Math.random()*640,Math.random()*360,Math.random()*7]);
let last = 0, frame;
function draw(t) {
  if (quiet()) return ctx.clearRect(0,0,640,360);
  frame = requestAnimationFrame(draw);
  if (t-last < 42) return;
  last=t;
  ctx.clearRect(0,0,640,360);
  for (const [x,y,v] of sparks) {
    const a = Math.sin(t*.001*(.65+v*.17)+x);
    if (a <= 0) continue;
    const i = Math.round(x + (y>165?Math.sin(t*.00065+v)*10:0));
    const j = Math.round(y + (y>165?Math.sin(t*.00046+x)*17:0));
    ctx.fillStyle = y>165?'#ffd56e':'#e7f7ff';
    ctx.globalAlpha = a*.2;
    ctx.fillRect(i-1,j-1,4,4);
    ctx.globalAlpha = a;
    ctx.fillRect(i,j,2,2);
  }
  if (!$('stage').classList.contains('inside')) {
    for (const [x,y] of [[74,116],[566,91],[247,201],[393,201],[461,102],[146,150],[174,226],[463,226]]) {
      const g = ctx.createRadialGradient(x,y,1,x,y,32);
      g.addColorStop(0,x===463?'#58fffd':'#ffac35');g.addColorStop(1,'transparent');
      ctx.fillStyle=g;ctx.globalAlpha=.18+.15*Math.sin(t*.003+x);ctx.fillRect(x-32,y-32,64,64);
    }
    const u = t%14000 / 1000;
    if(u<1) {
      ctx.globalAlpha=Math.sin(Math.PI*u);ctx.strokeStyle='#fffbcf';
      ctx.beginPath();ctx.moveTo(394-u*133,20+u*77);ctx.lineTo(380-u*133,28+u*77);ctx.stroke();
    }
  }
}
export function animate() {
  cancelAnimationFrame(frame);
  draw(performance.now());
}
reduce.onchange = animate;
animate();

let audio;
export function chime(frequency=780) {
  if (!audio || $('sound').ariaPressed !== 'true') return;
  const osc=audio.createOscillator(), gain=audio.createGain(), now=audio.currentTime;
  osc.frequency.value=frequency;
  gain.gain.setValueAtTime(.001,now);
  gain.gain.exponentialRampToValueAtTime(.055,now+.012);
  gain.gain.exponentialRampToValueAtTime(.0001,now+.65);
  osc.connect(gain).connect(audio.destination);osc.start();osc.stop(now+.7);
}
$('sound').onclick=() => {
  audio ??= new AudioContext();
  audio.resume();
  $('sound').ariaPressed = String($('sound').ariaPressed!=='true');
  chime();
};
document.addEventListener('click', e=>{
  const button=e.target.closest('button');
  if (button && button.id!=='sound') chime(button.classList.contains('landmark')?1020:525);
},true);
