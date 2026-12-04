"""Associate the header tiers and sections of a captioned multipart comparison grid."""
from html import escape
import re
from statistics import median

from .header_policy import COMPARISON_AXES


def _grid_rows(table):
    rows = [[] for _ in range(table['row_count'])]
    for cell in sorted(table['cells'], key=lambda c: (c['row'], c['column'])):
        if not 0 <= cell['row'] < len(rows):
            raise ValueError('A multipart cell lies outside its row grid.')
        rows[cell['row']].append(cell)
    for row in rows:
        column = 0
        for cell in row:
            if cell['column'] != column or cell['column_span'] < 1 or cell['row_span'] != 1:
                raise ValueError('The multipart grid has ambiguous spans.')
            column += cell['column_span']
        if column != table['column_count']:
            raise ValueError('A multipart row does not cover the grid.')
    return rows


def _order_pair(label, continuation, rendered, groups):
    """Verify an inline qualifier whose following label aligns to the suffix after the colon."""
    text, _, suffix = rendered[label['id']][0].strip().partition(':')
    if not text or not suffix.strip() or ':' in suffix:
        return None
    first = [c for c in groups[label['id']] if c['text'].strip()]
    next_line = [c for c in groups[continuation['id']] if c['text'].strip()]
    colons = [c for c in first if c['text'] == ':']
    if len(colons) != 1 or not next_line:
        return None
    after = [c for c in first if c['x0'] >= colons[0]['x1'] - .1]
    if not after:
        return None
    start = min(c['x0'] for c in first)
    suffix_start = min(c['x0'] for c in after)
    following = min(c['x0'] for c in next_line)
    size = median(c['size'] for c in first)
    if suffix_start - start < size or abs(suffix_start - following) > .65 * size:
        return None
    return text.strip() + ': ' + ' '.join(rendered[continuation['id']][0].split())


def _body_sections(rows, width, rendered, groups):
    """Keep a printed section and its qualifiers within their own records."""
    sections = [i for i, row in enumerate(rows[2:], 2) if row[0]['column_span'] == width]
    if not sections or sections[0] != 2:
        raise ValueError('The model table needs an identifiable first body section.')
    starts = set(sections)
    owners, accessible_names = {}, {}
    for start, end in zip(sections, [*sections[1:], len(rows)]):
        if end <= start + 1:
            raise ValueError('An empty model-table section needs review.')
        heading = rows[start][0]
        limit = end
        pos = start + 1
        pairs = []
        qualifiers = set()
        terms = set()
        while pos + 1 < end:
            current, following = rows[pos][0], rows[pos+1][0]
            name = _order_pair(current, following, rendered, groups)
            if name is None:
                break
            prefix, _, metric = rendered[current['id']][0].partition(':')
            qualifiers.add(prefix.strip())
            terms.add((metric.strip(), rendered[following['id']][0].strip()))
            pairs.append((following['id'], name))
            pos += 2
        if pairs:
            if len(pairs) < 2 or len(terms) != 1 or len(qualifiers) != len(pairs):
                raise ValueError('The repeated model qualifiers are ambiguous.')
            accessible_names.update(pairs)
            if pos < end:
                # A return to the section's left margin after the sequence of
                # qualified pairs ends it. Later counts are independent records.
                ink = groups[heading['id']]
                origin = min(c['x0'] for c in ink if c['text'].strip())
                tolerance = .5 * median(c['size'] for c in ink if c['text'].strip())
                for row in rows[pos:end]:
                    cell = row[0]
                    text = rendered[cell['id']][0]
                    left = min(c['x0'] for c in groups[cell['id']] if c['text'].strip())
                    if abs(left-origin) > tolerance or ':' in text or len(text.split()) < 2:
                        raise ValueError('The end of an indented model group is ambiguous.')
                limit = pos
                starts.add(pos)
        for i in range(start + 1, limit):
            owners[i] = heading['id']
    return starts, owners, accessible_names


