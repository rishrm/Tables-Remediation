"""Recover captioned multipart comparison grids from native text and printed rules."""
from bisect import bisect_right
from math import isfinite
import re
from statistics import median

from .cell_text import OVERBARS
from .grouped_grid import _fields
from .printed_rules import PrintedHeader, caption_content
from .table_structure import structure_from_cells


_PART_MARKER = re.compile(r'Table\s*\d+\s*\([a-z]\)', re.I)
_PART = re.compile(r'^Table\s+\d+\s*\([a-z]\)(?=\s|[.:]|$)', re.I)


def _box(item):
    return tuple(item[k] for k in ('x0', 'top', 'x1', 'bottom'))


def _at(rule):
    return (rule[1] + rule[3]) / 2


def _caption(page, rule):
    left, y, right, _ = rule
    rect = (max(page.bbox[0], left - 2), max(page.bbox[1], y - 42),
            min(page.bbox[2], right + 2), y)
    if rect[0] >= rect[2] or rect[1] >= rect[3]:
        return None
    lines = page.within_bbox(rect).extract_text_lines(return_chars=True, x_tolerance_ratio=.15)
    if not lines or y - lines[-1]['bottom'] > 10:
        return None
    indices = [i for i, line in enumerate(lines) if _PART.match(line['text'])]
    if not indices:
        return None
    title = lines[indices[-1]:]
    if len(title) > 2 or any(abs(line['x0'] - left) > 3 for line in title):
        return None
    if len(title) == 2 and title[1]['top'] - title[0]['bottom'] > 7:
        return None
    return caption_content(title)


def _lines(chars):
    """Find primary text baselines before assigning raised/lowered glyphs."""
    if not chars or len(chars) > 25000:
        return None
    for char in chars:
        matrix = char.get('matrix') or ()
        if (not char['upright'] or len(matrix) != 6 or not all(isfinite(n) for n in matrix)
                or matrix[0] <= 0 or matrix[3] <= 0 or abs(matrix[1]) > .01
                or not isfinite(char['size']) or char['size'] <= 0):
            return None
    size = median(c['size'] for c in chars)

    def origin(c):
        return -c['matrix'][5]

    core = sorted((c for c in chars if .92 * size <= c['size'] <= 1.1 * size
                   and c['text'].strip() and c['text'] not in OVERBARS), key=origin)
    clusters = []
    for ch in core:
        if not clusters or origin(ch) - origin(clusters[-1][0]) > .3 * size:
            clusters.append([])
        clusters[-1].append(ch)
    if not 2 <= len(clusters) <= 256:
        return None
    baselines = [median(origin(c) for c in line) for line in clusters]
    if any(b - a < .76 * size or b - a > 2.5 * size for a, b in zip(baselines, baselines[1:])):
        return None
    midpoints = [(a + b) / 2 for a, b in zip(baselines, baselines[1:])]
    lines = [[] for _ in clusters]
    for ch in chars:
        index = bisect_right(midpoints, origin(ch))
        if abs(origin(ch) - baselines[index]) > .68 * size:
            return None
        lines[index].append(ch)
    return lines, size


def _gap(upper, lower):
    # Prefer actual white space. Small math accents can overhang their row's
    # ink box. The midpoint must still separate every glyph center; the shared
    # exporter independently rechecks the resulting cell on all four sides.
    above = max(c['bottom'] for c in upper)
    below = min(c['top'] for c in lower)
    cut = (above + below) / 2
    if any((c['top'] + c['bottom']) / 2 >= cut for c in upper):
        return None
    if any((c['top'] + c['bottom']) / 2 <= cut for c in lower):
        return None
    return cut


def _partition(chars, xs):
    cells = [[] for _ in xs[1:]]
    for ch in chars:
        c = bisect_right(xs, (ch['x0'] + ch['x1']) / 2) - 1
        if not 0 <= c < len(cells):
            return []
        cells[c].append(ch)
    return cells


