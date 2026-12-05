"""Local reading view built from detected cells and the PDF's text layer."""
from bisect import bisect_right
from collections import Counter
from html import escape

from pdfplumber.utils import extract_words

from .cell_text import OVERBARS, fold_overbars, render_cell
from .header_policy import captioned_comparison, inferred_header_rows, validate_printed_header
from .grouped_grid import repair_grouped_columns, repair_grouped_rows
from .grouped_headers import grouped_header_plan
from .multipart_headers import render_multipart_table
from .printed_rules import PrintedHeader
from .wrapped_rows import repair_wrapped_rows


def assign_characters(table, characters):
    """Assign each intersecting glyph once, rejecting uncertain ownership."""
    groups = {cell['id']: [] for cell in table['cells']}
    slots = {}
    for cell in table['cells']:
        for row in range(cell['row'], cell['row'] + cell['row_span']):
            for column in range(cell['column'], cell['column'] + cell['column_span']):
                if (row, column) in slots:
                    raise ValueError('Multiple cells occupy the same grid position.')
                slots[row, column] = cell
    left, top, right, bottom = table['bbox']
    overhanging_marks = set()
    owned_chars = []
    owner_by_char = {}
    for char in characters:
        if not char.get('text'):
            continue
        x0, y0, x1, y1 = (char[k] for k in ('x0', 'top', 'x1', 'bottom'))
        if x1 <= left or x0 >= right or y1 <= top or y0 >= bottom:
            continue
        cx, cy = (x0 + x1) / 2, (y0 + y1) / 2
        cell = slots.get((bisect_right(table['y_boundaries'], cy)-1,
                          bisect_right(table['x_boundaries'], cx)-1))
        if cell is None and not char['text'].strip():
            continue
        if cell is None:
            raise ValueError('Text crosses the outside boundary or has ambiguous cell ownership.')
        a, b, c, d = cell['bbox']
        if char['text'].strip() and (x0 < a - 1 or y0 < b - 1 or x1 > c + 1 or y1 > d + 1):
            # Only an accent projecting above its own row can be resolved later.
            # A crossed column, outer edge, or ordinary character still rejects the grid.
            if (char['text'] in OVERBARS and top < b and y0 < b - 1
                    and a <= x0 and x1 <= c and y1 <= d):
                overhanging_marks.add(id(char))
            else:
                raise ValueError('A detected cell boundary crosses a character. Review the source table.')
        groups[cell['id']].append(char)
        owned_chars.append(char)
        owner_by_char[id(char)] = cell['id']
    if not any(char['text'].strip() for chars in groups.values() for char in chars):
        raise ValueError('This table has no usable PDF text layer. A transcription is needed.')
    # A divider can fall between two glyphs in one word. Check touching glyphs
    # with a tight rounding tolerance so nearby, separately spaced fields survive.
    for word in extract_words(owned_chars, return_chars=True, x_tolerance=0.1, y_tolerance=0.1):
        if len({owner_by_char[id(char)] for char in word['chars']}) > 1:
            raise ValueError('A detected cell boundary splits a word. Review the source table.')
    for key, chars in groups.items():
        groups[key], attached = fold_overbars(chars)
        overhanging_marks.difference_update(attached)
    if overhanging_marks:
        raise ValueError('A detected cell boundary crosses an unattached accent. Review the source table.')
    return groups


def _glyph_inventory(chars):
    return Counter((c['text'], c['x0'], c['top'], c['x1'], c['bottom']) for c in chars)


def _render_lines(lines, assigned):
    # Reassignment against the repaired grid must account for the exact same
    # glyphs and placements as the proposed physical lines of this cell.
    if _glyph_inventory(c for line in lines for c in line) != _glyph_inventory(assigned):
        raise ValueError('Wrapped lines do not account for every assigned glyph.')
    parts = [render_cell(line) for line in lines]
    return ' '.join(text for text, _ in parts), ' '.join(markup for _, markup in parts)


