"""Only independently verified decorative rule images may be omitted from the article."""
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.article import resolve_article_tables
from pdf_reader_extract import extract_article
from test_reader_printed_rules import candidate, fixture


class ReaderRuleImageTests(TestCase):
    def test_separate_figure_survives_with_or_without_a_structured_table(self):
        for wrapped in (False, True):
            with self.subTest(wrapped=wrapped):
                with pymupdf.open(stream=fixture(wrapped=wrapped), filetype='pdf') as doc:
                    page = doc[0]
                    image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 10, 8), False)
                    image.clear_with(55)
                    page.insert_image(pymupdf.Rect(45, 220, 145, 300), pixmap=image)
                    data = doc.tobytes()
                with patch('content_accessibility_utility_on_aws.table_resolution.article.detect_page',
                           return_value={'tables': [candidate()]}):
                    soup = BeautifulSoup(extract_article(data), 'html.parser')
                self.assertEqual(len(soup.select('img')), 1)
                self.assertEqual(soup.img['width'], '133')
                self.assertEqual(bool(soup.select_one('table[data-local-table="resolved"]')), not wrapped)
                self.assertEqual(soup.get_text().count('Source footnote.'), 1)

    def test_caption_link_or_picture_prevents_consuming_the_caption(self):
        for kind in ('link', 'image'):
            with self.subTest(kind=kind):
                with pymupdf.open(stream=fixture(), filetype='pdf') as doc:
                    page = doc[0]
                    box = pymupdf.Rect(48, 80, 53, 82)
                    if kind == 'link':
                        page.insert_link({'kind': pymupdf.LINK_URI, 'from': box, 'uri': 'https://example.org'})
                    else:
                        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 2, 3), False)
                        pix.clear_with(55)
                        page.insert_image(box, pixmap=pix, keep_proportion=False)
                    data = doc.tobytes()
                with pdfplumber.open(BytesIO(data)) as src, pymupdf.open(stream=data, filetype='pdf') as doc, \
                        patch('content_accessibility_utility_on_aws.table_resolution.article.detect_page',
                              return_value={'tables': [candidate()]}):
                    view = doc[0]
                    decorative = set()
                    restored, _ = resolve_article_tables(src.pages[0], view, view.get_text('dict')['blocks'],
                                                         [], decorative_block_ids=decorative)
                self.assertFalse(restored)
                self.assertFalse(decorative)