def _text(chars):
    return ''.join(ch['text'] for ch in sorted(chars, key=lambda ch: ch['x0'])).strip()


def _comparison(left, right, top, bottom, lines, size):
    # The first line is a printed section stub. Distinct left-aligned names
    # below it establish the data columns independently of the section label.
    names = _fields(lines[1], 1.5 * size)
    if not 3 <= len(names) <= 16 or abs(names[0][0] - left) > .5 * size:
        return None
    tentative = [left, *(a - .65 * size for a, _ in names[1:]), right]
    grid = [_partition(line, tentative) for line in lines]
    if any(not row for row in grid) or not grid[0][0] or any(grid[0][1:]):
        return None
    extent = [interval.copy() for interval in names]
    for row in grid[1:]:
        for i, chars in enumerate(row):
            if not chars:
                continue
            a, b = min(c['x0'] for c in chars), max(c['x1'] for c in chars)
            if abs(a - names[i][0]) > .5 * size or len(_fields(chars, 1.5 * size)) != 1:
                return None
            extent[i][0] = min(extent[i][0], a)
            extent[i][1] = max(extent[i][1], b)
    if any(b[0] - a[1] < size for a, b in zip(extent, extent[1:])):
        return None
    xs = [left, *((a[1] + b[0]) / 2 for a, b in zip(extent, extent[1:])), right]
    # Each record must have all value columns. A label wrapping down onto
    # the values or synchronized value continuations can extend one record.
    records = [[0], [1]]
    i = 2
    while i < len(grid):
        row = grid[i]
        if all(row):
            records.append([i])
        elif row[0] and not any(row[1:]):
            if (i + 1 >= len(grid) or not all(grid[i + 1]) or not _text(row[0])[:1].isupper()
                    or not _text(grid[i + 1][0])[:1].islower()):
                return None
            records.append([i, i + 1])
            i += 1
        elif not row[0] and all(row[1:]) and len(records) > 2:
            prior = grid[i - 1][1:]
            delimited = all(_text(field).endswith((',', ';')) for field in prior)
            shared_phrase = (len({_text(field) for field in row[1:]}) == 1 and
                             len({_text(field) for field in prior}) == 1 and _text(row[1])[:1].islower())
            if not (delimited or shared_phrase):
                return None
            records[-1].append(i)
        else:
            return None
        i += 1
    if len(records) < 5:
        return None
    cuts = [_gap(lines[a[-1]], lines[b[0]]) for a, b in zip(records, records[1:])]
    if None in cuts:
        return None
    ys = [top, *cuts, bottom]
    # Font boxes of a subscript in one column and a superscript in a
    # different column may overlap vertically. Keep the logical row intact:
    # take each column's own clear gutter, without moving glyph centers
    # across the shared logical cut or relaxing any character tolerance.
    local_edges = {}
    for r in range(1, len(records) - 1):
        for c in range(len(xs) - 1):
            above = [ch for k in records[r] for ch in grid[k][c]]
            below = [ch for k in records[r + 1] for ch in grid[k][c]]
            edge = ys[r + 1]
            if max(ch['bottom'] for ch in above) <= edge + 1 and min(ch['top'] for ch in below) >= edge - 1:
                continue
            clear = _gap(above, below)
            if clear is None or abs(clear - edge) > .5 * size:
                return None
            local_edges[r + 1, c] = clear

    boxes = [(left, top, right, ys[1])]
    wraps = {}
    for r, record in enumerate(records[1:], 1):
        for c, (a, b) in enumerate(zip(xs, xs[1:])):
            boxes.append((a, ys[r], b, ys[r + 1]))
            ink = [grid[k][c] for k in record if grid[k][c]]
            if len(ink) > 1:
                splits = [_gap(a, b) for a, b in zip(ink, ink[1:])]
                if None in splits:
                    return None
                wraps[r, c] = splits
    return boxes, wraps, {'local_edges': local_edges}


