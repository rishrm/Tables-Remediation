"""Only caption-confirmed groups in a uniform ruled matrix get row-group scope."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

import reader_local

from content_accessibility_utility_on_aws.table_resolution.grouped_headers import grouped_header_plan
from content_accessibility_utility_on_aws.table_resolution.printed_rules import PrintedHeader
from content_accessibility_utility_on_aws.table_resolution.reader import resolve_page
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells


def plan(rows, caption='Table 1. Measurements in Quartz and Pyrite', *, artwork=False):
    boxes = [(c * 50, r * 20, (c + 1) * 50, (r + 1) * 20)
             for r, row in enumerate(rows) for c in range(len(row))]
    table = structure_from_cells(boxes, 'img2table')
    cells = sorted(table['cells'], key=lambda c: (c['row'], c['column']))
    values = {c['id']: rows[c['row']][c['column']] for c in cells}
    printed = PrintedHeader(caption, (0, 0, 1, 1), [], artwork) if caption else None
    result = grouped_header_plan(table, cells, values, printed)
    return result, {(c['row'], c['column']): c['id'] for c in cells}


class GroupedHeaderTests(TestCase):
    def setUp(self):
        self.rows = [
            ['', 'Station', 'Reading (mm)'],
            ['Quartz', 'North', '0.43(2)'], ['', 'South', '0.41(8)'],
            ['Pyrite', 'North', '14'], ['', 'South', '15'],
        ]

    def test_blank_corner_and_captioned_groups(self):
        groups, ids = plan(self.rows)
        self.assertEqual(groups.starts, {1: ids[1, 0], 3: ids[3, 0]})
        self.assertEqual(groups.group_for_row, {
            1: ids[1, 0], 2: ids[1, 0], 3: ids[3, 0], 4: ids[3, 0]})
        self.assertEqual(groups.row_headers, {r: (ids[r, 1],) for r in range(1, 5)})

    def test_duplicate_text_and_repeated_pairs_keep_independent_rows(self):
        rows = [
            ['', 'Start point', 'End point', 'Length (m)'],
            ['Quartz', 'West', 'South', '3.1'], ['', 'West', 'North', '3.4'],
            ['', 'West', 'North', '3.4'],
            ['Pyrite', 'West', 'North', '3.4'], ['', 'North', 'East', '1.2'],
        ]
        groups, ids = plan(rows)
        self.assertEqual(groups.starts, {1: ids[1, 0], 4: ids[4, 0]})
        self.assertEqual(groups.group_for_row[3], ids[1, 0])
        self.assertEqual(groups.group_for_row[4], ids[4, 0])
        for r in range(1, 6):
            self.assertEqual(groups.row_headers[r], (ids[r, 1], ids[r, 2]))
        self.assertNotEqual(groups.row_headers[2], groups.row_headers[3])

    def test_sparse_fields_require_independent_caption_and_header_evidence(self):
        for caption in ('', 'Table 1. Quartzite and Pyrite', 'Table 1. Quartz and Galena'):
            with self.subTest(caption=caption):
                self.assertIsNone(plan(self.rows, caption)[0])
        self.assertIsNone(plan(self.rows, artwork=True)[0])
        for row, col, replacement in ((0, 1, ''), (0, 2, 'Station'), (1, 0, ''), (3, 0, 'Quartz'),
                                      (1, 2, 'Absent'), (2, 1, 'North'), (2, 0, 'Other')):
            with self.subTest(row=row, col=col, replacement=replacement):
                rows = [r.copy() for r in self.rows]
                rows[row][col] = replacement
                self.assertIsNone(plan(rows)[0])

    def test_public_reader_and_table_export_link_values_to_their_own_record_and_group(self):
        rows = [
            ['', 'Start point', 'End point', 'Length (m)'],
            ['Quartz', 'West', 'South', '3.1'], ['', 'West', 'North', '3.4'],
            ['', 'West', 'North', '3.4'],
            ['Pyrite', 'West', 'North', '3.4'], ['', 'North', 'East', '1.2'],
        ]
        xs = [40, 120, 200, 280, 360]
        ys = [100 + 20 * r for r in range(len(rows) + 1)]
        grid = structure_from_cells([(a, top, b, bottom) for top, bottom in zip(ys, ys[1:])
                                    for a, b in zip(xs, xs[1:])], 'img2table')
        grid['id'] = 'stations'
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((40, 95), 'Table 1. Lengths in Quartz and Pyrite', fontsize=9)
            for y, row in zip(ys, rows):
                for x, value in zip(xs, row):
                    if value:
                        page.insert_text((x + 4, y + 14), value, fontsize=9)
            stream = page.get_contents()[0]
            rules = b''.join(f'q 320 0 0 .5 40 {page.rect.height-y-.5} cm '.encode()
                             + b'BI /W 1 /H 1 /BPC 1 /IM true ID \x00 EI Q\n'
                             for y in (ys[0], ys[1], ys[-1]))
            doc.update_stream(stream, rules + doc.xref_stream(stream))
            data = doc.tobytes()
        with TemporaryDirectory() as tmp, patch.object(reader_local, 'RUNS', Path(tmp)), patch(
                'content_accessibility_utility_on_aws.table_resolution.article.detect_page',
                return_value={'tables': [grid]}):
            with reader_local.app.test_client().post('/preview', data={
                    'document': (BytesIO(data), 'stations.pdf'), 'title': 'Station measurements'},
                    follow_redirects=True) as response:
                self.assertEqual(response.status_code, 200)
                article = BeautifulSoup(response.data, 'html.parser').article
        with pdfplumber.open(BytesIO(data)) as source, patch(
                'content_accessibility_utility_on_aws.table_resolution.reader.detect_page',
                return_value={'tables': [grid]}):
            standalone = resolve_page(source.pages[0])
        self.assertEqual(len(standalone.tables), 1)
        for table in (article.table, BeautifulSoup(standalone.tables[0], 'html.parser').table):
            self.assertEqual([cell.text for cell in table.thead.tr.find_all(['th', 'td'])], rows[0])
            headings = {h.text: h['id'] for h in table.select('thead th[scope=col]')}
            self.assertEqual(set(headings), set(rows[0][1:]))
            bodies = table.find_all('tbody', recursive=False)
            self.assertEqual([len(body.find_all('tr')) for body in bodies], [3, 2])
            r = 1
            for body in bodies:
                group, = body.select('th[scope=rowgroup]')
                self.assertEqual(group.text, rows[r][0])
                for tr in body.find_all('tr'):
                    cells = tr.find_all(['td', 'th'], recursive=False)
                    self.assertEqual([cell.text for cell in cells], rows[r])
                    start, end = tr.select('th[scope=row]')
                    self.assertEqual(start['headers'], [headings['Start point'], group['id']])
                    self.assertEqual(end['headers'], [headings['End point'], group['id']])
                    self.assertEqual(cells[-1]['headers'], [
                        headings['Length (m)'], group['id'], start['id'], end['id']])
                    for ref in cells[-1]['headers']:
                        self.assertEqual(len(table.find_all('th', id=ref)), 1)
                    r += 1
