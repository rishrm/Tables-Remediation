"""Exercise label reattachment using independent value baselines in a real PDF."""
from io import BytesIO
from unittest import TestCase

import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.cell_text import render_cell
from content_accessibility_utility_on_aws.table_resolution.html_tables import assign_characters
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells
from content_accessibility_utility_on_aws.table_resolution.wrapped_rows import repair_wrapped_rows


def example(*, second_wrap=True, suffix='occupancy', value_shift=0, comma=True):
    xs = (40, 160, 260, 360)
    ys = (100, 132, 169.5, 187.5, 229.5, 250)
    boxes = [(left, top, right, bottom) for top, bottom in zip(ys, ys[1:])
             for left, right in zip(xs, xs[1:])]
    table = structure_from_cells(boxes, 'img2table')
    records = [
        (120, 'Measure', 'Group A', 'Group B'),
        (150, 'First measure', '10', '20'),
        (165, 'Carbon', '', ''),
        (180, 'concentration', '15', '25'),
        (198, 'Range', '1,' if comma else '1', '3,'),
        (210, '', '2', '4'),
        (225, 'Site' if second_wrap else '', '', ''),
        (240, suffix, '0.6', '0.9'),
    ]
    with pymupdf.open() as doc:
        page = doc.new_page()
        for y, label, first, second in records:
            for x, text in zip((45, 165, 265), (label, first, second)):
                if text:
                    shift = value_shift if y == 210 and x == 265 else 0
                    page.insert_text((x, y + shift), text, fontsize=10)
        data = doc.tobytes()
    with pdfplumber.open(BytesIO(data)) as source:
        chars = source.pages[0].chars
        groups = assign_characters(table, chars)
        repaired, lines = repair_wrapped_rows(table, groups)
        assigned = assign_characters(repaired, chars)
    return table, repaired, lines, assigned


class WrappedRowRepairTests(TestCase):
    def test_two_supported_wraps_move_only_their_label_prefixes(self):
        original, repaired, lines, assigned = example()
        changed = [i for i, (a, b) in enumerate(zip(original['y_boundaries'], repaired['y_boundaries'])) if a != b]
        self.assertEqual(changed, [2, 4])
        cells = {(cell['row'], cell['column']): cell for cell in repaired['cells']}
        self.assertEqual(set(lines), {cells[point]['id'] for point in ((2, 0), (3, 1), (3, 2), (4, 0))})
        for point, expected in [((2, 0), ['Carbon', 'concentration']), ((3, 1), ['1,', '2']),
                                ((3, 2), ['3,', '4']), ((4, 0), ['Site', 'occupancy'])]:
            cell_id = cells[point]['id']
            physical = lines[cell_id]
            self.assertEqual([render_cell(line)[0] for line in physical], expected)
            self.assertCountEqual([id(ch) for line in physical for ch in line], [id(ch) for ch in assigned[cell_id]])
        self.assertEqual(render_cell(assigned[cells[1, 0]['id']])[0], 'First measure')
        self.assertEqual(render_cell(assigned[cells[3, 0]['id']])[0], 'Range')
        self.assertEqual(original['y_boundaries'], [100, 132, 169.5, 187.5, 229.5, 250])

    def test_lone_wrap_or_independent_label_cannot_authorize_a_shift(self):
        for options in ({'second_wrap': False}, {'suffix': 'Other property'}):
            with self.subTest(options=options):
                table, repaired, lines, _ = example(**options)
                self.assertIs(repaired, table)
                self.assertFalse(lines)

    def test_misaligned_or_undelimited_values_require_review(self):
        for options in ({'comma': False}, {'value_shift': 4.5}):
            with self.subTest(options=options):
                table, repaired, lines, _ = example(**options)
                self.assertIs(repaired, table)
                self.assertFalse(lines)
