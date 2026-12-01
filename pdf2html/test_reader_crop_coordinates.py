"""Crop-aware source ownership in the two article table extractors."""
from io import BytesIO
from unittest import TestCase

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.article import (
    resolve_article_tables, tagged_article_tables,
)
from pdf_reader_extract import extract_article
from test_table_resolution import fixture
from test_tagged_table_resolution import AFTER, BEFORE, CAPTION, STATEMENTS, survey_pdf


def cropped(data, media=(0, 0, 595, 842), crop=(15, 12, 596, 810), rotation=0, unit=1):
    with pymupdf.open(stream=data, filetype='pdf') as doc:
        xref = doc[0].xref
        for name, box in [('MediaBox', media), ('CropBox', crop)]:
            doc.xref_set_key(xref, name, '[' + ' '.join(map(str, box)) + ']')
        doc.xref_set_key(xref, 'Rotate', str(rotation))
        doc.xref_set_key(xref, 'UserUnit', str(unit))
        return doc.tobytes()


def geometry_tables(data):
    with pdfplumber.open(BytesIO(data)) as src, pymupdf.open(stream=data, filetype='pdf') as doc:
        page = doc[0]
        blocks = page.get_text('dict')['blocks']
        return resolve_article_tables(src.pages[0], page, blocks, [])


class ReaderCropTests(TestCase):
    def test_translated_grid_keeps_source_rows_caption_and_surrounding_text(self):
        for media, crop in [
                ((0, 0, 595, 842), (15, 12, 596, 810)),
                ((10, 20, 605, 862), (15, 12, 606, 810)),
                ((-20, -10, 575, 832), (15, 12, 596, 810))]:
            with self.subTest(media=media):
                data = cropped(fixture(), media, crop)
                recovered, findings = geometry_tables(data)
                self.assertEqual(len(recovered), 1)
                self.assertEqual(findings[0]['bbox'], [25, 68, 305, 158])
                table = BeautifulSoup(recovered[0]['html'], 'html.parser').table
                self.assertEqual(table.caption.text, 'Table 1. Measurements')
                self.assertEqual([[c.text for c in r.find_all(['th', 'td'])] for r in table.select('tr')],
                                 [['Gene', 'Value'], ['Gene-A', 'First'], ['Gene-B', 'Second']])
                article = BeautifulSoup(extract_article(data), 'html.parser')
                self.assertEqual(len(article.select('table[data-local-table="resolved"]')), 1)
                for text in ('Gene-A', 'Second', 'Table 1. Measurements', 'Following paragraph.'):
                    self.assertEqual(article.get_text(' ', strip=True).count(text), 1)

    def test_cropped_tagged_survey_keeps_cells_caption_and_neighbors(self):
        data = cropped(survey_pdf(caption_in_table=True))
        article = BeautifulSoup(extract_article(data), 'html.parser')
        table = article.select_one('table[data-local-table="tagged"]')
        self.assertIsNotNone(table)
        self.assertEqual(table.caption.text, CAPTION)
        for index, row in enumerate(table.select('tbody tr')):
            self.assertEqual((row.th.text, row.td.text), (f'Q{index+1}', STATEMENTS[index]))
            self.assertEqual(row.td['headers'], [row.th['id']])
        for text in (BEFORE, AFTER, CAPTION, *STATEMENTS):
            self.assertEqual(article.get_text(' ', strip=True).count(text), 1)

    def test_reader_coordinates_are_used_for_link_and_image_overlap(self):
        for decoration in ('link', 'image'):
            with self.subTest(decoration=decoration):
                with pymupdf.open(stream=fixture(), filetype='pdf') as doc:
                    page = doc[0]
                    # This mark lies above the untranslated box after cropping.
                    rect = pymupdf.Rect(80, 106, 90, 111)
                    if decoration == 'link':
                        page.insert_link({'kind': pymupdf.LINK_URI, 'from': rect,
                                          'uri': 'https://example.org/table'})
                    else:
                        pix = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 3, 2), False)
                        pix.clear_with(40)
                        page.insert_image(rect, pixmap=pix)
                    data = cropped(doc.tobytes())
                recovered, _ = geometry_tables(data)
                self.assertFalse(recovered)

    def test_clipped_table_or_unverified_transform_cannot_claim_source_lines(self):
        for options in [dict(crop=(100, 12, 595, 810)), dict(rotation=90), dict(unit=2)]:
            with self.subTest(options=options):
                self.assertEqual(geometry_tables(cropped(fixture(), **options))[0], [])
                data = cropped(survey_pdf(), **options)
                with pdfplumber.open(BytesIO(data)) as src, pymupdf.open(stream=data, filetype='pdf') as doc:
                    page = doc[0]
                    blocks = page.get_text('dict')['blocks']
                    self.assertEqual(tagged_article_tables(src.pages[0], page, blocks)[0], [])
