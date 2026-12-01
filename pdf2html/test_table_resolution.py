"""Offline checks of the shared table stage at the reader and conversion boundaries."""
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from bs4 import BeautifulSoup
import pymupdf

from content_accessibility_utility_on_aws.pdf2html.api import convert_pdf_to_html
from content_accessibility_utility_on_aws.pdf2html.services.page_builder import build_html_data
from content_accessibility_utility_on_aws.table_resolution.bda_layout import apply_to_layout
from content_accessibility_utility_on_aws.table_resolution.document import resolve_document
from layout_compare import geometry_structure
from pdf_reader_extract import extract_article
from reader_view import render_reader


def fixture(values=('First', 'Second')):
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x in (40, 160, 320):
            page.draw_line((x, 100), (x, 190))
        for y in (100, 130, 160, 190):
            page.draw_line((40, y), (320, y))
        page.insert_text((40, 86), 'Table 1. Measurements')
        page.insert_text((40, 225), 'Following paragraph.')
        for i, row in enumerate([('Gene', 'Value'), ('Gene-A', values[0]), ('Gene-B', values[1])]):
            for x, text in zip((47, 167), row):
                page.insert_text((x, 120 + 30*i), text, fontname='helv' if i else 'hebo')
        return doc.tobytes()


def convert_provider_page(pdf, out, single, body):
    # Substitute the remote provider while running the real builder and reconciliation.
    def conversion(_pdf, directory, _options):
        data = {'pages': [{'representation': {'html': body}}]}
        return {**build_html_data(data, directory, single), 'result_data': data}

    module = 'content_accessibility_utility_on_aws.pdf2html.api.'
    with patch(module + 'ExtendedBDAClient') as client, patch(module + 'resolve_bda_project'):
        client.return_value.process_and_retrieve.side_effect = conversion
        convert_pdf_to_html(str(pdf), str(out), options={'single_file': single})