def _models(left, right, full, short, lines, size):
    # Group underlines must share a level and each have the same number of
    # subcolumns. Header names are centered above the independent subrules.
    if not 2 <= len(short) <= 16 or max(_at(s) for s in short) - min(_at(s) for s in short) > .8:
        return None
    short = sorted(short)
    if any(current[0] <= prior[2] for prior, current in zip(short, short[1:])):
        return None
    rule_y = median(_at(s) for s in short)
    top, head_end, body_end, bottom = map(_at, full)
    heights = [median((c['top'] + c['bottom']) / 2 for c in line) for line in lines]
    if sum(y < rule_y for y in heights) != 1 or sum(y < head_end for y in heights) != 2:
        return None
    footer = sum(y < body_end for y in heights)
    if footer < 6 or len(lines) - footer < 2:
        return None
    groups = [left, short[0][0], *((a[2] + b[0]) / 2 for a, b in zip(short,short[1:])), right]
    first, second = [_partition(line, groups) for line in lines[:2]]
    if not first or not second or not all(first) or not all(second):
        return None
    pitch = short[1][0] - short[0][0]
    for previous, current in zip(short, short[1:]):
        if any(abs(current[edge] - previous[edge] - pitch) > size for edge in (0, 2)):
            return None
    count = None
    xs = groups[:2]
    for i, underline in enumerate(short, 1):
        fields = _fields(second[i], size)
        if not 2 <= len(fields) <= 5 or (count and len(fields) != count):
            return None
        count = len(fields)
        if (len(_fields(first[i], 1.5 * size)) != 1 or
                min(ch['x0'] for ch in first[i]) < underline[0] - 1 or
                max(ch['x1'] for ch in first[i]) > underline[2] + 1):
            return None
        anchors = [(a + b) / 2 for a,b in fields]
        if any(not underline[0] < x < underline[2] for x in anchors):
            return None
        xs.extend((a + b) / 2 for a, b in zip(anchors, anchors[1:]))
        xs.append(groups[i + 1])
    cuts = [_gap(a, b) for a, b in zip(lines, lines[1:])]
    cuts[0], cuts[1], cuts[footer - 1] = rule_y, head_end, body_end
    if None in cuts:
        return None
    ys = [top, *cuts, bottom]
    boxes = [(a, top, b, ys[1]) for a, b in zip(groups, groups[1:])]
    dense = 0
    for r in range(1, len(lines)):
        row = _partition(lines[r], xs)
        if not row or not row[0]:
            return None
        if r == footer:
            # The label below the footer rule can extend beyond the first column.
            # Require one run of text beginning at the stub, not separate values.
            fields = _fields(lines[r], size)
            if len(fields) != 1 or abs(fields[0][0] - left) > .65 * size:
                return None
            boxes.append((left, ys[r], right, ys[r + 1]))
        elif not any(row[1:]):
            if r == 1 or abs(min(ch['x0'] for ch in row[0]) - left) > .5 * size:
                return None
            boxes.append((left, ys[r], right, ys[r + 1]))
        elif r > footer:
            shared = [ch for field in row[1:] for ch in field]
            if (abs(min(ch['x0'] for ch in shared) - xs[1]) > .65 * size
                    or len(_fields(shared, size)) != 1):
                return None
            boxes.extend([(left, ys[r], xs[1], ys[r + 1]), (xs[1], ys[r], right, ys[r + 1])])
        else:
            if (r == 1 and not all(row)) or any(len(_fields(field, 1.5 * size)) > 1 for field in row[1:]):
                return None
            dense += int(r > 1 and all(row))
            boxes.extend((a, ys[r], b, ys[r + 1]) for a, b in zip(xs, xs[1:]))
    if dense < 3:
        return None
    return boxes, {}, {'multipart_footer_row': footer}


