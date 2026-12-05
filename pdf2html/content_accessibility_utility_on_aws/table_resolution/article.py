"""Fit locally resolved tables into PyMuPDF's page reading order."""
from collections import Counter
from io import BytesIO
from math import isfinite
import re
import unicodedata

from bs4 import BeautifulSoup
import pdfplumber

from .glyph_encoding import table_characters
from .html_tables import table_html
from .reader import candidate_grids
from .section_panels import inventory, section_panels
from .table_structure import detect_page
from .tagged import tagged_tables


def open_source(doc):
    return pdfplumber.open(doc.name or BytesIO(doc.tobytes()))


def overlaps(a, b):
    return a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]


def glyphs(text):
    return Counter(c for c in unicodedata.normalize('NFKC', text) if not c.isspace())


def line_text(line):
    return ''.join(span['text'] for span in line['spans'])


def _visible_box(source, page):
    """Visible page bounds in pdfplumber coordinates for a translation-only mapping."""
    if page.rotation or source.rotation:
        return None
    media, crop = source.mediabox, source.cropbox
    if not all(isfinite(value) for box in (media, crop) for value in box):
        return None
    # The PDF CropBox may extend beyond the MediaBox. PyMuPDF clips it to
    # the media bounds and puts the clipped upper-left corner at (0, 0).
    left, top = max(media[0], crop[0]), max(media[1], crop[1])
    right, bottom = min(media[2], crop[2]), min(media[3], crop[3])
    if left >= right or top >= bottom:
        return None
    expected = (0, 0, right - left, bottom - top)
    if any(abs(a - b) > .1 for a, b in zip(expected, page.rect)):
        return None  # For example, /UserUnit can scale just one library's coordinates.
    return left, top, right, bottom


def _reader_box(box, visible):
    """Translate a wholly visible box, leaving original char and cell coordinates intact."""
    left, top, right, bottom = box
    x, y, x_end, y_end = visible
    if not (x <= left < right <= x_end and y <= top < bottom <= y_end):
        return None
    return [left - x, top - y, right - x, bottom - y]


def tagged_article_tables(source, page, blocks):
    """Recover authored rows before trying grid heuristics on remaining regions."""
    recovered, findings = [], []
    visible = _visible_box(source, page)
    if visible is None:
        return recovered, findings
    lines = [line for block in blocks for line in block.get('lines', [])]
    for record in tagged_tables(source):
        bbox = _reader_box(record['bbox'], visible)
        if bbox is None:
            continue
        caption_bbox = record.get('caption_bbox')
        if caption_bbox is not None:
            caption_bbox = _reader_box(caption_bbox, visible)
            if caption_bbox is None:
                continue
        if any(overlaps(bbox, image['bbox']) for image in page.get_image_info()):
            continue
        if any(overlaps(bbox, link['from']) for link in page.get_links()):
            continue
        local = [line for line in lines if overlaps(bbox, line['bbox'])]
        tag = BeautifulSoup(record['html'], 'html.parser').table
        if not attach_source_lines(tag, bbox, local, lines, recovered, caption_bbox):
            continue
        findings.append(dict(page=page.number+1, status='structured_needs_review', method='tags',
                             bbox=list(bbox), rows=record['rows'], columns=record['columns'],
                             caption=tag.caption.get_text()))
    return recovered, findings


def attach_source_lines(tag, bbox, local, lines, recovered, caption_bbox=None):
    """Consume exactly the lines represented in the HTML cells and one adjacent caption."""
    if glyphs(''.join(line_text(line) for line in local)) != glyphs(
            ''.join(cell.get_text() for cell in tag.select('th,td'))):
        return False
    box = list(bbox)
    if caption_bbox:
        caption_lines = [line for line in lines if overlaps(caption_bbox, line['bbox'])]
        if glyphs(''.join(line_text(line) for line in caption_lines)) != glyphs(tag.caption.get_text()):
            return False
        box = [min(box[0], caption_bbox[0]), min(box[1], caption_bbox[1]),
               max(box[2], caption_bbox[2]), max(box[3], caption_bbox[3])]
        local.extend(caption_lines)
    else:
        caption_lines = [line for line in lines
                         if 0 <= bbox[1] - line['bbox'][3] <= 15
                         and bbox[0]-2 <= line['bbox'][0] <= bbox[0]+12
                         and line['bbox'][2] <= bbox[2]+2
                         and re.match(r'^Table\s+\d+\b', line_text(line).strip(), re.I)]
        if len(caption_lines) == 1:
            caption = caption_lines[0]
            tag.caption.string = line_text(caption).strip()
            box[1] = caption['bbox'][1]
            local.append(caption)
    if tag.get("data-local-header-status") != "unconfirmed":
        tag["data-reader-headers-repaired"] = ""
    recovered.append(dict(bbox=box, html=str(tag), consumed={id(line) for line in local}))
    return True


def _rule_image(image, boxes):
    """Match the same stretched one-bit stencil in both PDF libraries."""
    return (image.get('width') == image.get('height') == 1 and
            image.get('bpc') == 1 and image.get('colorspace') == 0 and
            any(box and all(abs(a - b) < .1 for a, b in zip(box, image['bbox'])) for box in boxes))


