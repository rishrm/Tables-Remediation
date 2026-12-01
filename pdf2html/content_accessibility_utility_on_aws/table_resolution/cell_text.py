"""Read local PDF cell text with its scripts and overprinted accents."""
from bisect import bisect_left, bisect_right
from html import escape
from itertools import groupby

from pdfplumber.utils import extract_text, extract_words
from pdfplumber.utils.text import WordExtractor


# PDF fonts sometimes paint a spacing accent over a letter or digit. The
# combining forms retain the same mark while attaching it to its base in HTML.
OVERBARS = {'¯': '\u0304', '‾': '\u0305'}


def fold_overbars(chars):
    """Combine a raised overbar with the single glyph directly beneath it."""
    marks = [c for c in chars if c['text'] in OVERBARS and c['upright']]
    if not marks:
        return chars, set()
    bases = [c for c in chars if c['upright'] and len(c['text']) == 1 and c['text'].isalnum()]
    bases.sort(key=lambda c: (c['x0'] + c['x1']) / 2)
    centers = [(c['x0'] + c['x1']) / 2 for c in bases]
    accents, attached = {}, set()
    for mark in marks:
        width = mark['x1'] - mark['x0']
        if width <= 0:
            continue
        candidates = []
        for base in bases[bisect_left(centers, mark['x0']):bisect_right(centers, mark['x1'])]:
            size = base['size']
            overlap = min(base['x1'], mark['x1']) - max(base['x0'], mark['x0'])
            if (.8 * size <= mark['size'] <= 1.2 * size
                    and .12 * size <= base['bottom'] - mark['bottom'] <= .6 * size
                    and overlap > .5 * max(width, base['x1'] - base['x0'])):
                candidates.append(base)
        if not candidates:
            continue
        if len(candidates) != 1 or id(candidates[0]) in accents:
            raise ValueError('An overprinted accent has ambiguous glyph ownership. Review the source table.')
        accents[id(candidates[0])] = OVERBARS[mark['text']]
        attached.add(id(mark))
    if not attached:
        return chars, attached
    return [dict(c, text=c['text'] + accents[id(c)]) if id(c) in accents else c
            for c in chars if id(c) not in attached], attached


def _signed_exponents(runs):
    """Join a touching sign and digits painted at one text origin height in different fonts."""
    signs = [run for run in runs if run['text'] in ('−', '-', '+')]
    if not signs:
        return []
    digits = sorted((run for run in runs if run['text'].isdigit()), key=lambda r: r['x0'])
    starts = [r['x0'] for r in digits]
    pairs = []
    for sign in signs:
        size = sign['size']
        end = sign['x1']
        neighbors = digits[bisect_left(starts, end - .1 * size):bisect_right(starts, end + .1 * size)]
        mark = sign['chars'][0]
        matches = [run for run in neighbors if abs(size - run['size']) < .02 * size
                   and abs(sign['bottom'] - run['bottom']) < .3 * size
                   and mark['fontname'] != run['chars'][0]['fontname']
                   and all('matrix' in ch and 'matrix' in mark
                           and abs(ch['matrix'][5] - mark['matrix'][5]) < .05 * size for ch in run['chars'])]
        if len(matches) == 1:
            number = matches[0]
            pairs.append(dict(number, x0=sign['x0'], sign=sign, chars=sign['chars'] + number['chars']))
    return pairs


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
    for run in [*runs, *_signed_exponents(runs)]:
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
                if 'sign' in run:
                    sign = run['sign']
                    sign_shift = sign['bottom'] - base['bottom'] - .2 * (sign['size'] - size)
                    if sign_shift * shift <= 0 or not .14 * size <= abs(sign_shift) <= .9 * size:
                        continue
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
