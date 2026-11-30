"""Conservative local grid-table extraction; ambiguous layouts remain source text."""
import re
from content_accessibility_utility_on_aws.table_resolution.header_policy import established_column_headers


def contains(outer, inner, tolerance=1):
    return (inner[0] >= outer[0] - tolerance and inner[1] >= outer[1] - tolerance
            and inner[2] <= outer[2] + tolerance and inner[3] <= outer[3] + tolerance)


def _assign_lines(box, rows, lines):
    """A visible source line can be replaced only when exactly one cell owns it."""
    buckets = [[[] for _ in row.cells] for row in rows]
    positions = [(cell, bucket) for row, buckets_in_row in zip(rows, buckets)
                 for cell, bucket in zip(row.cells, buckets_in_row)]
    consumed = set()
    for line in lines:
        b = line['bbox']
        if not (b[0] < box[2] and b[2] > box[0] and b[1] < box[3] and b[3] > box[1]):
            continue
        if not contains(box, b):
            raise ValueError('Text crosses the detected table boundary.')
        owners = [bucket for cell, bucket in positions if contains(cell, b)]
        if len(owners) != 1:
            raise ValueError('Text cannot be assigned to exactly one detected cell.')
        if id(line) in consumed:
            raise ValueError('A source line occurs more than once in the detected table.')
        owners[0].append(line)
        consumed.add(id(line))
    return buckets, consumed


def extract_tables(page, blocks, render_line, exclude=(), reserved_lines=()):
    replacements, entries = [], []
    captions = [b for b in blocks if 'lines' in b and re.match(
        r'^Table\s+\d+\b', ' '.join(s['text'] for l in b['lines'] for s in l['spans']).strip(), re.I)]
    try:
        tables = page.find_tables().tables
    except Exception:
        return [], [{'status': 'detection_failed', 'reason': 'Local table detection failed.'}]
    used_lines = set(reserved_lines)
    source_lines = [line for block in blocks for line in block.get('lines', [])
                    if any(span['text'].strip() for span in line['spans'])]
    for table in tables:
        box = table.bbox
        if any(box[0] < b[2] and box[2] > b[0] and box[1] < b[3] and box[3] > b[1] for b in exclude):
            continue
        reason = None
        rows = table.rows
        if len(rows) < 2 or table.col_count < 2 or any(
                len(row.cells) != table.col_count or any(cell is None for cell in row.cells)
                for row in rows):
            reason = 'Merged or incomplete cells require review.'
        overlapping = [b for b in blocks if contains(box, b['bbox'])]
        if any(b.get('image') for b in overlapping):
            reason = 'Images within cells require review.'
        # Vector figures inside cells cannot be reconstructed as text.
        for drawing in page.get_drawings():
            rect = drawing['rect']
            if contains(box, rect) and any(item[0] == 'c' for item in drawing['items']):
                reason = 'Vector artwork within cells requires review.'
        if not reason:
            try:
                assigned, consumed = _assign_lines(box, rows, source_lines)
            except ValueError as error:
                reason = str(error)
            else:
                if not used_lines.isdisjoint(consumed):
                    reason = 'Overlapping table candidates contain the same source text.'
        cell_rows = []
        if not reason:
            fonts = [[], []]
            labels = []
            for row_index, row in enumerate(assigned):
                cells = []
                for lines in row:
                    spans = [s for line in lines for s in line['spans'] if s['text'].strip()]
                    fonts[min(1, row_index)].extend('bold' in span.get('font', '').lower() for span in spans)
                    if row_index == 0:
                        labels.append(' '.join(span['text'] for span in spans))
                    cells.append(' '.join(render_line(line) for line in sorted(lines, key=lambda l: l['bbox'][1])))
                cell_rows.append(cells)
            if not established_column_headers(labels, *(sum(f)/max(1,len(f)) for f in fonts)):
                reason = 'Column header semantics are uncertain.'
        if reason:
            entries.append({'status': 'needs_review', 'bbox': list(box), 'reason': reason})
            continue
        nearby = [b for b in captions
                  if all(id(line) not in used_lines and id(line) not in consumed for line in b['lines'])
                  and 0 <= box[1] - b['bbox'][3] <= 60
                  and b['bbox'][0] >= box[0] - 5 and b['bbox'][2] <= box[2] + 5]
        caption = ''
        if nearby:
            block = min(nearby, key=lambda b: box[1] - b['bbox'][3])
            consumed.update(id(line) for line in block['lines'])
            caption = '<caption>' + ' '.join(render_line(l) for l in block['lines']) + '</caption>'
        html = '<table>' + caption + '<thead data-local-inferred=""><tr>' + ''.join(
            '<th scope="col">' + value + '</th>' for value in cell_rows[0]) + '</tr></thead><tbody>'
        html += ''.join('<tr>' + ''.join('<td>' + value + '</td>' for value in row) + '</tr>' for row in cell_rows[1:])
        html += '</tbody></table>'
        used_lines.update(consumed)
        replacements.append({'bbox': box, 'table_html': html, 'consumed': consumed})
        entries.append({'status': 'structured_needs_review', 'bbox': list(box),
                        'rows': len(rows), 'columns': table.col_count})
    for block in captions:
        if used_lines.isdisjoint(map(id, block['lines'])):
            title = ' '.join(s['text'] for l in block['lines'] for s in l['spans'])
            entries.append({'status': 'needs_review', 'caption': title,
                            'reason': 'Caption found without a confidently structured table.'})
    return replacements, entries
