"""Reconcile locally resolved cells with the article's converted HTML."""
from collections import Counter, defaultdict
from pathlib import Path
import re
import unicodedata

from bs4 import BeautifulSoup, NavigableString, Tag
import pdfplumber
from pdfplumber.utils import extract_text

from .continuation import carry_continuation_headers, cell_text_key
from .header_links import cell_grid, declared_column_groups
from .reader import resolve_page


def _table_signature(table):
    """A cell's extent, role and case-sensitive content in the logical grid."""
    cells = cell_grid(table)
    if not cells or len(cells) != len(table.find_all(['th', 'td'])):
        return None
    if any(c.group is not table and
           (c.group.name not in {'thead', 'tbody', 'tfoot'} or c.group.parent is not table) for c in cells):
        return None
    group_bounds = {}
    for index, row in enumerate(table.find_all('tr')):
        bounds = group_bounds.setdefault(id(row.parent), [index, index + 1])
        bounds[1] = index + 1

    column_groups = declared_column_groups(table)
    result = []
    for cell in cells:
        tag = cell.tag
        scope = tag.get('scope')
        if tag.name == 'th' and not scope and cell.group.name == 'thead':
            scope = 'col'
        scope_bounds = None
        if tag.name == 'th' and scope == 'rowgroup':
            if cell.group is table:
                return None  # No explicit row group establishes this heading's coverage.
            scope_bounds = tuple(group_bounds[id(cell.group)])
        elif tag.name == 'th' and scope == 'colgroup':
            group = next((g for g in column_groups if cell.columns.start in g), None)
            if group is None or cell.columns.stop > group.stop:
                return None
            scope_bounds = (group.start, group.stop)
        # Repeated printed labels can carry different source-backed qualifiers,
        # such as first-order and second-order measurements.
        qualifier = ' '.join(tag.get('aria-label', '').split()) if tag.name == 'th' else ''
        if qualifier and qualifier == ' '.join(tag.get_text().split()):
            qualifier = ''
        result.append((cell.rows, cell.columns, tag.name, scope, scope_bounds, qualifier,
                       cell_text_key(tag, case_sensitive=True)))
    return tuple(result)


def _table_caption(table):
    if table.has_attr('data-ruled-panel') and table.get('aria-label'):
        return ' '.join(table['aria-label'].casefold().split())
    caption = table.find('caption', recursive=False)
    text = ' '.join(caption.get_text(' ', strip=True).casefold().split()) if caption else ''
    if text and not re.fullmatch(r'table on pdf page \d+(?: · \d+ columns)?', text):
        return text
    return None


def _unmatched_tables(page, fragments):
    """Claim each original table once, using captions to distinguish equal grids."""
    provider_counts = defaultdict(Counter)
    for table in page.find_all('table'):
        if not table.find_parent(['table', 'details']):
            signature = _table_signature(table)
            if signature:
                provider_counts[signature][_table_caption(table)] += 1

    candidates = []
    source_names = defaultdict(set)
    for fragment in fragments:
        wrapper = BeautifulSoup(fragment, 'html.parser').div
        signature = _table_signature(wrapper.table)
        caption = _table_caption(wrapper.table)
        candidates.append((wrapper, signature, caption))
        source_names[signature].add(caption)

    for index, (wrapper, signature, caption) in enumerate(candidates):
        available = provider_counts[signature]
        if caption and caption in available:
            match = caption
        elif (len(source_names[signature]) == len(available) == 1
              and (caption is None or None in available)):
            # A caption missing on one side can match an otherwise unique grid.
            match = next(iter(available))
        else:
            yield index, wrapper
            continue
        available[match] -= 1
        if not available[match]:
            del available[match]


def plain_block(tag):
    # Replacing a block must not discard links, destinations, images or semantics.
    return (isinstance(tag, Tag) and tag.name == "p" and not tag.attrs
            and all(child.name == "span" and not child.attrs for child in tag.find_all(True)))


def _cell_words(table):
    # Equal words can veto destructive paragraph replacement if the provider
    # already used them in a table. They cannot establish table equivalence.
    counts = Counter(word for cell in table.find_all(['th', 'td'])
                     for word in cell.get_text(' ', strip=True).split())
    return frozenset(counts.items())


