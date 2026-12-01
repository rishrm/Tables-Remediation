"""Regression checks for matching provider HTML against the PDF's detected table."""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from bs4 import BeautifulSoup
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.document import insert_tables
from test_table_resolution import convert_provider_page, fixture


EXPECTED_ROWS = [['Gene', 'Value'], ['Gene-A', 'First'], ['Gene-B', 'Second']]


def cell_rows(table):
    return [[cell.get_text(' ', strip=True) for cell in row.find_all(['td', 'th'], recursive=False)]
            for row in table.find_all('tr')]


class DocumentMatchingTests(TestCase):
    def convert(self, body, single, source=None):
        with TemporaryDirectory() as tmp:
            pdf = Path(tmp) / 'source.pdf'
            pdf.write_bytes(fixture() if source is None else source)
            job = Path(tmp) / 'job'
            convert_provider_page(pdf, job, single, body)
            filename = 'remediated.html' if single else 'page-0.html'
            return BeautifulSoup((job / 'extracted_html' / filename).read_bytes(), 'html.parser')

    def assert_reconstruction(self, soup):
        table = soup.select_one('details table')
        self.assertIsNotNone(table)
        self.assertEqual(cell_rows(table), EXPECTED_ROWS)
        for row in table.select('tbody tr'):
            headers = [table.find('th', id=ref).text for ref in row.td['headers']]
            self.assertEqual(headers, ['Value', row.th.text])

    def test_rowgroup_header_must_cover_the_same_body_rows(self):
        first = '<tr><th scope="rowgroup">North</th><td>6</td></tr><tr><td></td><td>4</td></tr>'
        second = '<tr><th scope="rowgroup">South</th><td>5</td></tr><tr><td></td><td>8</td></tr>'
        grouped = f'<tbody>{first}</tbody><tbody>{second}</tbody>'
        caption = '<caption>Table 1. Counts</caption>'
        local = f'<div><table>{caption}{grouped}</table></div>'
        for provider, expected in [(grouped, 1), (f'<tbody>{first}{second}</tbody>', 2)]:
            with self.subTest(expected_tables=expected):
                soup = BeautifulSoup(f'<body><table>{caption}{provider}</table></body>', 'html.parser')
                insert_tables(soup.body, [local], soup)
                self.assertEqual(len(soup.select('table')), expected)
                if expected == 2:
                    self.assertEqual(len(soup.select('details table > tbody')), 2)

    def test_different_rows_or_column_spans_keep_reconstructed_grid_available(self):
        alternate_rows = ('<tr><th scope="col">Gene</th><th scope="col">Value</th><th scope="col">Gene-A</th></tr>'
                          '<tr><td>First</td><td>Gene-B</td><td>Second</td></tr>')
        alternate_spans = ('<tr><th scope="col">Gene</th><th colspan="2" scope="col">Value</th></tr>'
                           '<tr><th scope="row">Gene-A</th><td colspan="2">First</td></tr>'
                           '<tr><th scope="row">Gene-B</th><td colspan="2">Second</td></tr>')
        for layout in (alternate_rows, alternate_spans):
            body = f'<table id="provider">{layout}</table>'
            for single in (True, False):
                with self.subTest(layout=layout, single=single):
                    soup = self.convert(body, single)
                    provider = soup.select_one('table#provider')
                    self.assertEqual(provider, BeautifulSoup(body, 'html.parser').table)
                    self.assertEqual(len(soup.select('table')), 2)
                    self.assert_reconstruction(soup)

    def test_one_provider_table_cannot_account_for_two_source_tables(self):
        with pymupdf.open(stream=fixture(), filetype='pdf') as doc:
            page = doc[0]
            for x in (40, 160, 320):
                page.draw_line((x, 300), (x, 390))
            for y in (300, 330, 360, 390):
                page.draw_line((40, y), (320, y))
            page.insert_text((40, 286), 'Table 2. Measurements')
            for index, row in enumerate(EXPECTED_ROWS):
                for x, text in zip((47, 167), row):
                    page.insert_text((x, 320 + 30 * index), text,
                                     fontname='helv' if index else 'hebo')
            source = doc.tobytes()
        provider = ('<table id="provider"><caption>Table 1. Measurements</caption><thead><tr>'
                    '<th scope="col">Gene</th><th scope="col">Value</th></tr></thead><tbody>'
                    '<tr><th scope="row">Gene-A</th><td>First</td></tr>'
                    '<tr><th scope="row">Gene-B</th><td>Second</td></tr></tbody></table>')
        for supplied, missing in ((1, 2), (2, 1)):
            body = provider.replace('Table 1.', f'Table {supplied}.')
            for single in (True, False):
                with self.subTest(supplied=supplied, single=single):
                    soup = self.convert(body, single, source)
                    self.assertEqual(len(soup.select('table')), 2)
                    self.assertEqual(soup.select_one('#provider caption').text, f'Table {supplied}. Measurements')
                    self.assert_reconstruction(soup)
                    self.assertEqual(soup.select_one('details caption').text, f'Table {missing}. Measurements')

    def test_conflicting_provider_table_cannot_claim_neighboring_paragraphs(self):
        grid = ('<table id="provider"><tr><th>Gene</th><th>Value</th><th>Gene-A</th></tr>'
                '<tr><td>First</td><td>Gene-B</td><td>Second</td></tr></table>')
        paragraphs = ['Gene Value', 'Gene-A First', 'Gene-B Second']
        body = grid + ''.join(f'<p>{text}</p>' for text in paragraphs)
        for single in (True, False):
            with self.subTest(single=single):
                soup = self.convert(body, single)
                self.assertEqual([p.text for p in soup.select('p')], paragraphs)
                self.assertEqual(soup.select_one('table#provider'), BeautifulSoup(grid, 'html.parser').table)
                self.assert_reconstruction(soup)

    def test_unrelated_prose_survives_even_when_all_words_match(self):
        for paragraph in ('Gene Gene-A Second Value Gene-B First', 'Gene Value Gene-A First Gene-B Second'):
            for single in (True, False):
                with self.subTest(paragraph=paragraph, single=single):
                    soup = self.convert(f'<p>{paragraph}</p>', single)
                    self.assertEqual([p.text for p in soup.select('p')], [paragraph])
                    self.assert_reconstruction(soup)

    def test_row_aligned_prose_printed_elsewhere_on_the_pdf_page_survives(self):
        paragraphs = ['Gene Value', 'Gene-A First', 'Gene-B Second']
        with pymupdf.open(stream=fixture(), filetype='pdf') as doc:
            for index, text in enumerate(paragraphs):
                doc[0].insert_text((40, 270 + 20 * index), text)
            source = doc.tobytes()
        # The provider omitted the table but kept these identically worded lines of prose.
        body = ''.join(f'<p>{text}</p>' for text in paragraphs)
        for single in (True, False):
            with self.subTest(single=single):
                soup = self.convert(body, single, source)
                self.assertEqual([p.text for p in soup.select('p')], paragraphs)
                self.assert_reconstruction(soup)

    def test_one_cell_repeated_in_prose_cannot_be_consumed_by_an_incomplete_table(self):
        with pymupdf.open(stream=fixture(), filetype='pdf') as doc:
            doc[0].insert_text((40, 270), 'Second')
            source = doc.tobytes()
        # The last table cell was omitted; the following paragraph says the same thing.
        texts = [value for row in EXPECTED_ROWS for value in row]
        body = ''.join(f'<p>{text}</p>' for text in texts)
        for single in (True, False):
            with self.subTest(single=single):
                soup = self.convert(body, single, source)
                self.assertEqual([p.text for p in soup.select('p')], texts)
                self.assert_reconstruction(soup)

    def test_paragraph_boundaries_and_protected_contexts_are_preserved(self):
        cases = (
            '<p>Gene Value Gene-A</p><p>First Gene-B Second</p>',
            '<figure><p>Gene Value</p><p>Gene-A First</p><p>Gene-B Second</p></figure>',
            '<p>Gene Value</p><p>Gene-A <a href="#notes">First</a></p><p>Gene-B Second</p>',
        )
        for body in cases:
            with self.subTest(body=body):
                soup = self.convert(body, True)
                source_paragraphs = BeautifulSoup(body, 'html.parser').find_all('p')
                self.assertEqual(soup.find_all('p'), source_paragraphs)
                self.assert_reconstruction(soup)

    def test_two_matching_runs_preserve_both_source_passages(self):
        rows = ['Gene Value', 'Gene-A First', 'Gene-B Second']
        run = ''.join(f'<p>{text}</p>' for text in rows)
        for single in (True, False):
            with self.subTest(single=single):
                soup = self.convert(run + '<hr>' + run, single)
                self.assertEqual([p.text for p in soup.select('p')], rows * 2)
                self.assert_reconstruction(soup)

    def test_only_the_unique_row_aligned_run_is_replaced(self):
        prose = 'Gene Value Gene-A First Gene-B Second'
        rows = '<p>Gene Value</p><p>Gene-A First</p><p>Gene-B Second</p>'
        for single in (True, False):
            with self.subTest(single=single):
                soup = self.convert(f'<p>{prose}</p><hr>{rows}', single)
                self.assertEqual([p.text for p in soup.select('p')], [prose])
                self.assertIsNone(soup.select_one('details'))
                self.assertEqual(cell_rows(soup.table), EXPECTED_ROWS)