def table_html(table, characters, page_number, header_rows=None, row_headers=False, *, printed_header=False):
    groups = assign_characters(table, characters)
    wrapped = {}
    split_records = False
    multipart = table.get('multipart_layout')
    if multipart:
        for key, cuts in table['multipart_line_cuts'].items():
            lines = [[] for _ in range(len(cuts) + 1)]
            for ch in groups[key]:
                center = (ch['top'] + ch['bottom']) / 2
                lines[bisect_right(cuts, center)].append(ch)
            if any(not any(ch['text'].strip() for ch in line) for line in lines):
                raise ValueError('A multipart cell contains an unsupported line break.')
            wrapped[key] = lines
    elif printed_header:
        corrected = repair_grouped_columns(table, groups)
        if corrected is not table:
            table = corrected
            groups = assign_characters(table, characters)
        corrected = repair_grouped_rows(table, groups)
        if corrected is not table:
            table = corrected
            split_records = True
            groups = assign_characters(table, characters)
        table, wrapped = repair_wrapped_rows(table, groups)
        if wrapped:
            groups = assign_characters(table, characters)
    prefix = table['id']
    rendered = {key: _render_lines(wrapped[key], chars) if key in wrapped else render_cell(chars)
                for key, chars in groups.items()}
    if multipart and header_rows is None:
        return render_multipart_table(table, rendered, groups, printed_header,
                                      row_headers=row_headers is not False)
    values = {key: text for key, (text, _) in rendered.items()}
    cells = sorted(table['cells'], key=lambda c: (c['row'], c['column']))
    printed = printed_header if isinstance(printed_header, PrintedHeader) else None
    comparison = bool(printed and captioned_comparison(cells, values, printed.caption))
    grouping = grouped_header_plan(table, cells, values, printed, verified_record_rows=split_records)
    infer_headers = header_rows is None
    if infer_headers and split_records and grouping is None:
        raise ValueError('The split records could not be associated with their group labels.')
    if infer_headers:
        if printed_header:
            header_rows = validate_printed_header(table, cells, values, groups, wrapped=wrapped,
                                                  comparison=comparison, grouped=grouping is not None)
        else:
            header_rows = inferred_header_rows(cells, values, groups)
    if not 0 <= header_rows < table['row_count']:
        raise ValueError('The selected header count must leave at least one body row.')
    for cell in table['cells']:
        if cell['row'] < header_rows < cell['row'] + cell['row_span']:
            raise ValueError('A merged cell crosses the selected header/body boundary.')
    columns = [c for c in cells if c['row'] < header_rows]
    # Explicit first-column settings retain their normal meaning.
    if row_headers is not None or header_rows != 1:
        grouping = None
    if row_headers is None:
        first = next((c for c in columns if c['column'] == 0 and c['column_span'] == 1), None)
        row_headers = bool(not grouping and first and (comparison or values[first['id']].strip().casefold() in
                                      {'gene', 'compound', 'name', 'identifier', 'id'}))
    row_labels = [c for c in cells if row_headers and c['row'] >= header_rows
                  and c['column'] == 0 and c['column_span'] == 1]
    sections = [c for c in cells if c['row'] >= max(1, header_rows) and c['column'] == 0
                and c['column_span'] == table['column_count'] and c['row_span'] == 1]
    header_ids = {c['id'] for c in columns + row_labels + sections if values[c['id']].strip()}
    group_headers = set(grouping.starts.values()) if grouping else set()
    identifier_headers = {key for keys in grouping.row_headers.values() for key in keys} if grouping else set()
    header_ids.update(group_headers | identifier_headers)
    label = f'Table on PDF page {page_number}'
    status = 'data-reader-headers-repaired=""' if header_rows else 'data-local-header-status="unconfirmed"'
    caption_html = f'{label} · {table["column_count"]} columns'
    if printed:
        caption_html = printed.caption_html or escape(printed.caption)
    result = [f'<div class="table-scroll" style="overflow-x:auto" role="region" tabindex="0" aria-labelledby="{prefix}-title">',
              f'<table {status}><caption id="{prefix}-title">{caption_html}</caption>']
    if header_rows:
        result.append('<thead data-local-inferred="">' if infer_headers else '<thead>')
    else:
        result.append('<tbody>')
    section_starts = {c['row'] for c in sections}
    if grouping:
        section_starts.update(grouping.starts)
    for row in range(table['row_count']):
        if header_rows and row == header_rows:
            result.append('</thead><tbody>')
        elif row > header_rows and row in section_starts:
            result.append('</tbody><tbody>')
        result.append('<tr>')
        for cell in (c for c in cells if c['row'] == row):
            key = cell['id']
            is_header = key in header_ids
            tag = 'th' if is_header else 'td'
            attrs = [f'id="{prefix}-{key}"', f'rowspan="{cell["row_span"]}"',
                     f'colspan="{cell["column_span"]}"']
            if cell in columns and is_header and cell['column_span'] == 1:
                attrs.append('scope="col"')
            elif key in group_headers:
                attrs.append('scope="rowgroup"')
            elif key in identifier_headers or (cell in row_labels and is_header):
                attrs.append('scope="row"')
            refs = [c for c in columns if c['row'] < row and
                    max(c['column'], cell['column']) < min(c['column'] + c['column_span'],
                                                         cell['column'] + cell['column_span'])]
            if row >= header_rows and cell not in sections:
                refs += [c for c in row_labels if c['row'] <= row < c['row'] + c['row_span']]
                preceding = [c for c in sections if c['row'] < row]
                refs += preceding[-1:]
            refs = [c['id'] for c in refs if c['id'] != key and c['id'] in header_ids]
            if grouping and row >= header_rows and key not in group_headers:
                refs.append(grouping.group_for_row[row])
                if key not in identifier_headers and cell['column'] > 0:
                    refs.extend(grouping.row_headers[row])
            refs = [f'{prefix}-{ref}' for ref in refs]
            if refs:
                attrs.append(f'headers="{" ".join(refs)}"')
            if cell in sections:
                attrs.append('class="table-section"')
                if is_header:
                    attrs.append('scope="rowgroup"')
            result.append(f'<{tag} {" ".join(attrs)}>{rendered[key][1]}</{tag}>')
        result.append('</tr>')
    result.append('</tbody></table></div>')
    return ''.join(result)
