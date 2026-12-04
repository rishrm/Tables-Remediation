"""Check the relationship between printed comparison tiers and individual records."""
from html import escape
from types import SimpleNamespace
from unittest import TestCase

from bs4 import BeautifulSoup

from content_accessibility_utility_on_aws.table_resolution.document import insert_tables
from content_accessibility_utility_on_aws.table_resolution.multipart_headers import render_multipart_table


def example(layout, records, footer=None):
    cells, values, chars = [], {}, {}
    for row, fields in enumerate(records):
        col = 0
        for label, span, indent in fields:
            key = f'r{row}c{col}'
            cells.append(dict(id=key, row=row, column=col, row_span=1, column_span=span))
            values[key] = label, escape(label)
            chars[key] = [dict(text=ch, size=10, x0=indent + 5*i, x1=indent + 5*(i+1))
                          for i, ch in enumerate(label)]
            col += span
    table = dict(id='sample', row_count=len(records), column_count=col, cells=cells,
                 multipart_layout=layout, multipart_footer_row=footer)
    evidence = SimpleNamespace(overlaps_artwork=False, caption='Table 3(a) ' + records[0][0][0], caption_html=None)
    return table, values, chars, evidence


def record(*text):
    return [(field, 1, 0) for field in text]


def model_fixture():
    return example('models', [
        [('Calibration', 1, 0), ('Quartz', 2, 0), ('Pyrite', 2, 0)],
        record('Model', 'A', 'B', 'A', 'B'),
        [('Measurements', 5, 0)],
        record('Alpha: X', '9', '3', '8', '5'),
        [('weighted X', 1, 35), *record('6', '7', '6', '2')],
        record('Bravo: X', '4', '1', '7', '1'),
        [('weighted X', 1, 35), *record('', '1', '3', '')],
        record('Independent readings', '10', '15', '10', '9'),
        [('Shared conditions', 5, 0)],
        [('Instrument', 1, 0), ('Photodiode', 4, 0)],
    ], footer=8)


def header_cells(soup, cell):
    return [soup.find('th', id=key) for key in cell.get('headers', [])]


class MultipartHeaderTests(TestCase):
    def test_flat_comparison_links_each_value_to_its_specimen_and_parameter(self):
        args = example('comparison', [
            [('Physical properties', 3, 0)], record('Sample', 'Quartz', 'Pyrite'),
            record('Density', '2.65', '5.01'), record('Appearance', 'Clear', 'Opaque'),
        ])
        soup = BeautifulSoup(render_multipart_table(*args), 'html.parser')
        self.assertEqual([t['span'] for t in soup.select('colgroup')], ['3'])
        self.assertEqual(soup.select_one('thead th').get('scope'), 'colgroup')
        value = next(cell for cell in soup.select('td') if cell.text == '5.01')
        self.assertEqual([h.text for h in header_cells(soup, value)], ['Physical properties', 'Pyrite', 'Density'])

    def test_model_ids_repeated_labels_common_values_and_indentation(self):
        args = model_fixture()
        soup = BeautifulSoup(render_multipart_table(*args), 'html.parser')
        self.assertEqual([t['span'] for t in soup.select('colgroup')], ['1', '2', '2'])
        ids = [t['id'] for t in soup.select('[id]')]
        self.assertEqual(len(ids), len(set(ids)))
        upper, lower = [r.find_all('th', recursive=False) for r in soup.select('thead tr')]
        self.assertEqual([h.get('scope') for h in upper], ['col','colgroup','colgroup'])
        self.assertEqual(header_cells(soup, lower[-1]), [upper[-1], lower[0]])
        self.assertEqual([len(body.find_all('tr', recursive=False)) for body in soup.select('tbody')], [5,1,2])
        rows = soup.select('tbody tr')
        for i, prefix in [(2,'Alpha'), (4,'Bravo')]:
            label = rows[i].th
            self.assertEqual(label.text, 'weighted X')
            self.assertEqual(label['aria-label'], prefix + ': weighted X')
            for col, cell in enumerate(rows[i].select('td'), 1):
                self.assertEqual(header_cells(soup, cell),
                                 [upper[1 if col <= 2 else 2], lower[col], rows[0].th, label])
        self.assertEqual([c.text for c in rows[4].select('td')], ['', '1', '3', ''])
        self.assertNotIn(rows[0].th, header_cells(soup, rows[5].td))
        common = rows[-1].td
        self.assertEqual((common['colspan'], common.text), ('4','Photodiode'))
        self.assertEqual(header_cells(soup, common), [rows[-2].th, rows[-1].th])

    def test_matching_respects_column_group_coverage_and_row_qualifiers(self):
        fragment = render_multipart_table(*model_fixture())
        for missing in ('none', 'qualifier', 'group'):
            with self.subTest(missing=missing):
                provider = BeautifulSoup('<body>' + fragment + '</body>', 'html.parser')
                if missing == 'qualifier':
                    del provider.select_one('th[aria-label]')['aria-label']
                elif missing == 'group':
                    column_groups = provider.table.select('colgroup')
                    column_groups[1]['span'] = '4'
                    column_groups[2].decompose()
                insert_tables(provider.body, [fragment], provider)
                self.assertEqual(len(provider.select('details table')), int(missing != 'none'))

    def test_unconfirmed_headers_and_common_footer_require_review(self):
        args = example('comparison', [
            [('Sample results', 3, 0)], record('Material', 'Quartz', 'Pyrite'),
            record('Density', '2.65', '5.01'), record('Appearance', 'Clear', 'Opaque'),
        ])
        args[-1].caption = 'Table 3(a) Other observations'
        with self.assertRaisesRegex(ValueError, 'caption and column descriptor'):
            render_multipart_table(*args)
        args = model_fixture()
        footer_key = args[0]['cells'][-3]['id']
        args[1][footer_key] = 'Only the first model', 'Only the first model'
        with self.assertRaisesRegex(ValueError, 'shared'):
            render_multipart_table(*args)

    def test_ambiguous_subordinate_columns_and_qualifiers_require_review(self):
        args = model_fixture()
        table, values, groups, printed = args
        original = dict(values)
        values['r1c4'] = 'C', 'C'
        with self.assertRaisesRegex(ValueError, 'model headings'):
            render_multipart_table(*args)
        values.update(original)
        values['r5c0'] = 'Bravo: Z', 'Bravo: Z'
        with self.assertRaisesRegex(ValueError, 'qualifiers'):
            render_multipart_table(*args)
