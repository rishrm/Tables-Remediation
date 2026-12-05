"""Verify row ownership when an image-derived grid stacks records under one label."""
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


HEADINGS = ['Material', 'Station', 'Count', 'Level', 'Estimate']
RECORDS = [
    ['Quartz', 'North', '4', '2.5', '0.37'],
    ['', 'South', '6', '2.5', ''],
    ['Slate', 'North', '8', '4.7', '0.42'],
    ['', 'South', '9', '4.7', ''],
]
MODULE = 'content_accessibility_utility_on_aws.table_resolution.'


def specimen_pdf(changes=(), shift=None):
    xs = [40, 112, 187, 255, 330, 410]
    ys = [100, 122, 160, 198]
    rows = [HEADINGS.copy(), *(row.copy() for row in RECORDS)]
    for row, col, text in changes:
        rows[row][col] = text
    boxes = [(left, top, right, bottom) for top, bottom in zip(ys, ys[1:])
             for left, right in zip(xs, xs[1:])]
    detected = structure_from_cells(boxes, 'img2table')
    detected['id'] = 'samples'
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((40, 94), 'Table 1. Field observations', fontsize=9)
        for r, (base, fields) in enumerate(zip([115, 136, 153, 174, 191], rows)):
            for col, value in enumerate(fields):
                if value:
                    y = base + 5 if (r, col) == shift else base
                    page.insert_text((xs[col] + 3, y), value, fontsize=9)
        page.insert_text((40, 223), 'End of observations.', fontsize=9)
        stream = page.get_contents()[0]
        rules = b''.join(f'q 370 0 0 .5 40 {page.rect.height-top-.5} cm '.encode()
                         + b'BI /W 1 /H 1 /BPC 1 /IM true ID \x00 EI Q\n' for top in (100, 122, 198))
        doc.update_stream(stream, rules + doc.xref_stream(stream))
        return doc.tobytes(), detected


def export(data, detected, **options):
    with pdfplumber.open(BytesIO(data)) as src, patch(MODULE + 'reader.detect_page',
                                                     return_value={'tables': [detected]}):
        return resolve_page(src.pages[0], **options)


class StackedGroupRowTests(TestCase):
    def test_both_reader_paths_split_groups_and_preserve_blank_and_repeated_values(self):
        data, detected = specimen_pdf()
        with TemporaryDirectory() as tmp, patch.object(reader_local, 'RUNS', Path(tmp)), patch(
                MODULE + 'article.detect_page', return_value={'tables': [detected]}):
            with reader_local.app.test_client().post('/preview', data={
                'document': (BytesIO(data), 'observations.pdf'), 'title': 'Observations',
            }, follow_redirects=True) as response:
                self.assertEqual(response.status_code, 200)
                article = BeautifulSoup(response.data, 'html.parser').article
        standalone, = export(data, detected).tables
        self.assertEqual(article.get_text().count('End of observations.'), 1)
        for table in (article.table, BeautifulSoup(standalone, 'html.parser').table):
            rows = [[c.text for c in tr.find_all(['td','th'], recursive=False)] for tr in table.select('tr')]
            self.assertEqual(rows, [HEADINGS, *RECORDS])
            columns = table.select('thead th')
            self.assertEqual(len(table.select('tbody')), 2)
            for body in table.select('tbody'):
                group, = body.select('th[scope=rowgroup]')
                self.assertEqual(group['headers'], [columns[0]['id']])
                self.assertEqual(len(body.select('tr')), 2)
                for row in body.select('tr'):
                    station, = row.select('th[scope=row]')
                    self.assertEqual(station['headers'], [columns[1]['id'], group['id']])
                    for col, cell in enumerate(row.find_all(['th', 'td'], recursive=False)[2:], 2):
                        self.assertEqual(cell['headers'], [columns[col]['id'], group['id'], station['id']])
        self.assertEqual(detected['row_count'], 3)

    def test_uncorroborated_line_breaks_are_left_for_review(self):
        cases = {
            'unlabeled group axis': {'changes': [(0, 0, '')]},
            'different record sequence': {'changes': [(4, 1, 'Other')]},
            'duplicate record label': {'changes': [(2, 1, 'North')]},
            'repeated group label': {'changes': [(3, 0, 'Quartz')]},
            'only one numeric anchor': {'changes': [(4, 2, 'uncertain')]},
            'staggered field': {'shift': (2, 3)},
            'duplicate column headings': {'changes': [(0, 4, 'Level')]},
        }
        for reason, options in cases.items():
            with self.subTest(reason=reason):
                result = export(*specimen_pdf(**options))
                self.assertEqual(result.tables, [])
                self.assertTrue(result.review)

    def test_explicit_row_header_setting_still_applies(self):
        result = export(*specimen_pdf(), row_headers=False)
        table = BeautifulSoup(result.tables[0], 'html.parser').table
        self.assertEqual(len(table.select('tbody tr')), 4)
        self.assertFalse(table.select('tbody th'))
