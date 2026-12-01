"""Conservative evidence for inferring one untagged column-header row."""
import re

from pdfplumber.utils import extract_text

from .cell_text import _attached_scripts

# Unknown labels can be reviewed; ordinary names, measurements, and record
# identifiers should never become column names merely because they appear first.
FIELD_NAMES = set("""id identifier name description value unit units year date group type category
    number count code gene protein substrate substrates transport expression modality disease diseases
    compound parameter method reference references sample measurement condition concentration
    temperature pressure quantity amount result results frequency percentage""".split())


def plausible_labels(labels):
    if len(labels) < 2:
        return False
    tokens = [re.findall(r"[a-z]+", label.casefold()) for label in labels]
    if any(not words or re.match(r"^\s*[+-]?\d", label) for words, label in zip(tokens, labels)):
        return False
    return sum(bool(FIELD_NAMES.intersection(words)) for words in tokens) >= max(2, (len(tokens)+1)//2)


def established_column_headers(labels, first_bold_fraction, body_bold_fraction):
    return (plausible_labels(labels) and first_bold_fraction >= .8
            and body_bold_fraction <= .4)


def inferred_header_rows(cells, values, groups):
    top = [c for c in cells if c['row'] == 0]
    if any(c['row_span'] != 1 or c['column_span'] != 1 for c in top):
        return 0
    def weight(cells):
        chars = [ch for c in cells for ch in groups[c['id']] if ch['text'].strip()]
        if not chars:
            return 0
        return sum('bold' in ch['fontname'].lower() for ch in chars) / len(chars)
    body = [c for c in cells if c['row'] and c['column_span'] == 1]
    return int(bool(body) and established_column_headers(
        [values[c['id']] for c in top], weight(top), weight(body)))


def validate_printed_header(table, cells, values, groups):
    """Validate an otherwise unconfirmed grid bounded by the caption and three printed rules."""
    if (table['row_count'] < 2 or table['column_count'] < 2 or
            len(cells) != table['row_count'] * table['column_count'] or
            any(c['row_span'] != 1 or c['column_span'] != 1 for c in cells)):
        raise ValueError('Printed rules do not establish a simple rectangular table.')

    labels = []
    for cell in cells:
        chars = groups[cell['id']]
        visible = [ch for ch in chars if ch['text'].strip()]
        if not visible:
            if cell['row'] == 0:
                raise ValueError('The printed header band contains an empty column label.')
            continue
        if not all(ch['upright'] for ch in visible):
            raise ValueError('Rotated table text requires review.')
        scripts = _attached_scripts(chars)
        ordinary = [ch for ch in visible if id(ch) not in scripts]
        size = max(ch['size'] for ch in ordinary)
        baselines = [ch['bottom'] - .2 * ch['size'] for ch in ordinary]
        if max(baselines) - min(baselines) > .4 * size:
            raise ValueError('A detected cell contains multiple text lines; check the row boundaries.')
        # Real spaces in a phrase are short relative to the type size. A much
        # larger gap can be the gutter between two fields merged into one cell.
        by_x = sorted(visible, key=lambda ch: ch['x0'])
        if any(b['x0'] - a['x1'] > 1.5 * size for a, b in zip(by_x, by_x[1:])):
            raise ValueError('A detected cell contains separated fields; check the column boundaries.')
        if cell['row'] == 0:
            # A superscript footnote after a label is not part of its field name.
            label = values[cell['id']]
            if scripts:
                label = extract_text([ch for ch in chars if id(ch) not in scripts],
                                     x_tolerance_ratio=.15, y_tolerance=3)
            labels.append(label.strip())
    if (not plausible_labels(labels) or
            any(re.fullmatch(r'.+?[ -]+(?:[A-Z]|[0-9]+)', label) for label in labels)):
        raise ValueError('The printed band does not establish a row of column labels.')
    return 1