def _section_replacements(panels, lines, blocks, visible, existing, images, links, decorative):
    replacements, findings = [], []
    taken = {key for table in existing for key in table['consumed']}
    for panel in panels:
        box = _reader_box(panel.box, visible)
        if box is None or any(overlaps(box, t['bbox']) for t in existing + replacements):
            continue
        rules = [_reader_box(r, visible) for r in panel.rules]
        aligned = [im for im in images if _rule_image(im, rules)]
        if (any(sum(_rule_image(im, [r]) for im in aligned) != 1 for r in rules) or
                any(overlaps(box, im['bbox']) and im not in aligned for im in images) or
                any(overlaps(box, link) for link in links)):
            continue
        local = [line for line in lines if overlaps(box, line['bbox']) and
                 any(box[1] <= span['origin'][1] < box[3] for span in line['spans'] if span['text'].strip())]
        # MuPDF can expose an unmapped simple-font byte as a control character.
        # Count its decoded glyph only with the source font's verified encoding.
        text = ''.join(panel.codes.get((span['font'].split('+')[-1], ord(c)), c)
                       for line in local for span in line['spans'] for c in span['text'])
        ids = {id(line) for line in local}
        if taken.intersection(ids) or inventory(text) != panel.source_text:
            findings.append(dict(status='needs_review', bbox=box, reason='Section text does not match the visible source.'))
            continue
        tag = BeautifulSoup(panel.html, 'html.parser').table
        tag['data-local-table'] = 'resolved'
        replacements.append(dict(bbox=box, html=str(tag), consumed=ids))
        taken.update(ids)
        findings.append(dict(status='structured_needs_review', method='section-rules', bbox=box,
                             rows=panel.rows, columns=panel.columns, caption=panel.name))
        if decorative is not None:
            # Text-dictionary block numbers and image-info numbers can diverge.
            # Match each already verified stencil placement to one block.
            for rule in rules:
                owners = [b for b in blocks if b.get('type') == 1 and _rule_image(b, [rule])]
                if len(owners) == 1:
                    decorative.add(id(owners[0]))
    return replacements, findings


def resolve_article_tables(source, page, blocks, existing, *, decorative_block_ids=None):
    """Return new tables plus the precise source lines accounted for by each."""
    recovered, findings = [], []
    visible = _visible_box(source, page)
    if visible is None:
        return recovered, findings
    lines = [line for block in blocks for line in block.get('lines', [])]
    grids = list(candidate_grids(source, detect_page(source)['tables']))
    panels = section_panels(source)
    if not grids and not panels:
        return recovered, findings
    images = page.get_image_info()
    links = [link['from'] for link in page.get_links()]
    recovered, findings = _section_replacements(panels, lines, blocks, visible, existing, images, links,
                                                decorative_block_ids)
    for table, printed in grids:
        bbox = _reader_box(table['bbox'], visible)
        if bbox is None:
            continue
        if any(overlaps(bbox, old['bbox']) for old in existing + recovered):
            continue
        rule_boxes = [_reader_box(rule, visible) for rule in printed.rules] if printed else []
        rule_images = [im for im in images if _rule_image(im, rule_boxes)]
        if printed and any(sum(_rule_image(im, [rule]) for im in rule_images) != 1 for rule in rule_boxes):
            findings.append(dict(status='needs_review', bbox=bbox, reason='Printed rules could not be aligned to the visible page.'))
            continue
        if (printed and printed.overlaps_artwork) or any(
                overlaps(bbox, im['bbox']) and im not in rule_images for im in images):
            findings.append(dict(status='needs_review', bbox=bbox, reason='Image overlaps the candidate; check the source scan or artwork.'))
            continue
        if any(overlaps(bbox, link) for link in links):
            continue
        local = [line for line in lines if overlaps(bbox, line['bbox'])]
        caption_box = None
        if printed:
            caption_box = _reader_box(printed.caption_bbox, visible)
            if (caption_box is None or any(overlaps(caption_box, link) for link in links)
                    or any(overlaps(caption_box, im['bbox']) for im in images)):
                continue
            if decorative_block_ids is not None:
                numbers = {im['number'] for im in rule_images}
                decorative_block_ids.update(
                    id(block) for block in blocks if block.get('type') == 1
                    and block.get('number') in numbers and _rule_image(block, rule_boxes)
                    and not any(overlaps(block['bbox'], link) for link in links))
            # A footnote below the bottom rule can have a tall font box reaching
            # into the grid. Its baseline stays outside and its source line stays in the article.
            local = [line for line in local if any(
                bbox[1] <= span['origin'][1] <= bbox[3] for span in line['spans'] if span['text'].strip())]
        try:
            chars = table_characters(source, table['bbox'])
            markup = table_html(table, chars, page.number + 1, None, None, printed_header=printed)
        except ValueError as error:
            findings.append(dict(status='needs_review', bbox=bbox, reason=str(error)))
            continue
        tag = BeautifulSoup(markup, 'html.parser').table
        if not tag.thead and table['method'] != 'lines':
            continue  # Uncertain alignment without printed cell boundaries.
        tag['data-local-table'] = 'resolved'
        if not attach_source_lines(tag, bbox, local, lines, recovered, caption_box):
            findings.append(dict(status='needs_review', bbox=bbox,
                                 reason='Converted cells do not account for the source text.'))
            continue
        top_row = tag.tr.find_all(['th', 'td'], recursive=False)
        rendered_columns = sum(int(cell.get('colspan', 1)) for cell in top_row)
        findings.append(dict(status='structured_needs_review', bbox=bbox,
                             method=table['method'], rows=len(tag.find_all('tr')),
                             columns=rendered_columns, caption=tag.caption.get_text()))
    return recovered, findings
