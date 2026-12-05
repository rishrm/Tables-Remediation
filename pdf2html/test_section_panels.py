"""Public reading paths for mixed-schema, explicitly continued scientific tables."""
from collections import Counter
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

import reader_local
from content_accessibility_utility_on_aws.table_resolution.article import resolve_article_tables
from content_accessibility_utility_on_aws.table_resolution.reader import resolve_page
from content_accessibility_utility_on_aws.table_resolution.section_panels import section_panels


def text(page, x, y, value, size=9):
    page.insert_text((x, y), value, fontsize=size)


def rules(page, heights):
    stream = page.get_contents()[0]
    masks = b''.join(f'q 380 0 0 .5 40 {page.rect.height - y - .5} cm '.encode()
                     + b'BI /W 1 /H 1 /BPC 1 /IM true ID \x00 EI Q\n' for y in heights)
    page.parent.update_stream(stream, masks + page.parent.xref_stream(stream))


def series_header(page, y, species, columns):
    text(page, 40, y, 'Basis')
    script_x = 40 + pymupdf.get_text_length('Basis', fontsize=9)
    text(page, script_x, y - 3, species, 6.5)
    text(page, script_x, y + 2.6, 'j', 6.5)
    for x, name in columns:
        text(page, x, y, name)


def sample(*, continued=4, final_group='Limestone', artwork=False):
    with pymupdf.open() as doc:
        page = doc.new_page()
        text(page, 40, 77, 'Table 4')
        text(page, 40, 89, 'Survey parameters')
        text(page, 40, 111, '(a) Indexed measurements')
        text(page, 40, 130, 'Each result uses y = 2x.')
        for x, label in [(135, 'Index'), (240, 'Pressure'), (350, 'Change')]:
            text(page, x, 152, label)
        for i, values in enumerate([('Granite', '1', '7', '0.1'), ('', '2', '8', ''),
                                    ('Limestone', '1', '6', '0.3'), ('', '2', '9', '0.4')]):
            for x, value in zip((40, 135, 240, 350), values):
                if value:
                    text(page, x, 175 + 15 * i, value)
        rules(page, (100, 117, 139, 160, 227))
        if artwork:
            pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 6), False)
            pix.clear_with(62)
            page.insert_image(pymupdf.Rect(180, 163, 212, 177), pixmap=pix)

        page = doc.new_page()
        text(page, 40, 85, f'Table {continued} (Continued.)')
        text(page, 40, 107, '(b) Observed conditions')
        for y, group, a, b in [(127, 'Granite:', '3', '4'), (142, 'Limestone:', '5', '6')]:
            for x, val in [(40, group), (170, 'p = ' + a), (320, 'q = ' + b)]:
                text(page, x, y, val)
        text(page, 40, 162, '(c) Field parameters')
        text(page, 40, 180, 'The calibration function is z = 2y.')
        text(page, 145, 202, 'Position')
        text(page, 303, 202, 'Temperature')
        for i, vals in enumerate([('Granite', 'u = 4', 's = 0'), ('', 'v = 5', ''), ('Limestone', 'u = 1', 's = 4')]):
            for x, v in zip((40, 145, 303), vals):
                if v:
                    text(page, x, 224 + 14 * i, v)
        text(page, 40, 272, 'Granite')
        series_header(page, 289, 'P', [(205, 'A'), (340, 'B')])
        for i, vals in enumerate([('j = 0', '1', ''), ('j = 1', '0', '2')]):
            for x, v in zip((40, 205, 340), vals):
                if v:
                    text(page, x, 311 + 15 * i, v)
        # The second basis header directly precedes its one measurement.
        series_header(page, 346, 'Q', [(205, 'A')])
        text(page, 40, 361, 'j = 0')
        text(page, 205, 361, '1')
        rules(page, (96, 115, 151, 169, 189, 211, 260, 279, 298, 334, 370))

        page = doc.new_page()
        text(page, 40, 85, f'Table {continued} (Continued.)')
        text(page, 40, 108, final_group)
        series_header(page, 128, 'P', [(214, 'A'), (344, 'B')])
        for i, vals in enumerate([('j = 0', '1', ''), ('j = 1', '0', '2')]):
            for x, v in zip((40, 214, 344), vals):
                if v:
                    text(page, x, 148 + 15 * i, v)
        text(page, 40, 210, 'The survey is complete.')
        rules(page, (96, 115, 136, 174))
        return doc.tobytes()


