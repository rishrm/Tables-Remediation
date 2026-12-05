"""Ruled scientific subtables with internal section labels and changing column schemas."""
from bisect import bisect_right
from collections import Counter
from dataclasses import dataclass
from html import escape
import re
import unicodedata

from bs4 import BeautifulSoup
from pdfminer.pdftypes import PDFException

from .glyph_encoding import table_characters
from .grouped_grid import _fields
from .grouped_headers import numeric_field
from .math_lines import physical_math_lines, render_math

_NUMBER = re.compile(r'^Table\s+(\d+)\s*(\(continued\.?\))?\s*$', re.I)
_PART = re.compile(r'^\(([a-z])\)\s+(.+)$', re.I)


def inventory(text):
    return Counter(c for c in unicodedata.normalize('NFKD', text) if not c.isspace())


def _plain(markup):
    return BeautifulSoup(markup, 'html.parser').get_text()


def _image_box(im):
    return tuple(im[k] for k in ('x0', 'top', 'x1', 'bottom'))


def _level(box):
    return (box[1] + box[3]) / 2


@dataclass
class SectionPanel:
    box: tuple
    rules: list
    html: str
    name: str
    rows: int
    columns: int
    source_text: Counter
    codes: dict


@dataclass
class _Context:
    number: str
    letter: str
    title: str
    coefficients: bool
    left: float
    right: float
    remaining: tuple


def _frames(page):
    if page.rotation or not 3 <= len(page.images) <= 1000 or not 1 <= len(page.chars) <= 100000:
        return []
    stream = ''.join(c['text'] for c in page.chars)
    if not re.search(r'\([a-z]\)|\(continued\.?\)', stream, re.I):
        return []
    markers = list(re.finditer(r'Table\s*\d+', stream, re.I))
    if not 1 <= len(markers) <= 32:
        return []
    ends = []
    offset = 0
    for ch in page.chars:
        offset += len(ch['text'])
        ends.append(offset)
    starts = [page.chars[bisect_right(ends, m.start())] for m in markers]
    masks = sorted(_image_box(im) for im in page.images if im.get('imagemask') and
                   im.get('srcsize') == (1, 1) and 0 < im['bottom'] - im['top'] <= 1)
    if not 3 <= len(masks) <= 128:
        return []
    wide = [box for box in masks if box[2] - box[0] >= 80]
    view = (max(page.bbox[0], page.cropbox[0]), max(page.bbox[1], page.cropbox[1]),
            min(page.bbox[2], page.cropbox[2]), min(page.bbox[3], page.cropbox[3]))
    frames = []
    for rule in wide:
        left, top, right, _ = rule
        if not (view[0] <= left < right <= view[2] and view[1] < top < view[3] and
                any(abs(ch['x0'] - left) <= 3 and 0 <= top - ch['bottom'] <= 38 for ch in starts)):
            continue
        band = (max(view[0], left - 2), max(view[1], top - 38), min(view[2], right + 2), top)
        lines = page.within_bbox(band).extract_text_lines(return_chars=False, x_tolerance_ratio=.15)
        for i, line in enumerate(lines[-2:]):
            match = _NUMBER.fullmatch(line['text'])
            if not match:
                continue
            title = lines[-2:][i:]
            if (match[2] and len(title) != 1) or (any(abs(l['x0'] - left) > 3 for l in title) or top - title[-1]['bottom'] > 10
                    or (len(title) == 2 and title[1]['top'] - line['bottom'] > 7)):
                continue
            rest = sorted((b for b in wide if abs(b[0] - left) <= 1 and abs(b[2] - right) <= 1
                           and top <= b[1] and b[3] <= view[3]), key=_level)
            if len(rest) >= 3:
                frames.append((match[1], bool(match[2]), title[0]['top'], rest))
            break
    # A later numbered caption starts a separate source region.
    frames.sort(key=lambda f:f[2])
    for i, (_, _, _, rules) in enumerate(frames[:-1]):
        rules[:] = [r for r in rules if _level(r) < frames[i + 1][2]]
    return frames


def _cell_fields(line, edges):
    cells = [[] for _ in edges[1:]]
    for ch in line.chars:
        if not ch['text'].strip():
            continue
        center = (ch['x0'] + ch['x1']) / 2
        at = bisect_right(edges, center) - 1
        if not 0 <= at < len(cells) or ch['x0'] < edges[at] - 1 or ch['x1'] > edges[at + 1] + 1:
            raise ValueError('A field crosses a proposed column.')
        cells[at].append(ch)
    return cells


