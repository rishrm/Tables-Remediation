"""Independent PDF evidence for the header of an image-detected grid."""
from dataclasses import dataclass
import re
from statistics import median

from .cell_text import render_cell


@dataclass
class PrintedHeader:
    caption: str
    caption_bbox: tuple
    rules: list
    overlaps_artwork: bool
    caption_html: str | None = None


def _rule_frame(page, table, tolerance):
    if table['method'] != 'img2table' or table['row_count'] < 3:
        return None
    left, top, right, bottom = table['bbox']
    levels = (top, table['y_boundaries'][1], bottom)
    rules = []
    for image in page.images:
        if not image.get('imagemask') or image.get('srcsize') != (1, 1):
            continue
        x0, y0, x1, y1 = (image[k] for k in ('x0', 'top', 'x1', 'bottom'))
        if (abs(x0 - left) <= tolerance and abs(x1 - right) <= tolerance and 0 < y1 - y0 <= 1
                and top - tolerance <= (y0 + y1) / 2 <= bottom + tolerance):
            rules.append(((x0, y0, x1, y1), id(image)))
    if len(rules) != 3:
        return None
    boxes = sorted((box for box, _ in rules), key=lambda box: box[1])
    if any(abs((r[1] + r[3]) / 2 - y) > tolerance for r, y in zip(boxes, levels)):
        return None
    return boxes, {key for _, key in rules}


def printed_header(page, table):
    """Look for a numbered caption and full-width top, header and bottom rules."""
    frame = _rule_frame(page, table, 2)
    if not frame:
        return None
    rules, matched_images = frame
    left, top, right, bottom = table['bbox']
    page_left, page_top, page_right, _ = page.bbox
    band = (max(page_left, left - 3), max(page_top, top - 40), min(page_right, right + 3), top)
    if band[1] >= band[3]:
        return None
    lines = page.within_bbox(band).extract_text_lines(return_chars=True, x_tolerance_ratio=.15)
    if not lines or top - lines[-1]['bottom'] > 12:
        return None
    # Accept the numbered title on one line, or a number followed by its title.
    caption = lines[-1:]
    if len(lines) >= 2 and re.fullmatch(r'Table\s+\d+[.:]?', lines[-2]['text'], re.I):
        caption = lines[-2:]
        if caption[1]['top'] - caption[0]['bottom'] > 8:
            return None
    if not re.match(r'^Table\s+\d+\b', caption[0]['text'], re.I) or any(
            abs(line['x0'] - left) > 4 for line in caption):
        return None
    box = (min(line['x0'] for line in caption), caption[0]['top'],
           max(line['x1'] for line in caption), caption[-1]['bottom'])
    overlaps_artwork = any(id(im) not in matched_images and im['x0'] < right and im['x1'] > left
                           and im['top'] < bottom and im['bottom'] > top for im in page.images)
    # A ligature expanded into multiple letters can occur several times in
    # pdfplumber's line map. Render each original glyph object exactly once.
    rendered = [render_cell(list({id(ch): ch for ch in line['chars']}.values())) for line in caption]
    return PrintedHeader(' '.join(text for text, _ in rendered), box, rules, overlaps_artwork,
                         caption_html=' '.join(html for _, html in rendered))


def align_printed_grid(page, table):
    """Recover a text-tight detection's outer frame from a unique set of source rules."""
    header = printed_header(page, table)
    if header or table['method'] != 'img2table' or table['column_count'] < 3 or table['row_count'] < 4:
        return table, header
    ys = table['y_boundaries']
    tolerance = min(8., .75 * median(b - a for a, b in zip(ys[1:], ys[2:])))
    frame = _rule_frame(page, table, tolerance)
    if not frame:
        return table, None
    rules, _ = frame
    left, top, right, bottom = table['bbox']
    # All three independent rules must agree on the two horizontal endpoints.
    if any(max(r[k] for r in rules) - min(r[k] for r in rules) > .75 for k in (0, 2)):
        return table, None
    x0, x1 = rules[0][0], rules[0][2]
    y0, separator, y1 = [(r[1] + r[3]) / 2 for r in rules]
    margins = (left - x0, top - y0, x1 - right, y1 - bottom)
    # Use this extension only when the ink-based box ends inside the rules on
    # both axes. An isolated disagreement about an internal row is insufficient.
    if min(margins) < -1 or max(margins[::2]) <= 2 or max(margins[1::2]) <= 2:
        return table, None
    xs = [x0, *table['x_boundaries'][1:-1], x1]
    ys = [y0, separator, *ys[2:-1], y1]
    if any(a >= b for axis in (xs, ys) for a, b in zip(axis, axis[1:])):
        return table, None
    cells = []
    for cell in table['cells']:
        r, c = cell['row'], cell['column']
        cells.append(dict(cell, bbox=[xs[c], ys[r], xs[c + cell['column_span']], ys[r + cell['row_span']]]))
    aligned = dict(table, bbox=[x0, y0, x1, y1], cells=cells, x_boundaries=xs, y_boundaries=ys)
    header = printed_header(page, aligned)
    if header is None:
        return table, None
    return aligned, header
