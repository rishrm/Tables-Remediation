"""Compare wrapped-property output in the public article reader and table-only export."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

import reader_local
from content_accessibility_utility_on_aws.table_resolution.reader import resolve_page
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells


def comparison_pdf(title):
    xs = [40, 160, 260, 360]
    ys = [100, 132, 169.5, 187.5, 217, 239]
    boxes = [(a, top, b, bottom) for top, bottom in zip(ys, ys[1:])
             for a, b in zip(xs, xs[1:])]
    candidate = structure_from_cells(boxes, 'img2table')
    candidate['id'] = 'comparison'
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 94), title, fontsize=10)
        records = [
            (120, 'Material', 'Quartz', 'Pyrite'),
            (150, 'Bulk density', '2.65', '5.01'),
            (165, 'Thermal', '', ''),
            (180, 'conductivity', '7.7', '19.2'),
            (195, 'Hardness', '7', '6'),
            (210, 'Specific heat', '', ''),
            (225, 'capacity', '740', '510'),
        ]
        for y, *fields in records:
            for x, text in zip(xs, fields):
                if text:
                    page.insert_text((x + 4, y), text, fontsize=10)
        page.insert_text((40, 262), 'Measurements complete.', fontsize=10)
        # Each full-width horizontal rule is a one-bit stencil in the PDF.
        stream = page.get_contents()[0]
        masks = b''.join(f'q 320 0 0 .5 40 {page.rect.height-y-.5} cm '.encode()
                         + b'BI /W 1 /H 1 /BPC 1 /IM true ID \x00 EI Q\n'
                         for y in (ys[0], ys[1], ys[-1]))
        doc.update_stream(stream, masks + doc.xref_stream(stream))
        return doc.tobytes(), candidate


def exports(title):
    data, candidate = comparison_pdf(title)
    with TemporaryDirectory() as tmp, patch.object(reader_local, 'RUNS', Path(tmp)), patch(
            'content_accessibility_utility_on_aws.table_resolution.article.detect_page',
            return_value={'tables': [candidate]}):
        with reader_local.app.test_client().post('/preview', data={
                'document': (BytesIO(data), 'material-comparison.pdf'), 'title': 'Materials'},
                follow_redirects=True) as response:
            if response.status_code != 200:
                raise AssertionError(f'Upload returned {response.status_code}')
            article = BeautifulSoup(response.data, 'html.parser').article
    with pdfplumber.open(BytesIO(data)) as source, patch(
            'content_accessibility_utility_on_aws.table_resolution.reader.detect_page',
            return_value={'tables': [candidate]}):
        standalone = resolve_page(source.pages[0])
    return article, standalone


class WrappedComparisonReaderTests(TestCase):
    def test_repaired_properties_and_header_links_in_both_exports(self):
        title = 'Table 1. Measurements of Quartz and Pyrite'
        article, standalone = exports(title)
        self.assertEqual(standalone.review, [])
        self.assertEqual(len(standalone.tables), 1)
        self.assertEqual(len(article.select('table')), 1)
        expected = [('Bulk density', '2.65', '5.01'), ('Thermal conductivity', '7.7', '19.2'),
                    ('Hardness', '7', '6'), ('Specific heat capacity', '740', '510')]
        for table in (article.table, BeautifulSoup(standalone.tables[0], 'html.parser').table):
            self.assertEqual(table.caption.text, title)
            self.assertEqual([h.text for h in table.select('thead th[scope=col]')], ['Material', 'Quartz', 'Pyrite'])
            rows = table.select('tbody tr')
            self.assertEqual(len(rows), len(expected))
            for row, (property_name, quartz, pyrite) in zip(rows, expected):
                self.assertEqual(row.select_one('th[scope=row]').text, property_name)
                values = row.find_all('td')
                self.assertEqual([v.text for v in values], [quartz, pyrite])
                for value, specimen in zip(values, ('Quartz', 'Pyrite')):
                    self.assertEqual([table.find('th', id=h).text for h in value['headers']], [specimen, property_name])
        self.assertEqual(article.get_text().count('Measurements complete.'), 1)

    def test_misleading_caption_cannot_authorize_specimen_headers(self):
        article, standalone = exports('Table 1. Measurements of Quartz and Granite')
        self.assertFalse(article.select('table[data-local-table="resolved"]'))
        self.assertEqual(standalone.tables, [])
        self.assertTrue(standalone.review)
        for text in ('Quartz', 'Pyrite', 'Thermal', 'conductivity', 'Specific heat', 'capacity'):
            self.assertIn(text, article.get_text())