class TableResolutionTests(unittest.TestCase):
    def assert_headers(self, soup):
        self.assertEqual(len(soup.select('table')), 1)
        cell = next(td for td in soup.select('td') if td.get_text(strip=True) == 'Second')
        headers = [soup.find(id=k) for k in cell['headers']]
        self.assertEqual({h.get_text(strip=True) for h in headers}, {'Gene-B', 'Value'})
        self.assertEqual({h.get('scope') for h in headers}, {'row','col'})

    def test_reader_and_geometry(self):
        data = fixture()
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp)/'reader.html'
            out.write_text(extract_article(data), encoding='utf-8')
            render_reader(out, 'Example')
            soup = BeautifulSoup(out.read_text(encoding='utf-8'), 'html.parser')
            self.assert_headers(soup)
            self.assertEqual(soup.get_text().count('Following paragraph.'), 1)
        with pymupdf.open(stream=data, filetype='pdf') as doc:
            elements = geometry_structure(doc)['elements']
        table = next(e for e in elements if e['type']=='TABLE')
        self.assert_headers(BeautifulSoup(table['representation']['html'], 'html.parser'))

    def test_saved_bda_layout(self):
        with pymupdf.open(stream=fixture(), filetype='pdf') as doc:
            data = geometry_structure(doc)
            original = next(e for e in data['elements'] if e['type'] == 'TABLE')
            original['type'] = 'TEXT'
            text = BeautifulSoup(original['representation']['html'], 'html.parser').get_text(' ')
            original['representation']['html'] = '<p>' + text + '</p>'
            apply_to_layout(doc, data)
        self.assertEqual(original['type'], 'TABLE')
        self.assert_headers(BeautifulSoup(original['representation']['html'], 'html.parser'))

    def test_repeated_provider_values_keep_their_rows_in_both_output_formats(self):
        body = ('<table id="provider"><thead><tr><th scope="col" id="gene">Gene</th>'
                '<th scope="col" id="value">Value</th></tr></thead><tbody>'
                '<tr><th scope="row" id="a">Gene-A</th><td headers="value a"><p>Unknown</p></td></tr>'
                '<tr><th scope="row" id="b">Gene-B</th><td headers="value b"><p>Unknown</p></td></tr>'
                '</tbody></table><p>Following paragraph.</p>')
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / 'source.pdf'
            pdf.write_bytes(fixture(values=('Unknown', 'Unknown')))
            for single, filename in [(True, 'remediated.html'), (False, 'page-0.html')]:
                with self.subTest(filename=filename):
                    out = Path(tmp) / ('single' if single else 'pages')
                    convert_provider_page(pdf, out, single, body)
                    html = (out / 'extracted_html' / filename).read_text(encoding='utf-8')
                    soup = BeautifulSoup(html, 'html.parser')
                    cells = soup.select('table#provider tbody td')
                    self.assertEqual([cell.get_text(strip=True) for cell in cells], ['Unknown', 'Unknown'])
                    for cell, gene in zip(cells, ('Gene-A', 'Gene-B')):
                        self.assertEqual([soup.find('th', id=ref).text for ref in cell['headers']], ['Value', gene])
                    self.assertEqual(len(soup.select('table')), 1)
                    self.assertIsNone(soup.select_one('details table'))

    def test_flat_provider_paragraphs_preserve_repeated_cell_values(self):
        # Providers can send one paragraph per cell without any row or column tags.
        body = ('<p>Gene</p><p>Value</p><p>Gene-A</p><p>Unknown</p>'
                '<p>Gene-B</p><p>Unknown</p><p>Following paragraph.</p>')
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp) / 'source.pdf'
            pdf.write_bytes(fixture(values=('Unknown', 'Unknown')))
            for single, filename in [(True, 'remediated.html'), (False, 'page-0.html')]:
                with self.subTest(filename=filename):
                    out = Path(tmp) / ('single' if single else 'pages')
                    convert_provider_page(pdf, out, single, body)
                    html = (out / 'extracted_html' / filename).read_text(encoding='utf-8')
                    soup = BeautifulSoup(html, 'html.parser')
                    self.assertIsNone(soup.select_one('details'))
                    self.assertEqual(len(soup.select('table')), 1)
                    rows = soup.select('table tbody tr')
                    self.assertEqual([[r.th.text, r.td.text] for r in rows],
                                     [['Gene-A', 'Unknown'], ['Gene-B', 'Unknown']])
                    for row in rows:
                        self.assertEqual([soup.find('th', id=ref).text for ref in row.td['headers']],
                                         ['Value', row.th.text])
                    self.assertEqual([p.text for p in soup.select('p')], ['Following paragraph.'])

    def test_same_text_in_separate_table_wrappers_and_prose_survives_page_build(self):
        # Identical visible text does not make two distinct source tables interchangeable.
        def table(key):
            return (f'<div id="{key}"><table><thead><tr><th scope="col"><p>Result</p></th></tr></thead>'
                    '<tbody><tr><td><p>Unknown</p></td></tr></tbody></table></div>')

        body = '<p id="before">Unknown</p>' + table('first') + table('second') + '<p id="after">Result</p>'
        with tempfile.TemporaryDirectory() as tmp:
            data = {'pages': [{'representation': {'html': body}}]}
            output = build_html_data(data, tmp)
            soup = BeautifulSoup(Path(output['html_files'][0]).read_text(encoding='utf-8'), 'html.parser')
        self.assertEqual([(div['id'], div.td.get_text(strip=True)) for div in soup.select('div:has(> table)')],
                         [('first', 'Unknown'), ('second', 'Unknown')])
        self.assertEqual(soup.select_one('#before').text, 'Unknown')
        self.assertEqual(soup.select_one('#after').text, 'Result')

    def test_missing_provider_page_keeps_subsequent_page_numbers(self):
        value = '<table><tr><td><p>Unknown</p></td></tr></table>'
        pages = [{'representation': {'html': value}}, {}, {'representation': {'html': value}}]
        with tempfile.TemporaryDirectory() as tmp:
            files = build_html_data({'pages': pages}, tmp)['html_files']
            self.assertEqual([Path(path).name for path in files], ['page-0.html', 'page-2.html'])
            combined = build_html_data({'pages': pages}, tmp, is_single_page=True)['html_files'][0]
            soup = BeautifulSoup(Path(combined).read_text(encoding='utf-8'), 'html.parser')
            self.assertEqual([(div['id'], div.get_text(strip=True)) for div in soup.select('div.page')],
                             [('page-0', 'Unknown'), ('page-1', ''), ('page-2', 'Unknown')])

    def test_cloud_conversion_formats(self):
        with tempfile.TemporaryDirectory() as tmp:
            pdf = Path(tmp)/'source.pdf'
            pdf.write_bytes(fixture())
            for single, filename in [(True, 'remediated.html'), (False, 'page-0.html')]:
                for linked in (False, True):
                    body = ('<p>Gene Value</p><p>Gene-A First</p><p>Gene-B Second</p>'
                            if not linked else '<p><a href="#notes">Gene-A First</a></p>')
                    body += '<p id="notes">Following paragraph.</p>'
                    out = Path(tmp)/f'job-{single}-{linked}'
                    convert_provider_page(pdf, out, single, body)
                    directory = out/'extracted_html'
                    html = (directory/filename).read_text(encoding='utf-8')
                    soup = BeautifulSoup(html,'html.parser')
                    self.assert_headers(soup)
                    self.assertEqual(soup.get_text().count('Following paragraph.'),1)
                    if linked:
                        self.assertTrue(soup.select_one('details table'))
                        self.assertTrue(soup.select_one('a[href="#notes"]'))
                    else:
                        self.assertFalse(soup.select('details'))
                        self.assertEqual(soup.get_text().count('Second'),1)
                    resolve_document(pdf,directory,single_file=single)
                    self.assertEqual((directory/filename).read_text(encoding='utf-8'),html)
