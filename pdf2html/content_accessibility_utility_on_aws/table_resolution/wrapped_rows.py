"""Repair misplaced label lines in simple, independently ruled comparison tables."""
from bisect import bisect_left
from dataclasses import dataclass
from statistics import median


@dataclass
class _Line:
    baseline: float
    chars: list

    @property
    def text(self):
        return ''.join(ch['text'] for ch in sorted(self.chars, key=lambda ch: ch['x0'])).strip()

    @property
    def left(self):
        return min(ch['x0'] for ch in self.chars if ch['text'].strip())


def _baseline(char):
    return char['bottom'] - .2 * char['size']


def _physical_lines(chars, size):
    """Find body baselines before attaching smaller scripts to their nearest line."""
    ink = [ch for ch in chars if ch['text'].strip()]
    if not ink or any(not ch['upright'] for ch in ink):
        return []
    body = sorted((ch for ch in ink if ch['size'] >= .9 * size), key=_baseline)
    if not body:
        return []
    clusters = []
    for ch in body:
        if not clusters or _baseline(ch) - _baseline(clusters[-1][0]) > .4 * size:
            clusters.append([])
        clusters[-1].append(ch)
    lines = [_Line(median(_baseline(ch) for ch in cluster), []) for cluster in clusters]
    centers = [line.baseline for line in lines]
    for ch in chars:
        at = bisect_left(centers, _baseline(ch))
        neighbors = lines[max(0, at - 1):at + 1]
        choices = sorted(neighbors, key=lambda line: abs(line.baseline - _baseline(ch)))
        if len(choices) > 1 and ch['text'].strip():
            nearest, other = (abs(line.baseline - _baseline(ch)) for line in choices[:2])
            if other - nearest < .15 * size:
                return []  # A script falls midway between two possible baselines.
        choices[0].chars.append(ch)
    return lines


def _value_anchors(fields, size):
    """Independent value columns must agree about every physical baseline."""
    first = fields[0]
    for lines in fields:
        if len(lines) != len(first) or any(
                abs(a.baseline - b.baseline) > .35 * size for a, b in zip(first, lines)):
            return []
        # Stacked entries can also be distinct records with omitted labels.
        # Require explicit list continuation in every multi-line value column.
        if any(not line.text.endswith((',', ';')) for line in lines[:-1]):
            return []
    return first


def repair_wrapped_rows(table, groups):
    """Return corrected geometry and the verified physical lines of multiline cells.

    Only call for a table with independent outer rules and a separate printed
    header. An unsupported layout returns its original grid and no approved lines.
    The caller must repeat character ownership checks using the final boundaries.
    """
    unchanged = table, {}
    width, height = table['column_count'], table['row_count']
    cells = sorted(table['cells'], key=lambda c: (c['row'], c['column']))
    if width < 3 or height < 4 or len(cells) != width * height or any(
            (c['row'], c['column']) != divmod(i, width) or
            c['row_span'] != 1 or c['column_span'] != 1 for i, c in enumerate(cells)):
        return unchanged

    sizes = [ch['size'] for cell in cells[width:] for ch in groups[cell['id']] if ch['text'].strip()]
    if not sizes:
        return unchanged
    size = median(sizes)
    rows = []
    anchors = []
    for start in range(width, len(cells), width):
        row = [_physical_lines(groups[cell['id']], size) for cell in cells[start:start + width]]
        if not all(row):
            return unchanged
        values = _value_anchors(row[1:], size)
        if not values or abs(row[0][0].baseline - values[0].baseline) > .35 * size:
            return unchanged
        rows.append(row)
        anchors.append(values)

    boundaries = list(table['y_boundaries'])
    moves = []
    for i, row in enumerate(rows):
        label = row[0]
        if len(label) == 1:
            continue
        if len(label) != 2 or i + 1 == len(rows):
            return unchanged
        prefix, following = label[1], rows[i + 1][0][0]
        # A new left-aligned, capitalized label starts after the preceding
        # values. Its lowercase continuation ends on the next record's values.
        before = prefix.baseline - anchors[i][-1].baseline
        after = following.baseline - prefix.baseline
        if (not prefix.text[:1].isupper() or not following.text[:1].islower()
                or max(abs(prefix.left - line.left) for line in (label[0], following)) > .5 * size
                or not (.75 * size <= before <= 2 * size and .75 * size <= after <= 2 * size)):
            return unchanged
        upper = max(ch['bottom'] for field in row for line in field if line is not prefix
                    for ch in line.chars if ch['text'].strip())
        lower = min(ch['top'] for ch in prefix.chars if ch['text'].strip())
        if upper >= lower:
            return unchanged
        # i indexes body rows; boundaries[0] is the top of the header.
        cut = (upper + lower) / 2
        if not boundaries[i + 1] < cut < boundaries[i + 2]:
            return unchanged
        boundaries[i + 2] = cut
        moves.append(i)

    if len(moves) < 2:
        return unchanged  # A single isolated line is insufficient evidence of alignment.
    for i in moves:
        rows[i + 1][0].insert(0, rows[i][0].pop())

    repaired_cells = []
    for cell in cells:
        left, _, right, _ = cell['bbox']
        row = cell['row']
        repaired_cells.append(dict(cell, bbox=[left, boundaries[row], right, boundaries[row + 1]]))
    approved = {}
    for r, row in enumerate(rows, start=1):
        for c, lines in enumerate(row):
            if len(lines) > 1:
                approved[cells[r * width + c]['id']] = [line.chars for line in lines]
    return dict(table, y_boundaries=boundaries, cells=repaired_cells), approved
