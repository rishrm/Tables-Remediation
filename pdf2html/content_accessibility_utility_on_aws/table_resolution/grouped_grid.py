"""Recover missing row and column dividers in a ruled table with repeated groups."""
from bisect import bisect_left, bisect_right
from statistics import median

from .cell_text import render_cell
from .grouped_headers import numeric_field
from .header_policy import COMPARISON_AXES
from .table_structure import structure_from_cells
from .wrapped_rows import physical_lines


def _fields(chars, gap):
    """Bounding intervals of horizontally separate ink runs on one physical line."""
    intervals = []
    for ch in sorted(chars, key=lambda c: c['x0']):
        if not ch['text'].strip():
            continue
        left, right = ch['x0'], ch['x1']
        if intervals and left - intervals[-1][1] <= gap:
            intervals[-1][1] = max(intervals[-1][1], right)
        else:
            intervals.append([left, right])
    return intervals


def _verified_cuts(column):
    """Each heading and every body row must independently show the same fields."""
    sizes = [c['size'] for c in column[0] if c['text'].strip()]
    if not sizes:
        return []
    size = median(sizes)
    gap = 1.5 * size
    heading = _fields(column[0], gap)
    if len(heading) < 2:
        return []
    extent = [interval.copy() for interval in heading]
    for chars in column:
        ink = [ch for ch in chars if ch['text'].strip()]
        if not ink or any(not ch['upright'] for ch in ink):
            return None
        # Multiple physical data lines might be wrapped content of one field.
        body_size = median(ch['size'] for ch in ink)
        baselines = [ch['bottom'] - .2 * ch['size'] for ch in ink if ch['size'] >= .9 * body_size]
        if max(baselines) - min(baselines) > .4 * body_size:
            return None
        fields = _fields(ink, gap)
        if len(fields) != len(heading):
            return None
        for bounds, observed, label in zip(extent, fields, heading):
            if abs(observed[0] - label[0]) > .5 * size:
                return None
            bounds[0] = min(bounds[0], observed[0])
            bounds[1] = max(bounds[1], observed[1])
    if any(right[0] - left[1] <= gap for left, right in zip(extent, extent[1:])):
        return None
    return [(left[1] + right[0]) / 2 for left, right in zip(extent, extent[1:])]


def _rectangular_grid(table, xs, ys):
    width, height = len(xs) - 1, len(ys) - 1
    if width * height > 65536:
        return table
    boxes = [(left, top, right, bottom) for top, bottom in zip(ys, ys[1:])
             for left, right in zip(xs, xs[1:])]
    grid = structure_from_cells(boxes, table['method'])
    if grid['row_count'] != height or grid['column_count'] != width:
        return table
    return dict(table, row_count=height, column_count=width, x_boundaries=grid['x_boundaries'],
                y_boundaries=grid['y_boundaries'], cells=grid['cells'])


def repair_grouped_columns(table, groups):
    """Refine an independently captioned and ruled grid; require repeated native gutters.

    The existing dividers, row count and outer bounds stay fixed. The caller
    rechecks glyph ownership on the resulting grid before publishing its cells.
    """
    width = table['column_count']
    cells = sorted(table['cells'], key=lambda c: (c['row'], c['column']))
    if (table['row_count'] < 4 or width < 3 or len(cells) != width * table['row_count']
            or any((cell['row'], cell['column']) != divmod(i, width)
                   or cell['row_span'] != 1 or cell['column_span'] != 1
                   for i, cell in enumerate(cells))):
        return table

    # A blank corner and sparse first-column group labels distinguish this
    # layout from continuous prose or a spanning title sitting above data.
    first_column = [any(c['text'].strip() for c in groups[cell['id']]) for cell in cells[::width]]
    if first_column[0] or not first_column[1] or sum(first_column) < 2 or all(first_column[1:]):
        return table

    cuts = []
    for index in range(1, width):
        column = [groups[cell['id']] for cell in cells[index::width]]
        verified = _verified_cuts(column)
        if verified is None:
            return table  # Inconsistent body support for a separated header.
        cuts.extend(verified)
    if not cuts:
        return table
    return _rectangular_grid(table, sorted(table['x_boundaries'] + cuts), table['y_boundaries'])


def _record_cuts(row, groups, size):
    """Prove that aligned lines within one detector row are separate records."""
    group, identifiers = [physical_lines(groups[cell['id']], size) for cell in row[:2]]
    if len(group) != 1 or len(identifiers) < 2:
        return None
    names = tuple(line.text for line in identifiers)
    if len(set(names)) != len(names) or any(not name.isalnum() or not name[0].isalpha() for name in names):
        return None
    if abs(group[0].baseline - identifiers[0].baseline) > .35 * size:
        return None

    # An identifier and at least two populated numeric columns must agree on
    # every record baseline. A sparse column is assigned only where it has ink.
    fields = [group, identifiers, *(physical_lines(groups[cell['id']], size) for cell in row[2:])]
    baselines = [line.baseline for line in identifiers]
    tolerance = .35 * size
    records = [[] for _ in identifiers]
    numeric_columns = set()
    for column, lines in enumerate(fields):
        if not lines and any(c['text'].strip() for c in groups[row[column]['id']]):
            return None  # Nonempty ink that cannot be placed counts as ambiguity.
        previous = -1
        for line in lines:
            index = bisect_left(baselines, line.baseline - tolerance)
            stop = bisect_right(baselines, line.baseline + tolerance)
            if stop - index != 1 or index <= previous:
                return None
            previous = index
            records[index].extend(c for c in line.chars if c['text'].strip())
        if column >= 2 and len(lines) == len(records) and all(numeric_field(line.text) for line in lines):
            numeric_columns.add(column)
    cuts = []
    for above, below in zip(records, records[1:]):
        last = max(c['bottom'] for c in above)
        first = min(c['top'] for c in below)
        if last >= first:
            return None
        cuts.append((last + first) / 2)
    return group[0].text, names, numeric_columns, cuts


def repair_grouped_rows(table, groups):
    """Split stacked records only when the same identifier sequence repeats across groups."""
    width, height = table['column_count'], table['row_count']
    cells = sorted(table['cells'], key=lambda cell: (cell['row'], cell['column']))
    if (width < 4 or height < 3 or len(cells) != width * height
            or any((c['row'], c['column']) != divmod(i, width) or
                   c['row_span'] != 1 or c['column_span'] != 1 for i, c in enumerate(cells))):
        return table
    axis = ' '.join(render_cell(groups[cells[0]['id']])[0].casefold().split())
    if axis not in COMPARISON_AXES:
        return table
    sizes = [c['size'] for cell in cells[width:] for c in groups[cell['id']] if c['text'].strip()]
    if not sizes:
        return table
    size = median(sizes)
    names = set()
    pattern = None
    numeric_columns = set(range(2, width))
    ys = list(table['y_boundaries'][:2])  # Preserve the original header and all existing group boundaries.
    for r in range(1, height):
        evidence = _record_cuts(cells[r * width:(r + 1) * width], groups, size)
        if evidence is None:
            return table
        name, identifiers, numeric, cuts = evidence
        if name in names or not name[:1].isalpha() or (pattern is not None and identifiers != pattern):
            return table
        names.add(name)
        pattern = identifiers
        numeric_columns.intersection_update(numeric)
        end = table['y_boundaries'][r + 1]
        if len(numeric_columns) < 2 or not ys[-1] < cuts[0] <= cuts[-1] < end:
            return table
        ys.extend([*cuts, end])
    return _rectangular_grid(table, table['x_boundaries'], ys)
