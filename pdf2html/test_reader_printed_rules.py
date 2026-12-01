"""Check a captioned grid against independent horizontal image rules in a real PDF."""
from io import BytesIO
from unittest import TestCase
from unittest.mock import patch

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.article import resolve_article_tables
from content_accessibility_utility_on_aws.table_resolution.printed_rules import align_printed_grid, printed_header
from content_accessibility_utility_on_aws.table_resolution.reader import resolve_page
from content_accessibility_utility_on_aws.table_resolution.table_structure import structure_from_cells
from test_reader_wrapped_comparison import comparison_pdf


def fixture(*, levels=(100, 120, 160), caption='Table 1', picture=False, wrapped=False, title='Sample measurements'):
    with pymupdf.open() as doc:
        page = doc.new_page()
        pixel = pymupdf.Pixmap(pymupdf.csGRAY, pymupdf.IRect(0, 0, 1, 1), False)
        pixel.clear_with(0)
        xref = 0
        for y in levels:
            box = pymupdf.Rect(45, y, 265, y + .5)
            if xref:
                page.insert_image(box, xref=xref, keep_proportion=False)
            else:
                xref = page.insert_image(box, pixmap=pixel, keep_proportion=False)
                doc.xref_set_key(xref, 'ImageMask', 'true')
                doc.xref_set_key(xref, 'BitsPerComponent', '1')
                doc.xref_set_key(xref, 'ColorSpace', 'null')
                doc.update_stream(xref, bytes([0]))
        page.insert_text((45, 82), caption, fontsize=9)
        page.insert_text((45, 95), title, fontsize=9)
        for i, row in enumerate([('Name', 'Value'), ('A', 'First'), ('B', 'Second')]):
            for x, text in zip((50, 163), row):
                page.insert_text((x, 115 + 20 * i), text, fontsize=9)
        if picture:
            image = pymupdf.Pixmap(pymupdf.csRGB, pymupdf.IRect(0, 0, 12, 8), False)
            image.clear_with(55)
            page.insert_image(pymupdf.Rect(200, 127, 225, 137), pixmap=image)
        if wrapped:
            page.insert_text((51, 127), 'Extra', fontsize=8)
        page.insert_text((45, 169), 'Source footnote.', fontsize=8)
        return doc.tobytes()


def candidate():
    cells = [(x, y, right, y + 20) for y in (100, 120, 140)
             for x, right in ((45, 155), (155, 265))]
    table = structure_from_cells(cells, 'img2table')
    table['id'] = 'synthetic'
    return table


class PrintedRuleReaderTests(TestCase):
    def test_same_captioned_grid_through_reader_and_table_export(self):
        data = fixture()
        table = candidate()
        with pdfplumber.open(BytesIO(data)) as source, pymupdf.open(stream=data, filetype='pdf') as doc:
            pdf_page, view = source.pages[0], doc[0]
            blocks = view.get_text('dict')['blocks']
            self.assertEqual(printed_header(pdf_page, table).caption, 'Table 1 Sample measurements')
            with patch('content_accessibility_utility_on_aws.table_resolution.article.detect_page',
                       return_value={'tables': [table]}):
                restored, _ = resolve_article_tables(pdf_page, view, blocks, [])
            with patch('content_accessibility_utility_on_aws.table_resolution.reader.detect_page',
                       return_value={'tables': [table]}):
                exported = resolve_page(pdf_page)
            self.assertEqual(len(restored), 1)
            self.assertEqual(len(exported.tables), 1)
            for html in (restored[0]['html'], exported.tables[0]):
                tag = BeautifulSoup(html, 'html.parser').table
                self.assertEqual(tag.caption.text, 'Table 1 Sample measurements')
                self.assertEqual([h.text for h in tag.select('thead th')], ['Name', 'Value'])
                cell = tag.tbody.tr.td
                self.assertEqual([tag.find(id=ref).text for ref in cell['headers']], ['Value', 'A'])
            footnote = next(line for block in blocks for line in block.get('lines', [])
                            if line['spans'][0]['text'] == 'Source footnote.')
            self.assertNotIn(id(footnote), restored[0]['consumed'])

    def test_caption_expands_one_ligature_exactly_once(self):
        with pymupdf.open(stream=fixture(title=''), filetype='pdf') as doc:
            page = doc[0]
            font = page.insert_font(fontname='tiro')
            doc.xref_set_key(font, 'Encoding', '<< /BaseEncoding /WinAnsiEncoding /Differences [65 /fi] >>')
            page.insert_text((45, 95), 'Sample reAnement', fontname='tiro', fontsize=9)
            data = doc.tobytes()
        with pdfplumber.open(BytesIO(data)) as source:
            header = printed_header(source.pages[0], candidate())
            self.assertEqual(header.caption, 'Table 1 Sample refinement')
            self.assertEqual(header.caption_html, header.caption)

    def test_caption_and_all_three_matching_rules_are_required(self):
        table = candidate()
        for options in ({'levels': (100, 160)}, {'levels': (100, 124, 160)},
                        {'levels': (100, 120, 140, 160)}, {'caption': 'Figure 1'}):
            with self.subTest(options=options), pdfplumber.open(BytesIO(fixture(**options))) as source:
                self.assertIsNone(printed_header(source.pages[0], table))

    def test_ink_bounds_expand_only_to_a_nearby_captioned_rule_frame(self):
        xs = (43, 160, 260, 355)
        for title, y0, expect_match in [('Table 1. Materials', 104, True),
                                        ('Figure 1. Materials', 104, False),
                                        ('Table 1. Materials', 115, False)]:
            with self.subTest(title=title, y0=y0):
                data, _ = comparison_pdf(title)
                ys = (y0, 134, 169.5, 187.5, 217, 237)
                boxes = [(a, top, b, bottom) for top, bottom in zip(ys, ys[1:])
                         for a, b in zip(xs, xs[1:])]
                detected = structure_from_cells(boxes, 'img2table')
                with pdfplumber.open(BytesIO(data)) as source:
                    corrected, header = align_printed_grid(source.pages[0], detected)
                self.assertEqual(header is not None, expect_match)
                self.assertEqual(detected['bbox'], [43, y0, 355, 237])
                if expect_match:
                    self.assertEqual(corrected['x_boundaries'], [40, 160, 260, 360])
                    self.assertEqual(corrected['y_boundaries'], [100.25, 132.25, 169.5, 187.5, 217, 239.25])
                    self.assertEqual(corrected['cells'][0]['bbox'], [40, 100.25, 160, 132.25])
                else:
                    self.assertIs(corrected, detected)

    def test_picture_or_multiple_lines_in_one_cell_stops_replacement(self):
        for options in ({'picture': True}, {'wrapped': True}):
            data = fixture(**options)
            with self.subTest(options=options), pdfplumber.open(BytesIO(data)) as src, \
                    pymupdf.open(stream=data, filetype='pdf') as doc, patch(
                        'content_accessibility_utility_on_aws.table_resolution.article.detect_page',
                        return_value={'tables': [candidate()]}):
                view = doc[0]
                restored, findings = resolve_article_tables(src.pages[0], view, view.get_text('dict')['blocks'], [])
                self.assertEqual(restored, [])
                self.assertEqual(findings[0]['status'], 'needs_review')
                with patch('content_accessibility_utility_on_aws.table_resolution.reader.detect_page',
                           return_value={'tables': [candidate()]}):
                    exported = resolve_page(src.pages[0])
                self.assertEqual(exported.tables, [])
                self.assertEqual(len(exported.review), 1)
