"""Identify a captioned table's printed row groups and within-group identifiers."""
from dataclasses import dataclass
import re
import unicodedata


@dataclass
class GroupHeaders:
    starts: dict
    group_for_row: dict
    row_headers: dict


def _text(text):
    # Captions and cells may express the same typography as Unicode or HTML scripts.
    return ' '.join(unicodedata.normalize('NFKC', text).split())


_NUMBER = re.compile(r'[+−-]?(?:\d+(?:\.\d+)?|\.\d+)(?:\(\d+\))?(?:[eE][+−-]?\d+)?')


def numeric_field(text):
    return bool(_NUMBER.fullmatch(text))


def grouped_header_plan(table, cells, values, printed, *, verified_record_rows=False):
    """Return IDs of verified group and row headers in an independently ruled grid.

    Each group appears once in the first body column. Evidence comes from the
    caption or a labeled group axis with independently verified record rows.
    Repeated values in different records retain their own cell IDs.
    """
    if not printed or printed.overlaps_artwork:
        return None
    width, height = table['column_count'], table['row_count']
    if width < 3 or height < 5 or len(cells) != width * height:
        return None
    if any((cell['row'], cell['column']) != divmod(i, width)
           or cell['row_span'] != 1 or cell['column_span'] != 1
           for i, cell in enumerate(cells)):
        return None
    rows = [cells[i:i + width] for i in range(0, len(cells), width)]
    labels = [_text(values[cell['id']]) for cell in rows[0]]
    if bool(labels[0]) != verified_record_rows:
        return None
    if any(not label or not label[0].isalpha() for label in labels[1:]):
        return None
    if len(set(labels)) != width:
        return None

    records = [[_text(values[cell['id']]) for cell in row] for row in rows[1:]]
    starts = [r for r, record in enumerate(records, 1) if record[0]]
    if len(starts) < 2 or starts[0] != 1:
        return None
    spans = [range(start, end) for start, end in zip(starts, [*starts[1:], height])]
    names = [records[start - 1][0] for start in starts]
    caption = _text(printed.caption)
    if (any(len(span) < 2 for span in spans) or len(set(names)) != len(names)
            or any(not name[0].isalpha() for name in names)):
        return None
    if not verified_record_rows and any(
            not re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', caption) for name in names):
        return None

    # A populated nominal field identifies each record beneath the group label.
    # If it repeats within a group, require a second nominal field that actually
    # distinguishes records there. A repeated identical pair keeps separate IDs.
    if any(not rec[1] or not rec[1][0].isalpha() for rec in records):
        return None
    identifiers = (1,)
    repeated = [span for span in spans if len({records[r-1][1] for r in span}) < len(span)]
    if repeated:
        if width < 4 or any(not rec[2] or not rec[2][0].isalpha() for rec in records):
            return None
        if not any(len({tuple(records[r-1][1:3]) for r in span}) > len({records[r-1][1] for r in span})
                   for span in repeated):
            return None
        identifiers = (1, 2)
    if not any(all(numeric_field(rec[c]) for rec in records)
               for c in range(identifiers[-1] + 1, width)):
        return None

    group_ids = {r: rows[r][0]['id'] for r in starts}
    return GroupHeaders(
        starts=group_ids,
        group_for_row={r: group_ids[span.start] for span in spans for r in span},
        row_headers={r: tuple(rows[r][c]['id'] for c in identifiers) for r in range(1, height)},
    )
