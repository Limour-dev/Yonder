"""Independent library documents. Only the guest projection may supply content."""

from datetime import datetime
from html import escape
import re
from urllib.parse import parse_qsl, urlencode

from .guest_library import article, catalogue


HTML = 'text/html; charset=utf-8'


def document(title, content, status=200):
    return status, HTML, f'''<!doctype html>
<html lang="zh-CN"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{escape(title)} · Yonder</title>
<link rel="stylesheet" href="/style.css"><script type="module" src="/guest.js"></script>
</head><body class="libraryPage">
<header><a class="brand" href="/">Yonder</a><a id="memberLogin" href="?login">成员登录后重查</a></header>
<main>{content}</main></body></html>'''.encode()


def published(item):
    date = datetime.fromisoformat(item['published_at'])
    return f'<small>文献 {item["article_id"]} · {date:%Y-%m-%d %H:%M} UTC</small>'


def detail(directory, article_id, offset):
    item = article(directory, article_id, offset)
    back = '<a href="/library">← 返回书目</a>'
    if not item:
        return document('文献不可用', back + '<h1>文献不可用</h1><p>请核对地址，或以本公会成员身份登录后重查。</p>', 404)
    body = escape(item['body']).replace('\r', '&#13;')  # Preserve CR even across HTML page boundaries.
    more = f'<a rel="next" href="?offset={item["next_offset"]}">继续阅读 →</a>' if 'next_offset' in item else ''
    return document(item['title'], f'''<div class="row">{back}<span class="tag">游客可读</span></div>
<article class="panel box"><h1 dir="auto">{escape(item['title'])}</h1>
{published(item)}
<p>任何人都能阅读、保存或转发。<span id="shareLink"></span></p>
<div id="original" class="articleBody">{body}</div>{more}</article>''')


def listings(directory, query):
    if len(query) > 1024 or re.search(r'%(?![0-9a-fA-F]{2})', query):
        raise ValueError('invalid query')
    pairs = parse_qsl(query, keep_blank_values=True, strict_parsing=True, errors='strict', max_num_fields=2)
    fields = dict(pairs)
    if len(fields) != len(pairs) or fields.keys() - {'q', 'before'}:
        raise ValueError('invalid fields')
    keyword = fields.get('q', '')
    page = catalogue(directory, keyword, fields.get('before'))
    hits = ''.join(f'''<article class="panel entry">
<a href="/library/{item['article_id']}" dir="auto">{escape(item['title'])}</a>
{published(item)}</article>''' for item in page['items'])
    if not hits:
        hits = '<p>本页没有匹配的游客文献。</p>'
    if page['next_before']:
        more = urlencode({'q': keyword, 'before': page['next_before']})
        hits += f'<a rel="next" href="/library?{escape(more)}">继续查找更早的文献 →</a>'
    return document('图书馆', f'''<div class="panel box">
<h1>图书馆</h1><p>仅展示作者允许游客阅读的在架文献，最新发表的在前。</p>
<form id="searchBooks" hidden><label>搜索标题和正文
<input type="search" maxlength="64" value="{escape(keyword)}"></label>
<div class="row"><button>搜索</button><a href="/library">最新文献</a></div></form></div>
<section class="stack">{hits}</section>''')


def render(directory, target):
    path, _, query = target.partition('?')
    if path == '/library':
        try:
            return listings(directory, query)
        except ValueError:
            return document('查询无效', '<p>请核对关键词和翻页参数。</p><a href="/library">返回书目</a>', 400)
    article_id = path.removeprefix('/library/')
    if not query:
        return detail(directory, article_id, 0)
    match = re.fullmatch(r'offset=([1-9][0-9]{0,18})', query)
    return detail(directory, article_id, int(match[1])) if match else detail(directory, '', 0)
