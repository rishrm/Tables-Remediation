"""Exercise lettered tables and their printed groups through the actual PDF readers."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

import reader_local
from content_accessibility_utility_on_aws.table_resolution.multipart_grid import multipart_tables
from content_accessibility_utility_on_aws.table_resolution.reader import resolve_page


def draw_panel(page, top, title, rows, columns, rules):
    page.insert_text((40, top - 22), title[0], fontsize=8)
    page.insert_text((40, top - 11), title[1], fontsize=8)
    for index, row in enumerate(rows):
        for x, text in zip(columns[index], row):
            if text:
                page.insert_text((x, top + 10 + 12 * index), text, fontsize=8)
    stream = page.get_contents()[0]
    masks = b''.join(
        f'q {right-left} 0 0 .5 {left} {page.rect.height-top-dy-.5} cm '.encode()
        + b'BI /W 1 /H 1 /BPC 1 /IM true ID \x00 EI Q\n'
        for left, dy, right in rules
    )
    page.parent.update_stream(stream, masks + page.parent.xref_stream(stream))


def multipart_pdf(*, missing_value=False, numbered=True):
    with pymupdf.open() as doc:
        page = doc.new_page(width=480, height=600)
        number = 'Table 9' if numbered else 'Figure 9'
        panels = [
            ('Properties', [('Mass', '11', '23'), ('Finish', 'Smooth', 'Rough'), ('Length', '4', '3')]),
            ('Acquisition', [('Method', 'Recorded by', 'Recorded by'), ('', 'direct observation', 'direct observation'),
                             ('Accepted', '', ''), ('records', '18', '' if missing_value else '21'),
                             ('Bounds', '1,', '3,'), ('', '2', '4')]),
        ]
        for top, letter, (title, body) in zip((90, 290), 'ab', panels):
            rows = [(title, '', ''), ('Sample', 'Basalt', 'Slate'), *body]
            draw_panel(page, top, (f'{number}({letter})', f'{title} for the specimens'), rows,
                       [(40, 155, 280)] * len(rows), [(40, 0, 400), (40, 12 * len(rows) + 1, 400)])
        page = doc.new_page(width=480, height=600)
        rows = [
            ('Calibration', 'Basalt', 'Slate'), ('Method', 'I', 'II', 'I', 'II'),
            ('Group statistics',), ('Average', '1', '3', '5', '7'), ('Range', '2', '4', '6', '8'),
            ('Deviation', '-', '', '7', '2'), ('Sample count', '9', '9', '6', '6'),
            ('Settings common to all samples',), ('Instrument', 'Survey meter'),
        ]
        cols = [(40, 179, 292)] + [(40, 165, 222, 275, 331)] * 7 + [(40, 150)]
        draw_panel(page, 90, (f'{number}(c)', 'Calibration results for the specimens'), rows, cols,
                   [(40, 0, 400), (150, 13, 250), (260, 13, 360), (40, 25, 400),
                    (40, 85, 400), (40, 109, 400)])
        page.insert_text((40, 220), 'Independent observation.', fontsize=8)
        return doc.tobytes()


class MultipartReaderTests(TestCase):
    def test_real_pdf_upload_and_standalone_export(self):
        data = multipart_pdf()
        with TemporaryDirectory() as folder, patch.object(reader_local, 'RUNS', Path(folder)):
            with reader_local.app.test_client().post('/preview', data={
                'document': (BytesIO(data), 'specimens.pdf'), 'title': 'Specimen comparison',
            }, follow_redirects=True) as response:
                self.assertEqual(response.status_code, 200)
                article = BeautifulSoup(response.data, 'html.parser').article
        tables = article.select('table')
        self.assertEqual([t.caption.text.split()[1] for t in tables], ['9(a)', '9(b)', '9(c)'])
        self.assertEqual(article.get_text().count('Independent observation.'), 1)
        for t in tables:
            self.assertEqual(t.parent.get('aria-labelledby'), t.caption['id'])
        with pdfplumber.open(BytesIO(data)) as pdf:
            standalone = [BeautifulSoup(markup, 'html.parser').table for page in pdf.pages
                          for markup in resolve_page(page).tables]
        self.assertEqual(len(standalone), 3)
        for _, second, third in (tables, standalone):
            row = next(r for r in second.select('tbody tr') if r.th.text == 'Accepted records')
            self.assertEqual([c.text for c in row.select('td')], ['18', '21'])
            self.assertEqual(second.select_one('tbody tr td').text, 'Recorded by direct observation')
            row = next(r for r in third.select('tr') if r.th.text == 'Deviation')
            self.assertEqual([c.text for c in row.select('td')], ['-', '', '7', '2'])
            refs = [third.find('th', id=ref).text for ref in row.select('td')[2]['headers']]
            self.assertEqual(refs, ['Slate', 'I', 'Group statistics', 'Deviation'])
            self.assertEqual(third.select_one('tbody:last-child td')['colspan'], '4')

    def test_incomplete_records_and_figure_captions_abstain(self):
        with pdfplumber.open(BytesIO(multipart_pdf(missing_value=True))) as pdf:
            self.assertEqual([header.caption.split()[1] for _, header in multipart_tables(pdf.pages[0])],
                             ['9(a)'])
        with pdfplumber.open(BytesIO(multipart_pdf(numbered=False))) as pdf:
            self.assertFalse(any(multipart_tables(p) for p in pdf.pages))

    def test_explicit_row_header_setting_keeps_the_column_tiers(self):
        with pdfplumber.open(BytesIO(multipart_pdf())) as pdf:
            result = resolve_page(pdf.pages[1], row_headers=False)
            self.assertEqual(len(result.tables), 1)
            table = BeautifulSoup(result.tables[0], 'html.parser').table
            self.assertFalse(table.select('tbody th[scope=row]'))
            row = next(r for r in table.select('tbody tr') if r.find(['td','th']).text == 'Average')
            self.assertEqual([table.find('th', id=h).text for h in row.find_all('td')[1]['headers']],
                             ['Basalt', 'I', 'Group statistics'])
