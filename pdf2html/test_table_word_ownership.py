"""Glyph ownership at detected dividers, using an actual PDF text layer."""
from io import BytesIO
import unittest

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.html_tables import table_html
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells


def render_fields(fields, merged=False):
    boxes = [(45, 100, 160, 130), (160, 100, 305, 130)]
    boxes.extend([(45, 130, 305, 160)] if merged else
                 [(45, 130, 160, 160), (160, 130, 305, 160)])
    table = structure_from_cells(boxes, 'lines')
    table['id'] = 'example'
    with pymupdf.open() as doc:
        page = doc.new_page()
        page.insert_text((53, 120), 'Name', fontsize=10)
        page.insert_text((170, 120), 'Value', fontsize=10)
        for x, text in fields:
            page.insert_text((x, 149), text, fontsize=10)
        data = doc.tobytes()
    with pdfplumber.open(BytesIO(data)) as source:
        markup = table_html(table, source.pages[0].chars, 1, header_rows=1)
    return BeautifulSoup(markup, 'html.parser')


class TableWordOwnershipTests(unittest.TestCase):
    def test_divider_between_letters_in_same_word_requires_review(self):
        with self.assertRaisesRegex(ValueError, 'splits a word'):
            render_fields([(53, 'Gene-A'), (153, 'CROSSING')])

    def test_close_separate_fields_remain_separate(self):
        # The C ends 0.28 points left of the divider.
        soup = render_fields([(152.5, 'C'), (160.3, 'ROSSING')])
        self.assertEqual([cell.text for cell in soup.select('tbody td')], ['C', 'ROSSING'])

    def test_one_pdf_text_run_can_contain_two_columns(self):
        soup = render_fields([(152.5, 'C ROSSING')])
        self.assertEqual([cell.text.strip() for cell in soup.select('tbody td')], ['C', 'ROSSING'])

    def test_word_inside_a_spanning_cell_is_preserved(self):
        soup = render_fields([(153, 'CROSSING')], merged=True)
        cell = soup.select_one('tbody tr').find(['th', 'td'])
        self.assertEqual((cell.text, cell['colspan']), ('CROSSING', '2'))