def multipart_tables(page):
    """Find independent lettered panels in the page's native coordinate system."""
    if page.rotation or not 2 <= len(page.images) <= 1000:
        return []
    rules = sorted((_box(im), id(im)) for im in page.images
                   if im.get('imagemask') and im.get('srcsize') == (1, 1)
                   and 0 < im['bottom'] - im['top'] <= 1 and im['x1'] - im['x0'] >= 24)
    if not 2 <= len(rules) <= 128 or not 1 <= len(page.chars) <= 100000:
        return []

    # The common case exits without any region extraction. Map the few
    # lettered markers in the native stream back to prospective rule tops;
    # a marker alone never establishes a table or authorizes replacement.
    stream = ''.join(ch['text'] for ch in page.chars)
    matches = list(_PART_MARKER.finditer(stream))
    if not matches or len(matches) > 24:
        return []
    ends = []
    offset = 0
    for ch in page.chars:
        offset += len(ch['text'])
        ends.append(offset)
    starts = [page.chars[bisect_right(ends, match.start())] for match in matches]
    view = (max(page.bbox[0], page.cropbox[0]), max(page.bbox[1], page.cropbox[1]),
            min(page.bbox[2], page.cropbox[2]), min(page.bbox[3], page.cropbox[3]))
    results = []
    for rule, _ in rules:
        left, _, right, _ = rule
        if (right - left < 80 or not view[0] <= left < right <= view[2]
                or not any(abs(ch['x0'] - left) <= 4 and 0 <= _at(rule) - ch['bottom'] <= 40
                           for ch in starts)):
            continue
        caption = _caption(page, rule)
        if not caption:
            continue
        full = sorted((r for r, _ in rules if abs(r[0] - left) <= 1 and abs(r[2] - right) <= 1
                       and _at(r) >= _at(rule)), key=_at)
        if len(full) < 2:
            continue
        partial = [r for r, _ in rules if _at(full[0]) < _at(r) < _at(full[1])
                   and left <= r[0] < r[2] <= right + 1 and r not in full]
        if partial and len(full) < 4:
            continue
        full = full[:4] if partial else full[:2]
        top, bottom = _at(full[0]), _at(full[-1])
        if not view[1] <= top < bottom <= view[3] or caption[2][1] < view[1]:
            continue
        used = [*full, *partial]
        matched = {key for r, key in rules if r in used}
        if any(id(im) not in matched and im['x0'] < right and im['x1'] > left and
               im['top'] < bottom and im['bottom'] > top for im in page.images):
            continue
        chars = [c for c in page.chars if c['text'].strip() and left - .5 <= (c['x0'] + c['x1']) / 2 <= right + .5
                 and top < (c['top'] + c['bottom']) / 2 < bottom]
        physical = _lines(chars)
        if not physical:
            continue
        lines, size = physical
        geometry = (_models(left, right, full, partial, lines, size) if partial else
                    _comparison(left, right, top, bottom, lines, size))
        if not geometry:
            continue
        boxes, wraps, metadata = geometry
        table = structure_from_cells(boxes, 'native-multipart')
        local_edges = metadata.pop('local_edges', {})
        for cell in table['cells']:
            r, c = cell['row'], cell['column']
            if (r, c) in local_edges:
                cell['bbox'][1] = local_edges[r, c]
            if (r + 1, c) in local_edges:
                cell['bbox'][3] = local_edges[r + 1, c]
        table.update(metadata, id=f'multipart-p{page.page_number}-{len(results) + 1}',
                     multipart_layout='models' if partial else 'comparison')
        table['multipart_line_cuts'] = {cell['id']: wraps[cell['row'],cell['column']]
                                        for cell in table['cells'] if (cell['row'],cell['column']) in wraps}
        text, html, bounds = caption
        results.append((table, PrintedHeader(text, bounds, used, False, caption_html=html)))
    return sorted(results, key=lambda item: (item[0]['bbox'][1], item[0]['bbox'][0]))
