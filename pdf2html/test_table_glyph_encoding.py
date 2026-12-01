"""An undecoded character requires a unique glyph name in its PDF font."""
from io import BytesIO
from types import SimpleNamespace
from unittest import TestCase

from pdfminer.psparser import LIT
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.glyph_encoding import table_characters


class TableGlyphEncodingTests(TestCase):
    def test_nonstandard_codes_use_the_pdf_difference_names(self):
        # A subset font can use any byte for a mathematical symbol. Supply the
        # same two mathematical glyph names at 3 and 4 in reverse order.
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((50, 100), 'AB')
            stream = page.get_contents()[0]
            doc.update_stream(stream, doc.xref_stream(stream).replace(b'<4142>', b'<0304>'))
            ref = page.get_fonts()[0][0]
            doc.xref_set_key(ref, 'FirstChar', '3')
            doc.xref_set_key(ref, 'LastChar', '4')
            doc.xref_set_key(ref, 'Widths', '[600 600]')
            doc.xref_set_key(ref, 'Encoding', '<< /Differences [3 /lessorequalslant /greaterorequalslant] >>')
            data = doc.tobytes()
        with pdfplumber.open(BytesIO(data)) as source:
            page = source.pages[0]
            original = page.chars
            # Future PDF extractors can supply a mapping directly.
            decoded = table_characters(page, (0, 0, 200, 200))
            self.assertEqual([c['text'] for c in decoded], ['⩽', '⩾'])
            self.assertEqual([(c['x0'], c['top']) for c in decoded], [(c['x0'], c['top']) for c in original])
            self.assertIs(page.chars, original)

    def test_unmapped_and_conflicting_codes_require_review_only_inside_table(self):
        char = dict(text='(cid:1)', fontname='Subset', x0=1, x1=3, top=1, bottom=3)
        known = {'BaseFont': LIT('Subset'), 'Subtype': LIT('Type1'),
                 'Encoding': {'Differences': [1, LIT('lessorequalslant')]}}
        conflicting = dict(known, Encoding={'Differences': [1, LIT('greaterorequalslant')]})
        unknown = dict(known, Encoding={'Differences': [1, LIT('vendorUnknownName')]})
        for fonts in ({'F1': unknown}, {'F1': known, 'F2': conflicting}, {}):
            with self.subTest(fonts=fonts):
                page = SimpleNamespace(chars=[char], page_obj=SimpleNamespace(resources={'Font': fonts}))
                with self.assertRaisesRegex(ValueError, 'Unicode|encoding'):
                    table_characters(page, (0, 0, 9, 9))
                self.assertEqual(table_characters(page, (10, 10, 20, 20)), [])
        self.assertEqual(char['text'], '(cid:1)')
