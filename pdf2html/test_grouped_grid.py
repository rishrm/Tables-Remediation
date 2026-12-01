"""Require independent source alignment before subdividing a grouped table."""
from io import BytesIO
from unittest import TestCase

import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.cell_text import render_cell
from content_accessibility_utility_on_aws.table_resolution.grouped_grid import repair_grouped_columns
from content_accessibility_utility_on_aws.table_resolution.html_tables import assign_characters
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells


RECORDS = [
    ('', 'Run', 'Width', 'Height'),
    ('North', 'A1', '12', '35'),
    ('', 'A2', '3', '24'),
    ('South', 'A3', '18', '41'),
    ('', 'A4', '4', '17'),
]


def example(*, last_field_x=250, last_value='17', extra_line=False, correct=False):
    xs = [40, 100, 160, 225, 310] if correct else [40, 100, 160, 310]
    ys = [90 + 30 * n for n in range(len(RECORDS) + 1)]
    boxes = [(a, top, b, bottom) for top, bottom in zip(ys, ys[1:]) for a, b in zip(xs, xs[1:])]
    original = structure_from_cells(boxes, 'img2table')
    with pymupdf.open() as doc:
        page = doc.new_page()
        for i, record in enumerate(RECORDS):
            for col, (x, value) in enumerate(zip((45, 105, 165, 250), record)):
                if i == len(RECORDS) - 1 and col == 3:
                    x, value = last_field_x, last_value
                if value:
                    page.insert_text((x, ys[i] + 15), value, fontsize=10)
            if i == 2 and extra_line:
                page.insert_text((165, ys[i] + 26), 'continued', fontsize=8)
        data = doc.tobytes()
    with pdfplumber.open(BytesIO(data)) as pdf:
        chars = pdf.pages[0].chars
        groups = assign_characters(original, chars)
        refined = repair_grouped_columns(original, groups)
        assigned = assign_characters(refined, chars)
    return original, refined, groups, assigned


class GroupedGridTests(TestCase):
    def test_only_supported_gutter_is_added(self):
        original, refined, original_groups, assigned = example()
        self.assertEqual(original['column_count'], 3)
        self.assertEqual(refined['column_count'], 4)
        self.assertEqual(refined['y_boundaries'], original['y_boundaries'])
        self.assertEqual(refined['bbox'], original['bbox'])
        self.assertTrue(set(original['x_boundaries']).issubset(refined['x_boundaries']))
        self.assertCountEqual((id(ch) for group in original_groups.values() for ch in group),
                              (id(ch) for group in assigned.values() for ch in group))
        for row, expected in enumerate(RECORDS):
            self.assertEqual([render_cell(assigned[c['id']])[0] for c in refined['cells'] if c['row'] == row],
                             list(expected))

    def test_inconsistent_fields_or_wrapped_text_do_not_justify_a_divider(self):
        for options in ({'last_field_x': 258}, {'last_value': ''}, {'extra_line': True}):
            with self.subTest(options=options):
                original, refined, _, _ = example(**options)
                self.assertIs(refined, original)

    def test_existing_dividers_survive(self):
        original, refined, _, _ = example(correct=True)
        self.assertIs(refined, original)