class SectionPanelTests(TestCase):
    def test_upload_and_table_export_preserve_sections_and_headerless_records(self):
        data = sample()
        with TemporaryDirectory() as tmp, patch.object(reader_local, 'RUNS', Path(tmp)):
            with reader_local.app.test_client().post('/preview', data={'document':(BytesIO(data), 'survey.pdf'),
                    'title':'Survey'}, follow_redirects=True) as response:
                self.assertEqual(response.status_code, 200)
                article = BeautifulSoup(response.data, 'html.parser').article
        actual = article.select('table[data-ruled-panel]')
        with pdfplumber.open(BytesIO(data)) as pdf:
            standalone = [BeautifulSoup(markup, 'html.parser').table for p in pdf.pages for markup in resolve_page(p).tables]
        for tables in (actual, standalone):
            self.assertEqual([len(t.select('tr')) for t in tables], [5, 2, 4, 3, 2, 3])
            for table in (tables[0], tables[2]):
                notes = table['aria-describedby'].split()
                self.assertEqual(len(notes), 1)
                self.assertIn('=', table.caption.find(id=notes[0]).text)
            self.assertIsNone(tables[1].thead)
            self.assertEqual(tables[1].tbody.th.text, 'Granite:')
            self.assertEqual(tables[2].select('tbody')[1].tr.th.text, 'Limestone')
            for table in tables[3:]:
                self.assertIn('subscript j superscript', table['aria-label'])
                first = table.select_one('tbody tr')
                self.assertIn(first.th['id'], first.td['headers'])
                self.assertIn(table.thead.th['id'], first.td['headers'])
            self.assertIn('Limestone', tables[-1]['aria-label'])
            self.assertEqual([c.text for c in tables[3].select('tbody tr')[0].find_all(['th', 'td'])],
                             ['j = 0', '1', ''])
        self.assertEqual(article.get_text().count('The survey is complete.'), 1)
        self.assertFalse(article.select('img'))
        ids = Counter(n['id'] for n in article.select('[id]'))
        for t in actual:
            self.assertEqual(t.parent.get('aria-label'), t['aria-label'])
            for cell in t.select('[headers]'):
                self.assertTrue(all(ids[key] == 1 and t.find('th', id=key) for key in cell['headers']))

    def test_continuation_requires_same_number_and_expected_group(self):
        for options, counts in [({'continued':8}, [1, 0, 0]), ({'final_group':'Other'}, [1, 4, 0]),
                                ({'artwork':True}, [0, 0, 0])]:
            with self.subTest(options=options), pdfplumber.open(BytesIO(sample(**options))) as pdf:
                self.assertEqual([len(section_panels(p)) for p in pdf.pages], counts)
        with pymupdf.open(stream=sample(), filetype='pdf') as original, pymupdf.open() as one:
            one.insert_pdf(original, from_page=2, to_page=2)
            with pdfplumber.open(BytesIO(one.tobytes())) as pdf:
                self.assertEqual(section_panels(pdf.pages[0]), [])

    def test_visible_text_disagreement_keeps_source_lines_and_images(self):
        data = sample()
        with pdfplumber.open(BytesIO(data)) as source, pymupdf.open(stream=data, filetype='pdf') as doc:
            page = doc[0]
            blocks = page.get_text('dict')['blocks']
            label = next(span for block in blocks for line in block.get('lines', [])
                         for span in line['spans'] if span['text'] == 'Pressure')
            label['text'] = 'Other field'
            decorative = set()
            with patch('content_accessibility_utility_on_aws.table_resolution.article.detect_page',
                       return_value={'tables': []}):
                recovered, findings = resolve_article_tables(source.pages[0], page, blocks, [],
                                                            decorative_block_ids=decorative)
        self.assertFalse(recovered)
        self.assertFalse(decorative)
        self.assertTrue(any(item['status'] == 'needs_review' for item in findings))

    def test_unpainted_stencils_are_not_ruling_evidence(self):
        with pymupdf.open(stream=sample(), filetype='pdf') as doc:
            page = doc[0]
            stream = page.get_contents()[0]
            doc.update_stream(stream, doc.xref_stream(stream).replace(b'ID \x00 EI', b'ID \x80 EI'))
            with pdfplumber.open(BytesIO(doc.tobytes())) as source:
                self.assertEqual(section_panels(source.pages[0]), [])

    def test_manual_header_choices_do_not_change_the_records(self):
        with pdfplumber.open(BytesIO(sample())) as pdf:
            result = resolve_page(pdf.pages[1], first_row_is_header=False, row_headers=False)
        tables = [BeautifulSoup(markup, 'html.parser').table for markup in result.tables]
        self.assertEqual(len(tables), 4)
        self.assertFalse(any(t.select('th, thead, [headers]') for t in tables))
        self.assertEqual(len(tables[2].select('tr')), 3)