def _heading_edges(line, left, right, *, empty_corner):
    fields = _fields(line.chars, line.size * 1.5)
    if not 1 <= len(fields) <= 24:
        raise ValueError('Unverified printed column headings.')
    if empty_corner:
        if fields[0][0] - left < 3 * line.size:
            raise ValueError('The stub heading is not blank.')
        fields.insert(0, [left, left])
    elif abs(fields[0][0] - left) > .5 * line.size:
        raise ValueError('The row identifier column is unverified.')
    return [left, *((a[1] + b[0]) / 2 for a, b in zip(fields, fields[1:])), right]


def _record_edges(lines, left, right):
    """A headerless panel needs identical, aligned field starts in every record."""
    extents = None
    for line in lines:
        fields = _fields(line.chars, 1.5 * line.size)
        if extents is None:
            extents = [f.copy() for f in fields]
            first = [f[0] for f in fields]
        if (not 3 <= len(fields) <= 16 or len(fields) != len(extents)
                or any(abs(a[0] - x) > .5 * line.size for a, x in zip(fields, first))):
            raise ValueError('Ambiguous self-labeled fields.')
        for bound, field in zip(extents, fields):
            bound[0] = min(bound[0], field[0])
            bound[1] = max(bound[1], field[1])
    if any(b[0] - a[1] < lines[0].size for a, b in zip(extents, extents[1:])):
        raise ValueError('No common column gutter.')
    return [left, *((a[1] + b[0]) / 2 for a, b in zip(extents, extents[1:])), right]