def render_multipart_table(table, rendered, groups, printed, *, row_headers=True):
    """Serialize the source grid once, with explicit local HTML header IDs for each value."""
    if not printed or printed.overlaps_artwork:
        raise ValueError('Multipart headers need a verified printed frame and caption.')
    layout = table['multipart_layout']
    rows = _grid_rows(table)
    width = table['column_count']
    if width < 3 or len(rows) < 4:
        raise ValueError('A multipart comparison needs labeled data columns and body records.')
    upper, lower = rows[:2]
    if len(lower) != width or any(not rendered[c['id']][0].strip() for c in upper + lower):
        raise ValueError('A multipart column heading is missing.')
    if any(not rendered[row[0]['id']][0].strip() for row in rows[2:]):
        raise ValueError('A multipart row is missing its parameter label.')
    labels = [' '.join(rendered[c['id']][0].split()) for c in lower[1:]]
    if layout == 'comparison':
        if len(upper) != 1 or len(set(labels)) != len(labels) or not all(label[0].isalpha() for label in labels):
            raise ValueError('The ruled comparison has ambiguous entity headings.')
        section = ' '.join(rendered[upper[0]['id']][0].casefold().split())
        caption = ' '.join(printed.caption.casefold().split())
        axis = rendered[lower[0]['id']][0].strip().casefold()
        if (axis not in COMPARISON_AXES or
                not re.search(r'(?<!\w)' + re.escape(section) + r'(?!\w)', caption)):
            raise ValueError('The caption and column descriptor do not establish the comparison headings.')
        if any(len(row) != width for row in rows[2:]):
            raise ValueError('A comparison body row has an unexplained span.')
        starts, owners, names = set(), {}, {}
    elif layout == 'models':
        families = upper[1:]
        if (len(families) < 2 or upper[0]['column_span'] != 1
                or len({rendered[c['id']][0].strip() for c in families}) != len(families)):
            raise ValueError('The grouped entity headings are ambiguous.')
        model_labels = labels[:families[0]['column_span']]
        if (len(model_labels) < 2 or len(set(model_labels)) != len(model_labels)
                or any(labels[c['column']-1:c['column']-1+c['column_span']] != model_labels
                       for c in families)):
            raise ValueError('The subordinate model headings must repeat within each printed group.')
        footer = table['multipart_footer_row']
        if (not 2 < footer < len(rows) - 1 or rows[footer][0]['column_span'] != width
                or any(len(row) not in (1, width) for row in rows[2:footer])
                or any(len(row) != 2 or row[0]['column_span'] != 1 for row in rows[footer+1:])):
            raise ValueError('The common parameters do not occupy a distinct spanning section.')
        common_label = rendered[rows[footer][0]['id']][0]
        if not re.search(r'\b(?:common|shared)\b|\b(?:for|to) all\b', common_label, re.I):
            raise ValueError('The footer does not identify parameters shared by the specimens.')
        starts, owners, names = _body_sections(rows, width, rendered, groups)
    else:
        raise ValueError('Unsupported multipart header geometry.')

    prefix = escape(table['id'], quote=True)
    caption = printed.caption_html or escape(printed.caption)
    out = [f'<div class="table-scroll" style="overflow-x:auto" role="region" tabindex="0" '
           f'aria-labelledby="{prefix}-title"><table data-reader-headers-repaired="">'
           f'<caption id="{prefix}-title">{caption}</caption>']
    for c in upper:
        out.append(f'<colgroup span="{c["column_span"]}"></colgroup>')
    out.append('<thead>')
    upper_by_column = [c['id'] for c in upper for _ in range(c['column_span'])]
    for i, row in enumerate(rows):
        if i == 2:
            out.append('</thead><tbody>')
        elif i in starts:
            out.append('</tbody><tbody>')
        out.append('<tr>')
        for c in row:
            key, col, span = c['id'], c['column'], c['column_span']
            scope = None
            refs = []
            if i == 0:
                scope = 'colgroup' if span > 1 else 'col'
            elif i == 1:
                scope = 'row' if col == 0 else 'col'
                refs = [upper_by_column[col]]
                if col:
                    refs.append(lower[0]['id'])
            elif span == width:
                scope = 'rowgroup'
            else:
                if col == 0 and row_headers:
                    scope = 'row'
                elif span == 1:
                    refs.extend([upper_by_column[col], lower[col]['id']])
                if i in owners:
                    refs.append(owners[i])
                if col and row_headers:
                    refs.append(row[0]['id'])
            tag = 'th' if scope else 'td'
            attrs = [f'id="{prefix}-{escape(key, quote=True)}"']
            if span > 1:
                attrs.append(f'colspan="{span}"')
            if scope:
                attrs.append(f'scope="{scope}"')
            if refs:
                headers = ' '.join(f'{prefix}-{escape(ref, quote=True)}' for ref in refs)
                attrs.append(f'headers="{headers}"')
            if scope == 'row' and key in names:
                attrs.append(f'aria-label="{escape(names[key], quote=True)}"')
            out.append(f'<{tag} {" ".join(attrs)}>{rendered[key][1]}</{tag}>')
        out.append('</tr>')
    out.append('</tbody></table></div>')
    return ''.join(out)
