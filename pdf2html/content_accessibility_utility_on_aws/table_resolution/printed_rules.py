"""Independent PDF evidence for the header of an image-detected grid."""
from dataclasses import dataclass
import re

from .cell_text import render_cell


@dataclass
class PrintedHeader:
    caption: str
    caption_bbox: tuple
    rules: list
    overlaps_artwork: bool
    caption_html: str | None = None


def printed_header(page, table):
    """Look for a numbered caption and full-width top, header and bottom rules."""
    if table['method'] != 'img2table' or table['row_count'] < 3:
        return None
    left, top, right, bottom = table['bbox']
    levels = (top, table['y_boundaries'][1], bottom)
    rules = []
    matched_images = set()
    for image in page.images:
        if not image.get('imagemask') or image.get('srcsize') != (1, 1):
            continue
        x0, y0, x1, y1 = (image[k] for k in ('x0', 'top', 'x1', 'bottom'))
        if (abs(x0 - left) <= 2 and abs(x1 - right) <= 2 and 0 < y1 - y0 <= 1
                and top - 2 <= (y0 + y1) / 2 <= bottom + 2):
            rules.append((x0, y0, x1, y1))
            matched_images.add(id(image))
    rules.sort(key=lambda r: r[1])
    if len(rules) != 3 or any(abs((r[1] + r[3]) / 2 - y) > 2 for r, y in zip(rules, levels)):
        return None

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
