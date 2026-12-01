"""Overprinted accents must keep their base and cell in the exported grid."""
from io import BytesIO
import unittest

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.html_tables import table_html
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells


def export_mark(x, baseline, *, mark='¯', duplicate_base=False):
    cells = [(left, top, right, top + 30) for top in (100, 130)
             for left, right in ((45, 160), (160, 305))]
    table = structure_from_cells(cells, 'lines')
    table['id'] = 'example'
    with pymupdf.open() as doc:
        page = doc.new_page()
        for at, text in [((50, 120), 'Name'), ((166, 120), 'Group'), ((50, 139), 'A')]:
            page.insert_text(at, text, fontsize=10)
        page.insert_text((x, baseline), mark, fontsize=10)
        page.insert_text((170, 139), 'R3m', fontsize=10)
        if duplicate_base:
            page.insert_text((177.22, 139), '3', fontsize=10)
        data = doc.tobytes()
    with pdfplumber.open(BytesIO(data)) as source:
        html = table_html(table, source.pages[0].chars, 1, header_rows=1, row_headers=True)
    return BeautifulSoup(html, 'html.parser').table


class TableOverbarTests(unittest.TestCase):
    def test_overprinted_macron_crossing_into_previous_row_stays_on_its_digit(self):
        table = export_mark(178.3, 135)
        cell = table.tbody.tr.td
        self.assertEqual(cell.text, 'R3\u0304m')
        self.assertEqual([table.find('th', id=key).text for key in cell['headers']], ['Group', 'A'])

    def test_standalone_spacing_macron_remains_literal(self):
        cell = export_mark(210, 139).tbody.tr.td
        self.assertEqual(cell.text, 'R3m ¯')

    def test_unattached_crossing_mark_remains_ambiguous(self):
        with self.assertRaisesRegex(ValueError, 'unattached accent'):
            export_mark(210, 135)

    def test_two_possible_bases_require_review(self):
        with self.assertRaisesRegex(ValueError, 'ambiguous glyph ownership'):
            export_mark(178.3, 135, duplicate_base=True)

    def test_other_crossing_characters_and_crossed_columns_require_review(self):
        for x, baseline, mark in [(178.3, 135, '-'), (158, 139, '¯')]:
            with self.subTest(mark=mark), self.assertRaisesRegex(ValueError, 'crosses a character'):
                export_mark(x, baseline, mark=mark)
