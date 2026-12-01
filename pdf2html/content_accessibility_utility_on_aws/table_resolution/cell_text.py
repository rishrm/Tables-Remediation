"""Read local PDF cell text with its inline superscripts and subscripts."""
from bisect import bisect_left, bisect_right
from html import escape
from itertools import groupby

from pdfplumber.utils import extract_text, extract_words
from pdfplumber.utils.text import WordExtractor


def _attached_scripts(chars):
    """Find smaller text runs attached to a larger glyph on the same visual line."""
    sizes = [c['size'] for c in chars if c['text'].strip()]
    if not sizes or min(sizes) >= .9 * max(sizes) or not all(c['upright'] for c in chars):
        return {}
    # Keep each size separate so the base cannot absorb its own exponent.
    runs = extract_words(chars, return_chars=True, extra_attrs=['size'],
                         x_tolerance_ratio=.15, y_tolerance=1)
    by_end = sorted(runs, key=lambda run: run['x1'])
    ends = [run['x1'] for run in by_end]
    max_gap = .2 * max(sizes)
    scripts = {}
    for run in runs:
        x = run['x0']
        neighbors = by_end[bisect_left(ends, x - max_gap):bisect_right(ends, x + max_gap)]
        anchors = []
        for base in neighbors:
            size = base['size']
            if run['size'] >= .9 * size or abs(x - base['x1']) > .2 * size:
                continue
            # Estimate baseline from the visible box. A PDF text-rise (Ts)
            # shifts this box without changing the text matrix's origin.
            shift = (run['bottom'] - base['bottom']) - .2 * (run['size'] - size)
            if .14 * size <= abs(shift) <= .65 * size:
                anchors.append((base['top'], 'sup' if shift < 0 else 'sub'))
        if len(anchors) == 1:
            for char in run['chars']:
                scripts[id(char)] = anchors[0]
    return scripts


def render_cell(chars):
    """Return the reading-order text and its escaped HTML representation."""
    scripts = _attached_scripts(chars)
    if not scripts:
        value = extract_text(chars, x_tolerance_ratio=.15, y_tolerance=3)
        return value, escape(value)

    # Restore the base line for word ordering only. In H₂O an unadjusted
    # extractor can place the subscript on a new line after the O.
    aligned = []
    for char in chars:
        if id(char) in scripts:
            top, tag = scripts[id(char)]
            char = dict(char, top=top, _script=tag)
        aligned.append(char)
    words = WordExtractor(x_tolerance_ratio=.15, y_tolerance=3).extract_wordmap(aligned)
    text_map = words.to_textmap(y_tolerance=3)
    html = []
    for tag, group in groupby(text_map.tuples, key=lambda pair: pair[1].get('_script') if pair[1] else None):
        text = escape(''.join(letter for letter, _ in group))
        html.append(f'<{tag}>{text}</{tag}>' if tag else text)
    return text_map.as_string, ''.join(html)
