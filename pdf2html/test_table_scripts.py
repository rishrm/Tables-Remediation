"""Check scientific notation in the HTML an uploaded PDF produces."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pymupdf
import pdfplumber

import reader_local
from content_accessibility_utility_on_aws.table_resolution.cell_text import render_cell


def notation_pdf():
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x in (45, 160, 305):
            page.draw_line((x, 100), (x, 280))
        for y in range(100, 281, 30):
            page.draw_line((45, y), (305, y))
        page.insert_text((53, 120), 'Name', fontname='hebo', fontsize=10)
        page.insert_text((170, 120), 'Value', fontname='hebo', fontsize=10)
        records = [
            ('Exponent', [('10', 10, 0), ('2', 7, -3.5)]),
            ('Formula', [('H', 10, 0), ('2', 7, 2.4), ('O', 10, 0)]),
            ('Integer', [('102', 10, 0)]),
            ('Small digit', [('10', 10, 0), ('2', 7, 0)]),
            ('Literal', [('<sup>2</sup> &', 10, 0)]),
        ]
        for row, (label, runs) in enumerate(records):
            baseline = 150 + 30 * row
            page.insert_text((53, baseline), label, fontsize=10)
            x = 170
            for text, size, shift in runs:
                page.insert_text((x, baseline + shift), text, fontsize=size)
                x += pymupdf.get_text_length(text, fontsize=size)
        return doc.tobytes()


class ReaderTableScriptTests(TestCase):
    @classmethod
    def setUpClass(cls):
        with TemporaryDirectory() as folder, patch.object(reader_local, 'RUNS', Path(folder)):
            response = reader_local.app.test_client().post('/preview', data={
                'document': (BytesIO(notation_pdf()), 'measurements.pdf'),
                'title': 'Measurements',
            }, follow_redirects=True)
            try:
                if response.status_code != 200:
                    raise AssertionError(f'Upload returned HTTP {response.status_code}')
                cls.table = BeautifulSoup(response.data, 'html.parser').select_one('article table')
            finally:
                response.close()
        cls.values = {row.th.text: row.td for row in cls.table.select('tbody tr')}

    def test_exponent_follows_the_base_as_superscript(self):
        cell = self.values['Exponent']
        self.assertEqual(cell.decode_contents(), '10<sup>2</sup>')

    def test_chemical_subscript_stays_between_element_symbols(self):
        cell = self.values['Formula']
        self.assertEqual(cell.decode_contents(), 'H<sub>2</sub>O')

    def test_baseline_numbers_and_literal_markup_stay_plain(self):
        for label in ('Integer', 'Small digit'):
            with self.subTest(label=label):
                self.assertEqual(self.values[label].decode_contents(), '102')
        literal = self.values['Literal']
        self.assertEqual(literal.get_text(), '<sup>2</sup> &')
        self.assertIsNone(literal.find(True))

    def test_values_keep_both_their_column_and_row_headers(self):
        self.assertEqual(set(self.values), {'Exponent', 'Formula', 'Integer', 'Small digit', 'Literal'})
        for label, value in self.values.items():
            with self.subTest(label=label):
                headers = [self.table.find('th', id=key) for key in value['headers']]
                self.assertEqual([(tag['scope'], tag.text) for tag in headers],
                                 [('col', 'Value'), ('row', label)])


class MixedLineScriptTests(TestCase):
    def test_wrapped_cell_preserves_lines_and_multi_character_exponent(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            # The lower line appears first in the PDF content stream.
            page.insert_text((50, 120), 'next line', fontsize=7)
            page.insert_text((50, 105), '10', fontsize=10)
            page.insert_text((61.12, 101.5), '-12', fontsize=7)
            data = doc.tobytes()
        with pdfplumber.open(BytesIO(data)) as source:
            plain, markup = render_cell(source.pages[0].chars)
        self.assertEqual(plain, '10-12\nnext line')
        self.assertEqual(markup, '10<sup>-12</sup>\nnext line')


class SignedUnitTests(TestCase):
    def test_touching_math_sign_and_digit_keep_their_individual_vertical_positions(self):
        for digit_y, expected in [(96, 'mm<sup>−1</sup>'), (100, 'mm<sup>−</sup>1')]:
            with self.subTest(digit_y=digit_y):
                with pymupdf.open() as doc:
                    page = doc.new_page()
                    page.insert_text((50, 100), 'mm', fontsize=10)
                    x = 50 + pymupdf.get_text_length('mm', fontsize=10)
                    page.insert_text((x, 96), '-', fontname='symb', fontsize=7)
                    ref = next(font[0] for font in page.get_fonts() if font[4] == 'symb')
                    doc.xref_set_key(ref, 'Encoding', '<< /Differences [45 /minus] >>')
                    x += pymupdf.get_text_length('-', fontname='symb', fontsize=7)
                    page.insert_text((x, digit_y), '1', fontsize=7)
                    data = doc.tobytes()
                with pdfplumber.open(BytesIO(data)) as source:
                    plain, markup = render_cell(source.pages[0].chars)
                self.assertEqual(plain, 'mm−1')
                self.assertEqual(markup, expected)
