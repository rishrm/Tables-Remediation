"""Evidence checks used only after the caption and three horizontal rules are verified."""
from io import BytesIO
from unittest import TestCase

import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.cell_text import render_cell
from content_accessibility_utility_on_aws.table_resolution.header_policy import (
    inferred_header_rows, validate_printed_header,
)
from content_accessibility_utility_on_aws.table_resolution.html_tables import assign_characters
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells


def read_grid(rows):
    boxes = []
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, row in enumerate(rows):
            for j, value in enumerate(row):
                left, top = 45 + j * 130, 100 + i * 36
                boxes.append((left, top, left + 130, top + 36))
                runs = [(0, 0, value, 10)] if isinstance(value, str) else value
                for x, y, text, size in runs:
                    page.insert_text((left + 4 + x, top + 14 + y), text, fontsize=size)
        data = doc.tobytes()
    with pdfplumber.open(BytesIO(data)) as source:
        grid = structure_from_cells(boxes, 'img2table')
        groups = assign_characters(grid, source.pages[0].chars)
        values = {key: render_cell(chars)[0] for key, chars in groups.items()}
        return grid, grid['cells'], values, groups


class PrintedHeaderTests(TestCase):
    def test_regular_font_labels_and_attached_footnote(self):
        word = 'Analysis method'
        suffix_x = pymupdf.get_text_length(word, fontsize=10)
        noted_label = [(0, 0, word, 10), (suffix_x, -3.5, 'a', 7)]
        args = read_grid([('Name', noted_label), ('A', 'Microscopy'), ('B', '')])
        self.assertEqual(inferred_header_rows(*args[1:]), 0)
        self.assertEqual(validate_printed_header(*args), 1)

    def test_two_independent_text_lines_in_one_cell_abstain(self):
        rows = [('Name', 'Result'), ('A', [(0, 0, 'First', 10), (0, 13, 'Second', 10)])]
        with self.assertRaisesRegex(ValueError, 'multiple text lines'):
            validate_printed_header(*read_grid(rows))

    def test_separate_fields_in_one_cell_abstain(self):
        rows = [('Name', 'Result'), ('A', [(0, 0, 'First', 10), (64, 0, 'Second', 10)])]
        with self.assertRaisesRegex(ValueError, 'separated fields'):
            validate_printed_header(*read_grid(rows))

    def test_empty_numeric_and_record_like_header_labels_abstain(self):
        for headers in [('Name', ''), ('2026', 'Value'), ('Gene-C', 'High expression')]:
            with self.subTest(headers=headers), self.assertRaises(ValueError):
                validate_printed_header(*read_grid([headers, ('A', '12')]))
