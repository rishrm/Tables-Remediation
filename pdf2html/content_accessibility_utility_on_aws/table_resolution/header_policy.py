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


COMPARISON_AXES = {'chemical formula', 'compound', 'sample', 'material'}


def captioned_comparison(cells, values, caption):
    """The caption names the individual specimens in the ruled header band."""
    labels = [values[c['id']].strip() for c in cells if c['row'] == 0]
    if len(labels) < 3 or labels[0].casefold() not in COMPARISON_AXES:
        return False
    specimens = labels[1:]
    if (len(set(specimens)) != len(specimens)
            or any(not name or not name[0].isalpha()
                   or not re.search(r'(?<!\w)' + re.escape(name) + r'(?!\w)', caption) for name in specimens)):
        return False
    properties = [values[c['id']].strip() for c in cells if c['column'] == 0 and c['row'] > 0]
    return len(properties) >= 2 and len(set(properties)) == len(properties) and all(
        any(char.isalpha() for char in name) for name in properties)


def _check_printed_line(chars):
    visible = [ch for ch in chars if ch['text'].strip()]
    if not all(ch['upright'] for ch in visible):
        raise ValueError('Rotated table text requires review.')
    scripts = _attached_scripts(chars)
    ordinary = [ch for ch in visible if id(ch) not in scripts]
    size = max(ch['size'] for ch in ordinary)
    baselines = [ch['bottom'] - .2 * ch['size'] for ch in ordinary]
    if max(baselines) - min(baselines) > .4 * size:
        raise ValueError('A detected cell contains multiple text lines; check the row boundaries.')
    by_x = sorted(visible, key=lambda ch: ch['x0'])
    if any(b['x0'] - a['x1'] > 1.5 * size for a, b in zip(by_x, by_x[1:])):
        raise ValueError('A detected cell contains separated fields; check the column boundaries.')
    return scripts


def validate_printed_header(table, cells, values, groups, *, wrapped=None, comparison=False, grouped=False):
    """Validate cell ownership and the untagged column labels against independent evidence."""
    if (table['row_count'] < 2 or table['column_count'] < 2 or
            len(cells) != table['row_count'] * table['column_count'] or
            any(c['row_span'] != 1 or c['column_span'] != 1 for c in cells)):
        raise ValueError('Printed rules do not establish a simple rectangular table.')

    wrapped = wrapped or {}
    labels = []
    for cell in cells:
        key = cell['id']
        chars = groups[key]
        if not values[key].strip():
            if cell['row'] == 0 and not (grouped and cell['column'] == 0):
                raise ValueError('The printed header band contains an empty column label.')
            continue
        if cell['row'] > 0:
            for line in wrapped.get(key, [chars]):
                _check_printed_line(line)
            continue
        scripts = _check_printed_line(chars)
        label = values[key]
        if scripts:
            label = extract_text([ch for ch in chars if id(ch) not in scripts],
                                 x_tolerance_ratio=.15, y_tolerance=3)
        labels.append(label.strip())
    if not (comparison or grouped):
        record_like = any(re.fullmatch(r'.+?[ -]+(?:[A-Z]|[0-9]+)', label) for label in labels)
        if record_like or not plausible_labels(labels):
            raise ValueError('The printed band does not establish a row of column labels.')
    return 1
