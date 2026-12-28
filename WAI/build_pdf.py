"""Run python3 WAI/build_pdf.py with Pandoc 3, Chrome 131+, beautifulsoup4 and PyMuPDF."""

import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

import pymupdf
from bs4 import BeautifulSoup


HERE = Path(__file__).resolve().parent
OUTPUT = HERE.parent / '.yonder' / 'Skill-as-a-World.pdf'
FORMAT = 'markdown+pipe_tables-implicit_figures-tex_math_dollars+tex_math_single_backslash+autolink_bare_uris'


def group(doc, name, *items):
    wrapper = doc.new_tag('section', attrs={'class': name})
    items[0].insert_before(wrapper)
    for item in items:
        wrapper.append(item.extract())
    return wrapper


def manuscript(folder):
    source = (HERE / 'main_text.md').read_text(encoding='utf-8')
    fragment = subprocess.check_output(
        ['pandoc', '-f', FORMAT, '-t', 'html5', '--mathml', '--wrap=none', '--syntax-highlighting=none'],
        input=source, encoding='utf-8',
    )
    doc = BeautifulSoup(f'<!doctype html><html lang="en"><head><meta charset="utf-8">'
                        f'<title></title><style></style></head><body>{fragment}</body></html>', 'html.parser')
    doc.title.string = doc.h1.text
    doc.style.string = (HERE / 'print.css').read_text(encoding='utf-8')
    assert len(doc.find_all('table')) == len(re.findall(r'^\|---\|', source, re.M))
    assert len(doc.find_all('img')) == source.count('![')
    assert len(doc.find_all('math')) == source.count(r'\[') + source.count(r'\(')
    for op in doc.find_all('mo', string='⇏'):
        op.string = '⇏'  # Use a single glyph for the negated implication.

    # Keep the title, attribution, abstract and keywords together on the first page.
    first_part = doc.select_one('h1[id^="part-"]')
    front = group(doc, 'front', *reversed(first_part.find_previous_siblings()))
    front.h1.string = doc.title.text.replace(': ', ':\n', 1)
    front.h2.name = 'p'
    front.p['class'] = 'subtitle'
    for rule in doc.select('hr'):
        rule.decompose()
    for part in doc.select('h1[id^="part-"]'):
        part.name = 'div'
        part['class'] = 'part'
    references = doc.find('h1', string='References')
    for author in references.find_next_siblings('h3'):
        if author.find_previous_sibling('h1') is not references:
            break
        lines = []
        for line in author.find_next_siblings():
            if line.name != 'p':
                break
            lines.append(line)
        author.name = 'strong'
        group(doc, 'reference', author, *lines)

    (folder / 'figures').mkdir()
    for img in doc.select('img'):
        path = Path(img['src'])
        assert path.parent == Path('figures') and path.suffix == '.svg' and (HERE / path).is_file()
        shutil.copyfile(HERE / path, folder / path)
        paragraph = img.parent
        lead = paragraph.find_previous_sibling()
        if lead.text.startswith('Figure '):
            group(doc, 'plate', lead, paragraph, paragraph.find_next_sibling())
        else:
            group(doc, 'diagram', lead, paragraph)
    for table in doc.select('table'):
        # Let content set column widths instead of Pandoc's equal pipe-table widths.
        if table.colgroup:
            table.colgroup.decompose()
        caption = table.find_previous_sibling()
        if caption.text.startswith('Table '):
            group(doc, 'tabular', caption, table)
    for p in doc.select('body > p'):
        if p.text.endswith(':') or (p.strong and p.strong.text == p.text):
            p['class'] = 'lead'
    return doc


def outline(doc, pdf):
    # Match headings in reading order, ignoring line and page wraps.
    def compact(text):
        return ''.join(text.split())

    pages = [compact(page.get_text()) for page in pdf]
    entries = []
    index = 0
    for h in doc.select('#abstract, body > h1, body > h2, body > h3'):
        title = h.text
        level = 1 if h.get('id') == 'abstract' else int(h.name[1])
        prev = h.find_previous_sibling()
        if prev and prev.get('class') == 'part':
            title = f'{prev.text} — {title}'
        index = next(i for i in range(index, len(pdf)) if compact(h.text) in pages[i])
        match = pdf[index].search_for(h.text)
        top = max(0, match[0].y0 - 45) if match and level > 1 else 0
        entries.append([level, title, index + 1, top])
    pdf.set_toc(entries, collapse=2)


def build(folder):
    doc = manuscript(folder)
    html = folder / 'paper.html'
    html.write_text(str(doc), encoding='utf-8')
    chrome = shutil.which('google-chrome') or shutil.which('chromium')
    raw = folder / 'paper.pdf'
    subprocess.run([chrome, '--headless', '--disable-gpu', '--disable-background-networking',
                    f'--user-data-dir={folder / "profile"}', '--no-pdf-header-footer',
                    '--run-all-compositor-stages-before-draw', '--virtual-time-budget=20000',
                    f'--print-to-pdf={raw}', html.as_uri()], check=True, capture_output=True, timeout=120)
    with pymupdf.open(raw) as pdf:
        assert len(pdf) > 0
        outline(doc, pdf)
        pdf.set_metadata({'creator': 'Pandoc / Chrome', 'title': doc.title.text,
                          'author': doc.select_one('.front strong').text,
                          'subject': doc.select_one('.subtitle').text,
                          'keywords': doc.select_one('.front p:last-child').text.removeprefix('Keywords: ')})
        pdf.save(folder / OUTPUT.name, garbage=3, deflate=True)
        print(f'{OUTPUT.name}: {len(pdf)} pages, {len(pdf.get_toc())} bookmarks')
    (folder / OUTPUT.name).replace(OUTPUT)


if __name__ == '__main__':
    OUTPUT.parent.mkdir(exist_ok=True)
    with TemporaryDirectory(dir=OUTPUT.parent) as temp:
        build(Path(temp))
