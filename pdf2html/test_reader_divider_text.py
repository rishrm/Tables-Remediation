"""Exercise ambiguous cell dividers through the public upload route."""
from io import BytesIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pymupdf

import reader_local


def sample_pdf(word_x):
    with pymupdf.open() as doc:
        page = doc.new_page()
        for x in (45, 160, 305):
            page.draw_line((x, 100), (x, 190))
        for y in (100, 130, 160, 190):
            page.draw_line((45, y), (305, y))
        page.insert_text((45, 85), 'Table 1. Measurements', fontsize=10)
        fields = [
            (53, 121, 'Gene', 'hebo'), (170, 121, 'Value', 'hebo'),
            (53, 149, 'Gene-A', 'helv'), (word_x, 149, 'CROSSING', 'helv'),
            (53, 181, 'Gene-B', 'helv'), (170, 181, 'Second', 'helv'),
        ]
        for x, y, text, font in fields:
            page.insert_text((x, y), text, fontsize=10, fontname=font)
        page.insert_text((45, 215), 'After table.', fontsize=10)
        return doc.tobytes()


class DividerTextTests(TestCase):
    def preview(self, x):
        with TemporaryDirectory() as folder, patch.object(reader_local, 'RUNS', Path(folder)):
            response = reader_local.app.test_client().post('/preview', data={
                'document': (BytesIO(sample_pdf(x)), 'measurement.pdf'),
                'title': 'Measurement sheet',
            }, follow_redirects=True)
            try:
                self.assertEqual(response.status_code, 200)
                return BeautifulSoup(response.data, 'html.parser').select_one('article')
            finally:
                response.close()

    def test_word_crossing_column_boundary_stays_in_source_once(self):
        for x in (153, 155):
            with self.subTest(x=x):
                article = self.preview(x)
                self.assertIsNone(article.table)
                text = article.get_text(' ', strip=True)
                for token in ('CROSSING', 'Gene-A', 'Gene-B', 'Second', 'After table.', 'Table 1. Measurements'):
                    self.assertEqual(text.count(token), 1, token)
                self.assertIsNotNone(article.select_one('.table-review-notice'))

    def test_unambiguous_word_stays_in_its_own_cell_once(self):
        article = self.preview(170)
        table = article.table
        row = table.tbody.tr
        self.assertEqual([cell.get_text(strip=True) for cell in row.select('th,td')], ['Gene-A', 'CROSSING'])
        self.assertEqual([table.find('th', id=key).text for key in row.td['headers']], ['Value', 'Gene-A'])
        self.assertEqual(article.get_text().count('CROSSING'), 1)
        self.assertEqual(article.get_text().count('Table 1. Measurements'), 1)