class _Frame:
    def __init__(self, page, number, caption_top, rules, column_headers=None, row_headers=None):
        self.page = page
        self.number = number
        self.column_headers = column_headers
        self.row_headers = row_headers
        self.rules = rules
        self.left, self.right = rules[0][0], rules[0][2]
        # Use the visible margin around the ruling so overhanging character
        # boxes remain available for the ownership check.
        bounds = (self.left - 1, caption_top - .1, self.right + 1, rules[-1][3])
        chars = table_characters(page, bounds)
        self.lines = physical_math_lines(chars)
        self.levels = [_level(r) for r in rules]
        self.bands = [[] for _ in rules[:-1]]
        self.caption = []
        for line in self.lines:
            idx = bisect_right(self.levels, line.y) - 1
            if idx < 0:
                self.caption.append(line)
            elif idx < len(self.bands):
                self.bands[idx].append(line)
        if not self.caption or any(not b for b in self.bands):
            raise ValueError('Incomplete text between rules.')
        self.bars = {}
        self.images = page.images

    def text(self, line, chars=None):
        chars = line.chars if chars is None else chars
        return render_math(chars, line, [self.bars[id(c)] for c in chars if id(c) in self.bars])

    def bind_images(self):
        used = set(self.rules)
        caption_top = min(c['top'] for c in self.caption[0].chars)
        for im in self.images:
            box = _image_box(im)
            if not (box[0] < self.right and box[2] > self.left and
                    box[1] < self.levels[-1] and box[3] > caption_top):
                continue
            if not (im.get('imagemask') and im.get('bits') == 1 and im['srcsize'] == (1, 1)
                    and 0 < box[3] - box[1] <= 1):
                raise ValueError('Artwork overlaps the table.')
            # A stencil normally paints zero bits; a reversed Decode array
            # paints one bits. Ignore neither a white gap nor a larger image.
            stream = im['stream']
            decode = stream.attrs.get('Decode', stream.attrs.get('D', [0, 1]))
            data = stream.get_data()
            if (not data or data[1:].strip() or decode not in ([0, 1], [1, 0])
                    or bool(data[0] & 128) != (decode == [1, 0])):
                raise ValueError('A horizontal mark could not be verified as a painted stencil.')
            if box in used:
                continue
            owners = [c for line in self.lines for c in line.chars if c['text'].isalnum() and
                      len(c['text']) == 1 and c['size'] >= .94 * line.size and
                      -.15 * line.size <= c['top'] - box[3] <= .55 * line.size and
                      min(c['x1'], box[2]) - max(c['x0'], box[0]) > .5 * max(box[2] - box[0], c['x1'] - c['x0'])]
            if len(owners) != 1 or id(owners[0]) in self.bars:
                raise ValueError('A drawn accent could not be assigned uniquely.')
            self.bars[id(owners[0])] = box

    def grid(self, line, edges):
        return [self.text(line, chars) for chars in _cell_fields(line, edges)]

    def _validate_records(self, head, rows, heading, records, edges, kind):
        width = len(edges) - 1
        vals = [[_plain(v).strip() for v in row] for row in rows]
        if not rows or (head and (not all(head[1:]) or len(set(head[1:])) != width - 1)):
            raise ValueError('Incomplete table headings or records.')
        starts = [i for i, row in enumerate(vals) if row[0]]
        grouped = kind in ('indexed', 'parameters')
        if grouped:
            if not head or head[0] or len(starts) < 2 or starts[0] != 0 or len({vals[i][0] for i in starts}) != len(starts):
                raise ValueError('The scope of the compound labels is unclear.')
            if not all(vals[i][0][0].isalpha() for i in starts):
                raise ValueError('The group labels are ambiguous.')
            if kind == 'indexed':
                for a, b in zip(starts, [*starts[1:], len(rows)]):
                    if [v[1] for v in vals[a:b]] != [str(i) for i in range(1, b - a + 1)]:
                        raise ValueError('The index does not restart with the group.')
                if width < 4 or not all(numeric_field(v[2]) for v in vals):
                    raise ValueError('The indexed records lack numeric anchors.')
            elif not all(any(v[1:]) and all('=' in x for x in v[1:] if x) for v in vals):
                raise ValueError('The parameter fields are ambiguous.')
        elif kind == 'assignments':
            if (len(rows) < 2 or len(set(v[0] for v in vals)) != len(rows) or
                    any(not v[0].endswith(':') or not all('=' in x for x in v[1:]) for v in vals)):
                raise ValueError('The assignments do not label their values.')
            expressions = [v.split('=', 1)[0].strip() for v in vals[0][1:]]
            if (not all(expressions) or len(set(expressions)) != len(expressions) or
                    any([v.split('=', 1)[0].strip() for v in row[1:]] != expressions for row in vals[1:])):
                raise ValueError('The repeated assignment fields do not agree.')
        else:
            # Numeric entries must align to their own printed coefficient.
            header_fields = _cell_fields(heading, edges)
            centers = [(min(c['x0'] for c in field) + max(c['x1'] for c in field)) / 2
                       for field in header_fields[1:]]
            for line in records:
                for field, center in zip(_cell_fields(line, edges)[1:], centers):
                    if field and not (min(c['x0'] for c in field) - line.size <= center <=
                                      max(c['x1'] for c in field) + line.size):
                        raise ValueError('A coefficient is detached from its column label.')
            labels = [re.fullmatch(r'([^\W\d_]\w*)\s*=\s*(\d+)', v[0]) for v in vals]
            if (not all(labels) or len({m[1] for m in labels}) != 1 or
                    [int(m[2]) for m in labels] != list(range(int(labels[0][2]), int(labels[0][2]) + len(rows))) or
                    not all(any(v[1:]) and all(numeric_field(x) for x in v[1:] if x) for v in vals)):
                raise ValueError('The indexed coefficient rows cannot be verified.')
            series = BeautifulSoup(head[0], 'html.parser').find_all('msubsup')
            if len(series) != 1 or series[0].find_all(recursive=False)[1].text != labels[0][1]:
                raise ValueError('The row index does not match the coefficient series.')
        return starts

    def panel(self, start, end, captions, notes, heading, records, edges, kind, name):
        head = self.grid(heading, edges) if heading else []
        rows = [self.grid(line, edges) for line in records]
        width = len(edges) - 1
        starts = self._validate_records(head, rows, heading, records, edges, kind)
        grouped = kind in ('indexed', 'parameters')
        printed_rows = len(rows) + bool(head)
        if self.column_headers is False:
            leading_data, head = head, []
        else:
            leading_data = []
            if self.column_headers is True and not head:
                head = rows.pop(0)
        use_row_labels = self.row_headers is not False
        prefix = f'ruled-p{self.page.page_number}-t{self.number}-s{start}'
        title = ' '.join(self.text(l) for l in captions)
        label = escape(name, quote=True)
        note_ids = [f'{prefix}-note{i + 1}' for i in range(len(notes))]
        description = ' aria-describedby="' + ' '.join(note_ids) + '"' if note_ids else ''
        out = [f'<div class="table-scroll" tabindex="0" role="region" aria-label="{label}">',
               f'<table id="{prefix}" aria-label="{label}"{description} data-reader-headers-repaired="" data-ruled-panel="">',
               f'<caption id="{prefix}-title">{title}']
        for note_id, line in zip(note_ids, notes):
            out.append(f'<span id="{note_id}" style="display:block">{self.text(line)}</span>')
        out.append('</caption>')
        if head:
            out.append('<thead><tr>')
            for j, value in enumerate(head):
                tag = 'th' if value else 'td'
                scope = ' scope="col"' if value else ''
                context = f' aria-label="{label}"' if kind == 'coefficients' and j == 0 else ''
                out.append(f'<{tag} id="{prefix}-c{j}"{scope}{context}>{value}</{tag}>')
            out.append('</tr></thead>')
        out.append('<tbody>')
        if leading_data:
            out.append('<tr>' + ''.join(f'<td>{value}</td>' for value in leading_data) + '</tr>')
        group_id = None
        for i, row in enumerate(rows):
            if grouped and i in starts:
                if i or leading_data:
                    out.append('</tbody><tbody>')
                group_id = f'{prefix}-g{i}' if use_row_labels else None
            out.append('<tr>')
            for j, value in enumerate(row):
                role = None
                if use_row_labels:
                    if grouped and j == 0 and value:
                        role = 'rowgroup'
                    elif (not grouped and j == 0) or (kind == 'indexed' and j == 1):
                        role = 'row'
                cell_id = group_id if role == 'rowgroup' else f'{prefix}-r{i}c{j}'
                refs = [f'{prefix}-c{j}'] if head and head[j] else []
                if group_id and role != 'rowgroup':
                    refs.append(group_id)
                if use_row_labels and kind == 'indexed' and j >= 2:
                    refs.append(f'{prefix}-r{i}c1')
                if use_row_labels and not grouped and j > 0:
                    refs.append(f'{prefix}-r{i}c0')
                if head and kind == 'coefficients' and j > 0:
                    refs.append(f'{prefix}-c0')
                attrs = f' id="{cell_id}"'
                if role:
                    attrs += f' scope="{role}"'
                if refs:
                    attrs += ' headers="' + ' '.join(refs) + '"'
                tag = 'th' if role else 'td'
                out.append(f'<{tag}{attrs}>{value}</{tag}>')
            out.append('</tr>')
        out.append('</tbody></table></div>')
        html = ''.join(out)
        source = [c for l in [*captions, *notes, *([heading] if heading else []), *records] for c in l.chars]
        raw = inventory(''.join(c['text'] for c in source))
        bar_boxes = [self.bars[id(c)] for c in source if id(c) in self.bars]
        if inventory(_plain(html)) != raw + Counter({'\u0305':len(bar_boxes)}):
            raise ValueError('The rendered panel does not account for the source text and overbars.')
        codes = {}
        for c in source:
            if 'decoded_char_code' in c:
                key = (c['fontname'].split('+')[-1], c['decoded_char_code'])
                if key in codes and codes[key] != c['text']:
                    raise ValueError('Conflicting symbol encodings.')
                codes[key] = c['text']
        top = min(c['top'] for l in self.caption for c in l.chars) if start == 0 else self.levels[start]
        box = (self.left - 1, top - 2 if start == 0 else top, self.right + 1, self.levels[end])
        return SectionPanel(box, self.rules[start:end + 1] + bar_boxes, html, name, printed_rows, width, raw, codes)

    def parse(self, previous):
        panels = []
        index = 0
        letter = previous.letter if previous else ''
        title = previous.title if previous else ''
        remaining = list(previous.remaining) if previous else []
        coefficients = bool(previous and previous.coefficients)
        group = ''
        while index < len(self.bands):
            band = self.bands[index]
            opening = self.caption if index == 0 else []
            heading = self.text(band[0]) if len(band) == 1 else ''
            marker = _PART.match(_plain(heading))
            if marker:
                expected = chr(ord(letter) + 1) if letter else 'a'
                if marker[1].lower() != expected or index + 1 >= len(self.bands):
                    raise ValueError('A lettered section is missing or out of sequence.')
                letter, title = expected, marker[2]
                name = f'Table {self.number}({letter}) {title}'
                body = self.bands[index + 1]
                first_fields = _fields(body[0].chars, body[0].size * 1.5)
                first_stub = [c for c in body[0].chars if c['x0'] < first_fields[0][1]]
                if len(first_fields) >= 3 and _plain(self.text(body[0], first_stub)).strip().endswith(':'):
                    edges = _record_edges(body, self.left, self.right)
                    panel = self.panel(index, index + 2, [*opening, *band], [], None, body, edges, 'assignments', name)
                    coefficients = False
                    end = index + 2
                else:
                    if (index + 3 >= len(self.bands) or len(self.bands[index + 2]) != 1
                            or not any('=' in self.text(line) for line in body)):
                        raise ValueError('The explanatory and data bands could not be verified.')
                    columns, records = self.bands[index + 2][0], self.bands[index + 3]
                    edges = _heading_edges(columns, self.left, self.right, empty_corner=True)
                    fields = [self.grid(row, edges) for row in records]
                    indexed = all(_plain(row[1]).isdigit() for row in fields)
                    kind = 'indexed' if indexed else 'parameters'
                    end = index + 4
                    panel = self.panel(index, end, [*opening, *band], body, columns, records, edges, kind, name)
                    remaining = [_plain(row[0]) for row in fields if row[0]]
                    coefficients = not indexed
                group = ''
            elif coefficients:
                new_group = _plain(heading)
                captions = list(opening)
                start = index
                if remaining and new_group == remaining[0]:
                    group = remaining.pop(0)
                    captions.extend(band)
                    start += 1
                if not group or start >= len(self.bands):
                    raise ValueError('The coefficient table group is ambiguous.')
                header_band = self.bands[start]
                columns = header_band[0]
                if len(header_band) > 1:
                    records, end = header_band[1:], start + 1
                elif start + 1 < len(self.bands):
                    records, end = self.bands[start + 1], start + 2
                else:
                    raise ValueError('The coefficient table has no data.')
                edges = _heading_edges(columns, self.left, self.right, empty_corner=False)
                if len(edges) < 3:
                    raise ValueError('Coefficient columns are missing.')
                variable = self.grid(columns, edges)[0]
                if '<msubsup>' not in variable:
                    raise ValueError('The header lacks a verified indexed series.')
                name = f'Table {self.number}({letter}) {group}, ' + _script_name(variable)
                panel = self.panel(index, end, captions, [], columns, records, edges, 'coefficients', name)
            else:
                raise ValueError('Unrecognized table section.')
            panels.append(panel)
            index = end
        return panels, _Context(self.number, letter, title, coefficients, self.left, self.right, tuple(remaining))


