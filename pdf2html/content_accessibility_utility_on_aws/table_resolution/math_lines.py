"""Read horizontal PDF text lines with co-located indices, powers and mathematical accents."""
from bisect import bisect_left, bisect_right
from dataclasses import dataclass
from html import escape
from statistics import median
from math import isfinite
import unicodedata

from .cell_text import OVERBARS


def _origin(ch):
    return -ch['matrix'][5]


@dataclass
class MathLine:
    baseline: float
    size: float
    y: float
    chars: list


def physical_math_lines(chars):
    ink = [c for c in chars if c['text'].strip()]
    if not ink or len(ink) > 30000:
        raise ValueError('Missing or oversized mathematical text band.')
    if any(not c['upright'] or len(c.get('matrix') or ()) != 6 or not all(isfinite(v) for v in c['matrix'])
           or abs(c['matrix'][1]) > .01 or c['matrix'][0] <= 0 or c['matrix'][3] <= 0 for c in ink):
        raise ValueError('Unsupported mathematical text orientation.')
    if any('\ufffd' in c['text'] or any(unicodedata.category(v) == 'Cc' for v in c['text']) for c in ink):
        raise ValueError('A mathematical glyph has no verified Unicode character.')
    size = max(c['size'] for c in ink)
    if not isfinite(size) or size <= 0 or any(not isfinite(c['size']) or c['size'] < .5 * size for c in ink):
        raise ValueError('Unverified mathematical type sizes.')
    bases = sorted((c for c in ink if c['size'] >= .94 * size and
                    c['text'] not in OVERBARS and c['text'] != '∑'), key=_origin)
    clusters = []
    for ch in bases:
        if not clusters or _origin(ch) - _origin(clusters[-1][0]) > .18 * size:
            clusters.append([])
        clusters[-1].append(ch)
    if not clusters or len(clusters) > 256:
        raise ValueError('Unverified mathematical line baselines.')
    lines = [MathLine(median(_origin(c) for c in cluster), size,
                      median((c['top'] + c['bottom']) / 2 for c in cluster), [])
             for cluster in clusters]
    centers = [line.baseline for line in lines]
    if any(b - a < .85 * size for a, b in zip(centers, centers[1:])):
        raise ValueError('The source lines are too close to separate reliably.')
    small = sorted((c for c in ink if c['size'] < .94 * size), key=lambda c: c['x0'])
    positions = [c['x0'] for c in small]
    for ch in ink:
        origin = _origin(ch)
        if ch['text'] == '∑':
            # Some large-operator font outlines use a displaced origin. Both limits
            # start next to the sign and straddle the same surrounding text baseline.
            left = bisect_left(positions, ch['x1'] - .22 * size)
            right = bisect_right(positions, ch['x1'] + .22 * size)
            first = [c for c in small[left:right] if abs(_origin(c) - origin) < 1.5 * size]
            eligible = [i for i, base in enumerate(centers) if -.25 * size <= base - origin <= size and
                        any(.12 * size < base - _origin(c) < .7 * size for c in first) and
                        any(.12 * size < _origin(c) - base < .7 * size for c in first)]
            if len(eligible) != 1:
                raise ValueError('The summation limits cannot be located uniquely.')
            index = eligible[0]
        else:
            index = bisect_left(centers, origin)
            choices = sorted(range(max(0, index - 1), min(len(centers), index + 1)), key=lambda k: abs(origin - centers[k]))
            index = choices[0]
            if (abs(origin - centers[index]) > .7 * size or
                    (len(choices) > 1 and abs(origin - centers[choices[1]]) - abs(origin - centers[index]) < .08 * size)):
                raise ValueError('A glyph has ambiguous mathematical line ownership.')
        lines[index].chars.append(ch)
    return lines


def _letters(chars, size):
    text = []
    end = None
    for c in sorted(chars, key=lambda ch: ch['x0']):
        if end is not None and c['x0'] - end > .16 * size:
            text.append(' ')
        text.append(c['text'])
        end = c['x1']
    return ''.join(text)


