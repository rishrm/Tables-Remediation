"""Recover missing interior dividers in a simple ruled, grouped comparison table."""
from statistics import median

from .table_structure import structure_from_cells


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
    if not cuts or table['row_count'] * (width + len(cuts)) > 65536:
        return table
    xs = sorted(table['x_boundaries'] + cuts)
    ys = table['y_boundaries']
    boxes = [(left, top, right, bottom) for top, bottom in zip(ys, ys[1:])
             for left, right in zip(xs, xs[1:])]
    grid = structure_from_cells(boxes, table['method'])
    return dict(table, column_count=grid['column_count'], x_boundaries=grid['x_boundaries'],
                cells=grid['cells'])
