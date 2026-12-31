// Presentation only: safe Markdown for articles and previews.
import {text} from './ui.js';

export {articleBody};

// Only explicit HTTP(S) links are interactive. Never interpret member text as HTML or load images.
const inlineTokens = new RegExp([
  /\\(?<escaped>[\\`*_~[\]])/,
  /`(?<code>[^`]+)`/,
  /(?<!!)\[(?<label>[^\]]+)\]\((?<url>https?:\/\/(?:[^\s()]|\([^\s()]*\))+)\)/,
  /(?<!\w)(?<under>_{1,2})(?!\s).+?(?<!\s)\k<under>(?!\w)/,
  /(?<mark>\*{1,2}|~~)(?!\s).+?(?<!\s)\k<mark>(?!\*)/,
].map(pattern => pattern.source).join('|'), 'gi');
const maxNesting = 8;

function articleInline(parent, source, depth = 0) {
  if (source.includes('\0')) {
    for (const part of source.split(/(\0\{[^{}]{52}(?::[1-9][0-9]{0,15})?\})/)) {
      if (part.includes('\0')) parent.append(text('span', part, 'inlineObject'));
      else if (part) articleInline(parent, part, depth);
    }
    return;
  }
  if (depth >= maxNesting) return parent.append(source);
  let start = 0;
  for (const match of source.matchAll(inlineTokens)) {
    const raw = match[0];
    const {escaped, code, label, url, under, mark} = match.groups;
    parent.append(source.slice(start, match.index));
    start = match.index + raw.length;
    if (escaped) parent.append(escaped);
    else if (code) parent.append(text('code', code));
    else if (url) {
      const link = text('a', label);
      link.href = url;
      link.target = '_blank';
      link.rel = 'noopener noreferrer';
      parent.append(link);
    } else {
      const width = (under || mark).length;
      const span = text(mark === '~~' ? 'del' : width === 2 ? 'strong' : 'em', '');
      articleInline(span, raw.slice(width, -width), depth + 1);
      parent.append(span);
    }
  }
  parent.append(source.slice(start));
}

function tableCells(line) {
  return line.trim().replace(/^\||\|$/g, '').split('|').map(cell => cell.trim());
}

function tableRow(section, line, tag) {
  const row = section.insertRow();
  for (const cell of tableCells(line)) {
    const element = text(tag, '');
    articleInline(element, cell);
    row.append(element);
  }
}

const bullet = /^ *(?:[-+*]|(\d{1,9})[.)])\s+/;
function articleList(parent, lines, index, depth) {
  const first = bullet.exec(lines[index]);
  const list = text(first[1] ? 'ol' : 'ul', '');
  if (first[1]) list.start = Number(first[1]);
  let marker = first;
  while (marker && Boolean(marker[1]) === Boolean(first[1])) {
    const li = text('li', '');
    const indent = ' '.repeat(marker[0].length);
    const rows = [lines[index++].slice(indent.length)];
    while (lines[index]?.startsWith(indent)) rows.push(lines[index++].slice(indent.length));
    articleBlocks(li, rows, depth + 1);
    list.append(li);
    marker = bullet.exec(lines[index] || '');
  }
  parent.append(list);
  return index;
}

function articleBlocks(parent, lines, depth = 0) {
  if (depth >= maxNesting) return parent.append(text('pre', lines.join('\n')));
  let paragraph;
  for (let i = 0; i < lines.length;) {
    const line = lines[i++];
    const fence = /^ {0,3}(`{3,}|~{3,})/.exec(line);
    const heading = /^ {0,3}(#{1,6})\s+(.+)/.exec(line);
    if (!line.trim()) {
      paragraph = null;
      continue;
    }
    if (fence) {
      const end = new RegExp(`^ {0,3}${fence[1][0]}{${fence[1].length},}\\s*$`);
      const start = i;
      while (i < lines.length && !end.test(lines[i])) i++;
      const pre = text('pre', '');
      pre.append(text('code', lines.slice(start, i).join('\n')));
      parent.append(pre);
      i++;
    } else if (heading) {
      const title = text(`h${heading[1].length}`, '');
      articleInline(title, heading[2]);
      parent.append(title);
    } else if (/^ {0,3}(?:-{3,}|\*{3,}|_{3,})\s*$/.test(line)) {
      parent.append(text('hr', ''));
    } else if (/^ {0,3}>/.test(line)) {
      const quote = text('blockquote', '');
      const start = i - 1;
      while (i < lines.length && /^ {0,3}>/.test(lines[i])) i++;
      articleBlocks(quote, lines.slice(start, i).map(row => row.replace(/^ {0,3}> ?/, '')), depth + 1);
      parent.append(quote);
    } else if (bullet.test(line)) {
      i = articleList(parent, lines, i - 1, depth);
    } else if (line.includes('|') && lines[i]?.includes('|') && tableCells(lines[i]).every(cell => /^:?-+:?$/.test(cell))) {
      const table = text('table', '');
      tableRow(table.createTHead(), line, 'th');
      const body = table.createTBody();
      i++;
      while (lines[i]?.includes('|')) tableRow(body, lines[i++], 'td');
      parent.append(table);
    } else {
      if (!paragraph) {
        paragraph = text('p', '');
        parent.append(paragraph);
      } else paragraph.append('\n');
      articleInline(paragraph, line);
      continue;
    }
    paragraph = null;
  }
}

function articleBody(source) {
  if (source?.faded) return text('p', '〔原文已消逝〕');
  const body = text('div', '', 'articleBody');
  articleBlocks(body, source.split(/\r\n?|\n/));
  return body;
}

// Member identity, references and actions belong to the caller, not the reading component.
export function articleContent({article_id, title, published_at, body}) {
  const content = text('div', '');
  content.dataset.article = article_id;
  content.append(text('strong', title || '无题'), text('small', `文献 ${article_id} · ${new Date(published_at).toLocaleString()}`),
    articleBody(body));
  return content;
}

export function copyLink(path) {
  const button = text('button', '复制链接', 'quiet copyLink');
  const url = location.origin + path;
  button.onclick = async () => {
    try {
      await navigator.clipboard.writeText(url);
      button.textContent = '已复制链接';
    } catch {
      button.textContent = `请手动复制 ${url}`;
    }
  };
  return button;
}