def render_math(chars, line, image_bars=()):
    """Attach each small glyph and overbar to a unique visible base before serializing."""
    chars = [c for c in chars if c['text'].strip()]
    if not chars:
        return ''
    size = line.size
    marks = [c for c in chars if c['text'] in OVERBARS]
    bases = sorted((c for c in chars if c['size'] >= .94 * size and c['text'] not in OVERBARS),
                   key=lambda c: c['x0'])
    if not bases:
        raise ValueError('A mathematical cell has no base characters.')
    starts = [c['x0'] for c in bases]
    scripts = [[[], []] for _ in bases]
    for ch in chars:
        if ch['size'] >= .94 * size or ch['text'] in OVERBARS:
            continue
        at = bisect_right(starts, ch['x0']) - 1
        shift = _origin(ch) - line.baseline
        if at < 0 or abs(shift) < .1 * size or abs(shift) > .7 * size:
            raise ValueError('The position of a mathematical index is ambiguous.')
        scripts[at][int(shift < 0)].append(ch)
    accents = {}
    boxes = [(tuple(c[k] for k in ('x0', 'top', 'x1', 'bottom')), OVERBARS[c['text']]) for c in marks]
    boxes.extend((box, '\u0305') for box in image_bars)
    for box, mark in boxes:
        owners = [i for i, c in enumerate(bases) if c['text'].isalnum() and
                  min(c['x1'], box[2]) - max(c['x0'], box[0]) > .5 * max(box[2] - box[0], c['x1'] - c['x0'])
                  and (box not in image_bars or -.15 * size <= c['top'] - box[3] <= .55 * size)]
        if len(owners) != 1 or owners[0] in accents:
            raise ValueError('A mathematical overbar has no unique base.')
        accents[owners[0]] = mark

    out = []
    end = None
    for i, ch in enumerate(bases):
        if end is not None and ch['x0'] - end > .15 * size:
            out.append(' ')
        raw = ch['text'] + accents.get(i, '')
        base = escape(raw)
        sub, sup = scripts[i]
        for run in (sub, sup):
            last = ch['x1']
            for index, small in enumerate(sorted(run, key=lambda c: c['x0'])):
                if small['x0'] - last > .5 * size or (index == 0 and small['x0'] < last - .25 * size):
                    raise ValueError('A mathematical index is detached from its base.')
                last = small['x1']
        lower = escape(_letters(sub, size))
        upper = escape(_letters(sup, size))
        if raw == '∑' and not (sub and sup):
            raise ValueError('A summation lost its bounds.')
        if sub and sup:
            # Include a contiguous multi-letter function name in the same
            # MathML identifier as its two scripts.
            k = i
            while k and bases[k]['text'].isalpha() and bases[k - 1]['text'].isalpha():
                previous = bases[k - 1]
                if (any(scripts[k - 1]) or k - 1 in accents or previous['fontname'] != ch['fontname']
                        or bases[k]['x0'] - previous['x1'] > .08 * size
                        or not out or out[-1] != escape(previous['text'])):
                    break
                base = out.pop() + base
                k -= 1
            token = 'mo' if raw == '∑' else 'mi'
            # MathML explicitly attaches both scripts to the same base. This
            # also distinguishes summation bounds from adjacent coefficients.
            out.append(f'<math xmlns="http://www.w3.org/1998/Math/MathML"><msubsup><{token}>{base}</{token}>'
                       f'<mtext>{lower}</mtext><mtext>{upper}</mtext></msubsup></math>')
        else:
            out.append(base)
            if sub:
                out.append(f'<sub>{lower}</sub>')
            if sup:
                out.append(f'<sup>{upper}</sup>')
        end = max([ch['x1'], *(c['x1'] for c in sub + sup)])
    return ''.join(out)
