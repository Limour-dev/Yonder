"""Build the paper locally with Pandoc, Chrome, beautifulsoup4, pypdf and PyMuPDF.

    python3 paper/build_pdf.py /tmp/yonder-paper [--doi 10.5281/zenodo.RECORD]

Use the reserved version DOI, not the DOI for all versions. No network upload.
"""

import argparse
import os
from pathlib import Path
import re
import subprocess
from tempfile import TemporaryDirectory
from xml.etree import ElementTree

from bs4 import BeautifulSoup
import pymupdf
from pypdf import PdfReader, PdfWriter


ROOT = Path(__file__).resolve().parent
PANDOC = os.environ.get('PANDOC', 'pandoc')
CHROME = os.environ.get('CHROME', 'google-chrome')


def layout(source):
    html = subprocess.check_output([
        PANDOC, '-f', 'markdown+pipe_tables+autolink_bare_uris-tex_math_dollars-implicit_figures',
        '-t', 'html5', '--wrap=none',
    ], input=source, text=True)
    doc = BeautifulSoup(f'<!doctype html><html lang="en"><head></head><body>{html}</body></html>', 'html.parser')
    title = doc.new_tag('title')
    title.string = doc.h1.get_text()
    doc.head.append(title)
    doc.head.append(doc.new_tag('meta', charset='utf-8'))
    style = doc.new_tag('style')
    style.string = (ROOT / 'print.css').read_text()
    doc.head.append(style)

    figures = []
    numbers = [str(i) for i in range(1, 15)] + ['B.1', 'B.2']
    for number, image in zip(numbers, doc.find_all('img'), strict=True):
        path = ROOT / image['src']
        if path.parent != ROOT / 'figures' or path.suffix != '.svg':
            raise ValueError(f'Expected a local SVG: {path.name}')
        svg = ElementTree.parse(path).getroot()
        image['src'] = path.as_uri()
        block = image.parent
        heading, note = block.find_previous_sibling(), block.find_next_sibling()
        assert heading.get_text().startswith(f'Figure {number}. ') and note.em
        assert heading.get_text() == svg.findtext('{http://www.w3.org/2000/svg}title'), path.name
        figure = doc.new_tag('figure')
        heading.insert_before(figure)
        figure.extend([heading.extract(), image.extract(), note.extract()])
        block.decompose()
        figures.append((heading.get_text(), note.get_text(), svg))
    assert len(figures) == source.count('](figures/')
    assert len(doc.find_all('table')) == len(re.findall(r'^\|---\|', source, re.M))
    for p in doc.find_all('p'):
        if p.strong and p.get_text() == p.strong.get_text():
            p['class'] = 'label'
    for header in doc.find_all('h1'):
        if header.get_text().startswith('Part '):
            header['class'] = 'part'
    for ref in doc.find(id='references').find_next_siblings():
        if ref.name == 'h1':
            break
        ref['class'] = 'reference'
    license_page = doc.new_tag('section', attrs={'class': 'license'})
    for paragraph in (ROOT.parent / 'LICENSE').read_text().strip().split('\n\n'):
        p = doc.new_tag('p')
        p.string = ' '.join(paragraph.split())
        license_page.append(p)
    doc.body.append(license_page)
    return doc, figures


def compact(text):
    return ''.join(text.split())


def bookmarks(writer, doc, pages):
    page = 0
    part = chapter = None
    for tag in doc.select('h1, h2, figure .label'):
        label = tag.get_text()
        if 'part' in tag.get('class', []):
            continue
        while compact(label) not in pages[page]:
            page += 1
        if tag.name == 'h1':
            previous = tag.find_previous_sibling()
            if previous and 'part' in previous.get('class', []):
                label = f'{previous.get_text()}. {label}'
            part = chapter = writer.add_outline_item(label, page)
        elif tag.name == 'h2':
            chapter = writer.add_outline_item(label, page, parent=part)
        else:
            writer.add_outline_item(label, page, parent=chapter)
    writer.add_outline_item('License', len(pages) - 1)


def check(pdf, figures):
    with pymupdf.open(pdf) as doc:
        pages = [compact(p.get_text()) for p in doc]
        assert pages
        assert not any(p.get_images() for p in doc), 'Raster image in vector paper'
        for i, text in enumerate(pages, 1):
            assert f'{i}/{len(pages)}' in text and '\ufffd' not in text, i
        print(f'{len(pages)} A4 pages, no raster images')
        for heading, note, svg in figures:
            page, = [i for i, text in enumerate(pages) if compact(heading) in text]
            assert compact(note) in pages[page], heading
            for label in svg.iter('{http://www.w3.org/2000/svg}text'):
                assert compact(label.text) in pages[page], (heading, label.text)
            print(f'p. {page + 1}: {heading}')
        return pages


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('output', type=Path, help='Output directory')
    parser.add_argument('--doi', help='Reserved Zenodo DOI')
    args = parser.parse_args()
    source = (ROOT / 'main_text.md').read_text()
    if args.doi:
        if not re.fullmatch(r'10\.5281/zenodo\.\d+', args.doi):
            parser.error('Expected a Zenodo DOI, without URL prefix')
        link = f'https://doi.org/{args.doi}'
        source = source.replace('*To be assigned upon archival publication.*', link)
        source = source.replace('[DOI pending].', link)
    doc, figures = layout(source)
    args.output.mkdir(parents=True, exist_ok=True)
    name = 'Yonder-1.0-preview.pdf' if '[DOI pending]' in source else 'Yonder-1.0.pdf'
    with TemporaryDirectory(dir=args.output.resolve()) as tmp:
        folder = Path(tmp)
        html = folder / 'paper.html'
        html.write_text(str(doc))
        raw = folder / 'chrome.pdf'
        subprocess.run([
            CHROME, '--headless', '--disable-gpu', '--no-pdf-header-footer',
            '--run-all-compositor-stages-before-draw', '--virtual-time-budget=20000',
            f'--user-data-dir={folder / "profile"}', f'--print-to-pdf={raw}', html.as_uri(),
        ], check=True, timeout=120)
        writer = PdfWriter(clone_from=raw)
        writer.metadata = None
        writer.add_metadata({'/Author': doc.p.strong.get_text(), '/Title': doc.title.get_text()})
        pages = check(raw, figures)
        bookmarks(writer, doc, pages)
        writer.write(folder / name)
        assert len(PdfReader(folder / name).pages) == len(pages)
        (folder / name).replace(args.output / name)


if __name__ == '__main__':
    main()
