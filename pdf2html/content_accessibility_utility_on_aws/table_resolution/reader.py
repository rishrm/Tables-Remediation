"""Build semantic tables from local PDF coordinates before document remediation."""
from dataclasses import dataclass, field
import re
from bs4 import BeautifulSoup

from .glyph_encoding import table_characters
from .html_tables import table_html
from .multipart_grid import multipart_tables
from .printed_rules import align_printed_grid
from .section_panels import section_panels
from .table_structure import detect_page
from .tagged import tagged_tables


@dataclass
class PageTables:
    tables: list[str] = field(default_factory=list)
    review: list[str] = field(default_factory=list)
    bounds: list[tuple[float, float, float, float]] = field(default_factory=list)

    def add_table(self, html, bbox):
        self.tables.append(html)
        self.bounds.append(tuple(bbox))


def candidate_grids(page, detected):
    """Try independently captioned panels before possibly partial detector grids."""
    yield from multipart_tables(page)
    for candidate in detected:
        yield align_printed_grid(page, candidate)


def resolve_page(page, *, first_row_is_header=None, row_headers=None, line_settings=None):
    result = PageTables()
    tagged = tagged_tables(page)
    claimed_bounds = [record['bbox'] for record in tagged]
    for record in tagged:
        html = ('<div class="table-scroll" style="overflow-x:auto" tabindex="0" '
                f'role="region" aria-label="Table on PDF page {page.page_number}">'
                + record['html'] + '</div>')
        result.add_table(html, record['bbox'])
    panels = section_panels(page, column_headers=first_row_is_header, row_headers=row_headers)
    for panel in panels:
        a = panel.box
        if any(a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1] for b in claimed_bounds):
            continue
        result.add_table(panel.html, a)
        claimed_bounds.append(a)
    detected = detect_page(page, line_settings=line_settings)['tables']
    for table, printed in candidate_grids(page, detected):
        a = table['bbox']
        if any(a[0] < b[2] and a[2] > b[0] and a[1] < b[3] and a[3] > b[1]
               for b in claimed_bounds):
            continue
        # Namespace generated HTML IDs independently of the detector's JSON IDs.
        table = dict(table, id='local-table-' + table['id'])
        try:
            if printed and printed.overlaps_artwork:
                raise ValueError('An image overlaps the ruled table. Check the source artwork.')
            chars = table_characters(page, a)
            html = table_html(table, chars, page.page_number, first_row_is_header, row_headers,
                              printed_header=printed)
            left, top, right, _ = a
            if not printed and top > page.bbox[1]+1:
                band = page.within_bbox((page.bbox[0], max(page.bbox[1],top-40), page.bbox[2],top))
                captions = [line['text'] for line in band.extract_text_lines(return_chars=False)
                            if abs(line['x0']-left) <= 12 and line['x1'] <= right+2
                            and top-line['bottom'] <= 15 and re.match(r'^Table\s+\d+\b',line['text'],re.I)]
                if len(captions) == 1:
                    fragment = BeautifulSoup(html, 'html.parser')
                    fragment.caption.string = captions[0]
                    html = str(fragment)
            result.add_table(html, a)
            if table.get('multipart_layout'):
                claimed_bounds.append(a)
        except ValueError as error:
            result.review.append(f'Page {page.page_number}: {error}')
    if panels and result.tables:
        ordered = sorted(zip(result.bounds, result.tables), key=lambda item: (item[0][1], item[0][0]))
        result.bounds = [box for box, _ in ordered]
        result.tables = [html for _, html in ordered]
    return result
