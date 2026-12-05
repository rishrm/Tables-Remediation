"""Check mathematical meaning against the painted text, including overprinted signs."""
from io import BytesIO
from unittest import TestCase

from bs4 import BeautifulSoup
import pdfplumber
import pymupdf

from content_accessibility_utility_on_aws.table_resolution.glyph_encoding import table_characters
from content_accessibility_utility_on_aws.table_resolution.math_lines import physical_math_lines, render_math


def glyph(text, x, origin=100, size=10, width=5):
    return dict(text=text, x0=x, x1=x + width, top=origin - .8 * size, bottom=origin + .2 * size,
                upright=True, matrix=(1, 0, 0, 1, x, 600 - origin), size=size, fontname='Test')


class MathematicalLineTests(TestCase):
    def test_summation_and_two_scripts_attach_to_the_correct_bases(self):
        # The large operator uses a displaced origin. Both small scripts begin
        # at the same horizontal position, regardless of PDF painting order.
        chars = [glyph('X', 0), glyph('=', 8), glyph('∑', 17, 93, 10, 8), glyph('m', 25, 97, 7, 4),
               glyph('j', 25, 103, 7, 4), glyph('=', 29, 103, 7, 4), glyph('0', 33, 103, 7, 4),
               glyph('B', 42), glyph('j', 47, 103, 7, 4), glyph('k', 47, 97, 7, 4)]
        line, = physical_math_lines(chars)
        html = BeautifulSoup(render_math(line.chars, line, [(42, 91.3, 47, 91.8)]), 'html.parser')
        triples = [[c.text for c in tag.find_all(recursive=False)] for tag in html.find_all('msubsup')]
        self.assertEqual(triples, [['∑', 'j=0', 'm'], ['B\u0305', 'j', 'k']])
        self.assertEqual(html.math.mo.text, '∑')

    def test_missing_limit_and_detached_script_or_bar_abstain(self):
        with self.assertRaisesRegex(ValueError, 'summation'):
            physical_math_lines([glyph('A', 0), glyph('∑', 8, 93, 10, 8), glyph('m', 16, 97, 7)])
        for chars, bars in [([glyph('A', 0), glyph('k', 15, 97, 7)], []),
                           ([glyph('A', 0)], [(10, 91.4, 15, 91.9)])]:
            with self.subTest(bars=bars):
                line, = physical_math_lines(chars)
                with self.assertRaises(ValueError):
                    render_math(line.chars, line, bars)

    def test_decoding_depends_on_the_embedded_font_mapping(self):
        with pymupdf.open() as doc:
            page = doc.new_page()
            page.insert_text((50, 100), 'A')
            font = page.get_fonts()[0][0]
            content = page.get_contents()[0]
            doc.update_stream(content, doc.xref_stream(content).replace(b'<41>', b'<03>'))
            doc.xref_set_key(font, 'FirstChar', '3')
            doc.xref_set_key(font, 'LastChar', '3')
            doc.xref_set_key(font, 'Widths', '[800]')
            doc.xref_set_key(font, 'Encoding', '<< /Differences [3 /summationtext] >>')
            data = doc.tobytes()
        with pdfplumber.open(BytesIO(data)) as source:
            result = table_characters(source.pages[0], (45, 70, 80, 105))
        self.assertEqual([c['text'] for c in result], ['∑'])

    def test_escaped_text_and_multiletter_function_scripts(self):
        chars = [glyph(ch, 5 * i) for i, ch in enumerate('Func')] + [
            glyph('i', 20, 102.5, 7, 3), glyph('v', 20, 97, 7, 3), glyph('<', 27)]
        line, = physical_math_lines(chars)
        markup = render_math(line.chars, line)
        soup = BeautifulSoup(markup, 'html.parser')
        self.assertIn('&lt;', markup)
        self.assertEqual([c.text for c in soup.msubsup.find_all(recursive=False)], ['Func', 'i', 'v'])