def _script_name(html):
    soup = BeautifulSoup(html, 'html.parser')
    for math in soup.select('msubsup'):
        base, lower, upper = math.find_all(recursive=False)
        math.replace_with(f'{base.text} subscript {lower.text} superscript {upper.text}')
    return soup.get_text()


def _parse_page(page, depth, column_headers=None, row_headers=None):
    results, context = [], None
    frames = _frames(page)
    counts = Counter(number for number, _, _, _ in frames)
    for number, continued, caption_top, rules in frames:
        context = None  # A later numbered caption ends the preceding continuation chain.
        if counts[number] != 1 or len(rules) < 3:
            continue
        previous = None
        if continued:
            i = page.page_number - 2
            if depth >= 8 or not 0 <= i < len(page.pdf.pages) or page.pdf.pages[i].page_number != page.page_number - 1:
                continue
            _, previous = _parse_page(page.pdf.pages[i], depth + 1)
            if (not previous or previous.number != number or abs(previous.left - rules[0][0]) > 2 or
                    abs(previous.right - rules[0][2]) > 2):
                continue
        # An ordinary numbered table with no internally ruled part label should
        # continue down the established detector path.
        if not continued:
            region = page.within_bbox((max(page.bbox[0], rules[0][0] - 1), _level(rules[0]),
                                       min(page.bbox[2], rules[0][2] + 1), _level(rules[1])))
            if not _PART.match(region.extract_text(x_tolerance_ratio=.15).strip()):
                continue
        try:
            frame = _Frame(page, number, caption_top, rules, column_headers, row_headers)
            frame.bind_images()
            panels, context = frame.parse(previous)
            results.extend(panels)
        except (ValueError, PDFException):
            context = None  # Keep the original source and try existing detectors.
    return results, context


def section_panels(page, *, column_headers=None, row_headers=None):
    """Return only complete, independently ruled sections anchored to a numbered table."""
    return _parse_page(page, 0, column_headers, row_headers)[0]
