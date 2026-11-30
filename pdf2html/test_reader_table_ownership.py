import unittest
from types import SimpleNamespace

from bs4 import BeautifulSoup
from reader_tables import extract_tables


def make_line(text, bbox, font='Helvetica'):
    return {'bbox': bbox, 'spans': [{'text': text, 'font': font}]}


def render_line(line):
    return ''.join(span['text'] for span in line['spans'])


class LegacyTableOwnershipTests(unittest.TestCase):
    def setUp(self):
        self.table = SimpleNamespace(
            bbox=(0, 10, 100, 40), col_count=2,
            rows=[SimpleNamespace(cells=[(0, y, 50, y + 10), (50, y, 100, y + 10)])
                  for y in (10, 20, 30)],
        )
        self.caption = make_line('Table 1. Measurements', (2, 0, 95, 8))
        self.cells = [
            make_line('Gene', (3, 12, 32, 18), 'Helvetica-Bold'),
            make_line('Value', (54, 12, 85, 18), 'Helvetica-Bold'),
            make_line('Sample A', (3, 21, 40, 24)),
            make_line('continued', (3, 25, 39, 28)),
            make_line('12', (54, 21, 67, 28)),
            make_line('Sample B', (3, 31, 40, 38)),
        ]
        self.footer = make_line('Outside the table', (2, 48, 96, 56))

    def extract(self, extra=(), tables=None, reserved_lines=()):
        if tables is None:
            tables = [self.table]
        page = SimpleNamespace(find_tables=lambda: SimpleNamespace(tables=tables),
                               get_drawings=lambda: [])
        lines = [self.caption, *self.cells, *extra, self.footer]
        blocks = [{'bbox': line['bbox'], 'lines': [line]} for line in lines]
        return extract_tables(page, blocks, render_line, reserved_lines=reserved_lines)

    def test_accepted_grid_consumes_only_rendered_lines(self):
        outside = make_line('outside marker', (-0.9, 23, -0.1, 26))
        replacements, _ = self.extract([outside])
        self.assertEqual(len(replacements), 1)
        result = replacements[0]
        self.assertEqual(result['consumed'], {id(line) for line in [self.caption, *self.cells]})
        table = BeautifulSoup(result['table_html'], 'html.parser').table
        self.assertEqual(table.caption.text, 'Table 1. Measurements')
        self.assertEqual([cell.text for cell in table.select('th')], ['Gene', 'Value'])
        self.assertEqual([cell.text for cell in table.select('td')],
                         ['Sample A continued', '12', 'Sample B', ''])

    def test_crossing_dividers_and_margins_leave_source_available(self):
        for bbox in [(42, 21, 65, 28), (10, 27, 25, 34), (-3, 21, 8, 28)]:
            with self.subTest(bbox=bbox):
                marker = make_line('source marker', bbox)
                replacements, entries = self.extract([marker])
                self.assertEqual(replacements, [])
                self.assertEqual(entries[0]['status'], 'needs_review')
                self.assertEqual(entries[-1].get('caption'), 'Table 1. Measurements')

    def test_a_glyph_within_tolerance_of_two_cells_is_not_rendered_twice(self):
        for bbox in [(49.6, 21, 50.4, 27), (10, 29.5, 25, 30.5)]:
            with self.subTest(bbox=bbox):
                replacements, entries = self.extract([make_line('.', bbox)])
                self.assertEqual(replacements, [])
                self.assertIn('exactly one detected cell', entries[0]['reason'])

    def test_duplicate_candidate_cannot_reuse_cell_or_caption_text(self):
        replacements, entries = self.extract(tables=[self.table, self.table])
        self.assertEqual(len(replacements), 1)
        self.assertEqual(replacements[0]['consumed'], {id(line) for line in [self.caption, *self.cells]})
        self.assertEqual([entry['status'] for entry in entries], ['structured_needs_review', 'needs_review'])

    def test_previously_claimed_body_line_prevents_fallback_replacement(self):
        replacements, entries = self.extract(reserved_lines={id(self.cells[-1])})
        self.assertEqual(replacements, [])
        self.assertIn('same source text', entries[0]['reason'])

    def test_previously_claimed_caption_stays_with_its_original_table(self):
        replacements, entries = self.extract(reserved_lines={id(self.caption)})
        self.assertEqual(len(replacements), 1)
        self.assertNotIn('<caption>', replacements[0]['table_html'])
        self.assertEqual(replacements[0]['consumed'], {id(line) for line in self.cells})
        self.assertEqual([entry['status'] for entry in entries], ['structured_needs_review'])


if __name__ == '__main__':
    unittest.main()