def _paragraph_runs(page, table):
    # A single flattened block provides no evidence of row or cell boundaries.
    rows = [
        [' '.join(cell.get_text().split()) for cell in row.find_all(['td', 'th'], recursive=False)]
        for row in table.find_all('tr')
    ]
    patterns = {tuple(' '.join(row) for row in rows), tuple(text for row in rows for text in row)}
    patterns = [p for p in patterns if len(p) >= 2 and all(p)]
    for first in page.find_all('p'):
        parent = first.parent
        while parent is not page and parent.name == 'div' and not parent.attrs:
            parent = parent.parent
        if parent is not page:
            continue
        for pattern in patterns:
            run = []
            node = first
            for expected in pattern:
                if not plain_block(node) or ' '.join(node.get_text().split()) != expected:
                    break
                run.append(node)
                node = node.next_sibling
                while isinstance(node, NavigableString) and not node.strip():
                    node = node.next_sibling
            else:
                yield run


def _replaceable_run(page, table, source_page, bbox):
    if source_page is None or bbox is None:
        return None
    runs = _paragraph_runs(page, table)
    run = next(runs, None)
    if not run or next(runs, None) is not None:
        return None
    # An image may contain prose absent from the text layer. Likewise any
    # matching paragraph outside the detected box has an ambiguous owner.
    if source_page.images or not source_page.chars:
        return None
    left, top, right, bottom = bbox
    outside = [c for c in source_page.chars
               if not (left <= c['x0'] and c['x1'] <= right and top <= c['top'] and c['bottom'] <= bottom)]
    outside_text = extract_text(outside, x_tolerance_ratio=.15, y_tolerance=3)
    outside_text = ''.join(unicodedata.normalize('NFKC', outside_text).casefold().split())
    for paragraph in run:
        tokens = unicodedata.normalize('NFKC', paragraph.get_text()).casefold().split()
        if all(token in outside_text for token in tokens):
            return None
    return run


def insert_tables(page, fragments, soup, *, source_page=None, bounds=()):
    """Keep unrelated/ambiguous article content intact; never remove it by bbox alone."""
    used_ids = {node['id'] for node in soup.select('[id]')}
    provider_words = {_cell_words(table) for table in page.find_all('table')}
    for index, wrapper in _unmatched_tables(page, fragments):
        # Avoid collisions with existing document anchors and generated relationships.
        prefix = "tr-"
        while any(prefix + node['id'] in used_ids for node in wrapper.select('[id]')):
            prefix += 'tr-'
        for node in [wrapper, *wrapper.find_all(True)]:
            if node.has_attr('id'):
                node['id'] = prefix + node['id']
                used_ids.add(node['id'])
            if node.has_attr('headers'):
                node['headers'] = [prefix + ref for ref in node['headers']]
            for attr in ('aria-labelledby', 'aria-describedby'):
                if node.has_attr(attr):
                    node[attr] = ' '.join(prefix + ref for ref in node[attr].split())

        if not any(cell.get_text(strip=True) for cell in wrapper.table.find_all(['td', 'th'])):
            continue
        bbox = bounds[index] if index < len(bounds) else None
        run = None
        if _cell_words(wrapper.table) not in provider_words:
            run = _replaceable_run(page, wrapper.table, source_page, bbox)
        if run:
            run[0].insert_before(wrapper)
            for node in run:
                node.decompose()
        else:
            details = soup.new_tag('details')
            summary = soup.new_tag('summary')
            summary.string = 'Read reconstructed table: ' + (wrapper.table.get('aria-label') or wrapper.caption.get_text(strip=True))
            details.append(summary)
            details.append(wrapper)
            page.append(details)


def resolve_document(pdf_path, html_dir, *, single_file, page_range=None):
    """Apply to verified page locations in either output format of the page builder."""
    if page_range:
        return  # Numbering of a selected subset may differ from the source.
    html_dir = Path(html_dir)
    with pdfplumber.open(pdf_path) as document:
        if single_file:
            path = html_dir / 'remediated.html'
            soup = BeautifulSoup(path.read_text(encoding='utf-8'), 'html.parser')
            pages = soup.select('div.page')
            if len(pages) != len(document.pages) or any(
                    page.get('id') != f'page-{i}' for i, page in enumerate(pages)):
                return
        changed = False
        for i, pdf_page in enumerate(document.pages):
            if not single_file:
                path = html_dir / f'page-{i}.html'
                if not path.is_file():
                    continue
                soup = BeautifulSoup(path.read_text(encoding='utf-8'), 'html.parser')
            page = pages[i] if single_file else soup.body
            if page is None or page.has_attr('data-local-tables-resolved'):
                continue
            try:
                result = resolve_page(pdf_page)
                if not result.tables:
                    continue
                insert_tables(page, result.tables, soup, source_page=pdf_page, bounds=result.bounds)
            finally:
                pdf_page.close()
            page['data-local-tables-resolved'] = 'true'
            changed = True
            if not single_file:
                path.write_text(str(soup), encoding='utf-8')
        if single_file and changed:
            carry_continuation_headers(soup)
            path.write_text(str(soup), encoding='utf-8')
