"""Recover undecoded simple-font character codes from the PDF's own encoding."""
from collections import defaultdict
import re
import unicodedata

from pdfminer.encodingdb import name2unicode
from pdfminer.pdftypes import resolve1
from pdfminer.psparser import PSLiteral


# Standard mathematical glyph names absent from pdfminer's Adobe glyph list.
_MATH_NAMES = {'greaterorequalslant': '⩾', 'lessorequalslant': '⩽', 'summationtext': '∑'}
_CID = re.compile(r'\(cid:(\d{1,6})\)')


def _encoding(font):
    """Read a simple font's explicit byte-code to PostScript glyph names."""
    subtype = font.get('Subtype')
    if not isinstance(subtype, PSLiteral) or subtype.name not in ('Type1', 'MMType1', 'TrueType', 'Type3'):
        return {}
    encoding = resolve1(font.get('Encoding'))
    if not isinstance(encoding, dict):
        return {}
    differences = resolve1(encoding.get('Differences'))
    if not isinstance(differences, (list, tuple)):
        return {}
    names = {}
    code = None
    for item in differences:
        if type(item) is int:
            code = item
        elif (isinstance(item, PSLiteral) and isinstance(item.name, str) and code is not None
              and 0 <= code <= 255 and code not in names):
            names[code] = item.name
            code += 1
        else:
            return {}
    return names


def _font_encodings(resources, wanted):
    # Form XObjects may introduce another encoding with the same BaseFont name.
    # pdfplumber's char records expose that name but not the resource binding.
    stack = [resources]
    visited = set()
    encodings = defaultdict(list)
    while stack:
        current = resolve1(stack.pop())
        if not isinstance(current, dict) or id(current) in visited:
            continue
        visited.add(id(current))
        fonts = resolve1(current.get('Font', {}))
        objects = resolve1(current.get('XObject', {}))
        if not isinstance(fonts, dict) or not isinstance(objects, dict):
            raise ValueError('PDF font resources are incomplete. Review the table symbols.')
        for ref in fonts.values():
            font = resolve1(ref)
            if isinstance(font, dict):
                base = font.get('BaseFont')
                if isinstance(base, PSLiteral) and base.name in wanted:
                    encodings[base.name].append(_encoding(font))
        for ref in objects.values():
            form = resolve1(ref)
            if hasattr(form, 'attrs') and 'Resources' in form.attrs:
                stack.append(form.attrs['Resources'])
    return encodings


def table_characters(page, bbox):
    """Preserve cell coordinates; accept a CID only with a unique explicit glyph name."""
    left, top, right, bottom = bbox
    chars = [c for c in page.chars if c['x1'] > left and c['x0'] < right
             and c['bottom'] > top and c['top'] < bottom]
    unresolved = [(i, int(m[1])) for i, char in enumerate(chars) if (m := _CID.fullmatch(char['text']))]
    if unresolved:
        fonts = _font_encodings(page.page_obj.resources, {chars[i]['fontname'] for i, _ in unresolved})
        for i, code in unresolved:
            char = chars[i]
            names = {mapping.get(code) for mapping in fonts[char['fontname']]}
            if len(names) != 1 or None in names:
                raise ValueError('A table symbol has no unique PDF font encoding. Review the source table.')
            name = names.pop()
            try:
                symbol = _MATH_NAMES.get(name) or name2unicode(name)
            except (KeyError, ValueError):
                symbol = ''
            if len(symbol) != 1 or unicodedata.category(symbol).startswith('C') or symbol == '\ufffd':
                raise ValueError('A table glyph has no verified Unicode character. Review the source table.')
            chars[i] = dict(char, text=symbol, decoded_char_code=code)
    return chars
