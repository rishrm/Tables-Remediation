"""Resolve scoped HTML headers to cells in the same logical grid."""
from collections import Counter, defaultdict
from dataclasses import dataclass
from itertools import groupby
from bs4 import Tag


@dataclass(eq=False)
class _GridCell:
    tag: Tag
    rows: range
    columns: range
    group: Tag


def _cell_grid(table):
    """Locate cells in one table-wide grid. Rowspans end within their row group."""
    if table.find("table"):
        return []
    rows = table.find_all("tr")
    cells = []
    width = None
    area = 0
    for _, group_rows in groupby(enumerate(rows), key=lambda item: id(item[1].parent)):
        group_rows = list(group_rows)
        group_end = group_rows[-1][0] + 1
        occupied_until = {}
        for r, row in group_rows:
            column = 0
            occupied_until = {c: end for c, end in occupied_until.items() if end > r}
            for tag in row.find_all(["td", "th"], recursive=False):
                try:
                    height = int(tag.get("rowspan", 1))
                    length = int(tag.get("colspan", 1))
                except (TypeError, ValueError):
                    return []
                if height == 0:  # HTML rowspan="0" extends to the last row of the group.
                    height = group_end - r
                area += height * length
                if height < 1 or length < 1 or r + height > group_end or area > 65536:
                    return []
                while column in occupied_until:
                    column += 1
                columns = range(column, column + length)
                if any(c in occupied_until for c in columns):
                    return []
                occupied_until.update((c, r + height) for c in columns)
                cells.append(_GridCell(tag, range(r, r + height), columns, row.parent))
                column += length
            if width is None:
                width = len(occupied_until)
            if len(occupied_until) != width or max(occupied_until, default=-1) + 1 != width:
                return []
    return cells


def _declared_column_groups(table):
    groups = []
    start = 0
    for group in table.find_all("colgroup", recursive=False):
        members = group.find_all("col", recursive=False) or [group]
        try:
            lengths = [int(member.get("span", 1)) for member in members]
        except (TypeError, ValueError):
            return []
        if any(length < 1 for length in lengths):
            return []
        end = start + sum(lengths)
        groups.append(range(start, end))
        start = end
    return groups


def _association_plan(table, cells, ids):
    """Derive links from declared scopes and logical positions before mutating HTML."""
    by_col, by_row, by_group = defaultdict(list), defaultdict(list), defaultdict(list)
    column_groups = _declared_column_groups(table)
    width = max(c.columns.stop for c in cells)
    unscoped = set()
    for cell, header_id in ids.items():
        scope = cell.tag.get("scope")
        if not scope and cell.group.name == "thead":
            scope = "col"
        if scope in ("col", "colgroup"):
            # A mid-body header band could start a new set of columns; retain it for review.
            if cell.group.name != "thead" and cell.rows.start != 0:
                return None
            columns = cell.columns
            if scope == "colgroup":
                columns = next((g for g in column_groups if columns.start in g and columns[-1] in g), None)
                if columns is None or columns.stop > width:
                    return None
            for c in columns:
                by_col[c].append(cell)
        elif scope == "row":
            for r in cell.rows:
                by_row[r].append(cell)
        elif scope == "rowgroup" and cell.group.name in ("thead", "tbody", "tfoot"):
            by_group[id(cell.group)].append(cell)
        elif scope is None:
            # Preserve explicitly referenced supplemental headers whose axis is unspecified.
            unscoped.add(header_id)
        else:
            return None

    plan = {}
    referenced_unscoped = set()
    for cell in cells:
        if cell.tag.name != "td":
            continue
        if cell.group.name == "thead" and not cell.tag.get_text(strip=True):
            continue  # An empty corner slot is not a data record.
        refs = [ids[h] for c in cell.columns for h in by_col[c] if h.rows.stop <= cell.rows.start]
        refs.extend(ids[h] for r in cell.rows for h in by_row[r] if h.columns.stop <= cell.columns.start)
        refs.extend(ids[h] for h in by_group[id(cell.group)] if h.rows.start <= cell.rows.start)
        authored = cell.tag.get("headers", [])
        if isinstance(authored, str):
            authored = authored.split()
        supplemental = [ref for ref in authored if ref in unscoped]
        refs.extend(supplemental)
        referenced_unscoped.update(supplemental)
        if not refs:
            return None
        plan[cell] = list(dict.fromkeys(refs))
    if unscoped - referenced_unscoped:
        return None  # At least one header has neither a known axis nor an authored link.
    return plan


def link_scoped_headers(soup, table):
    """Return True on change, False if already valid, or None for unsupported markup."""
    cells = _cell_grid(table)
    headers = [cell for cell in cells if cell.tag.name == "th"]
    if not headers:
        return None

    # Existing IDs can be referenced from outside the table. Keep them stable.
    used = Counter(tag["id"] for tag in soup.select("[id]"))
    ids = {}
    for cell in headers:
        key = cell.tag.get("id")
        if key:
            if used[key] != 1 or any(ch.isspace() for ch in key):
                return None
        else:
            base = f"th-r{cell.rows.start + 1}-c{cell.columns.start + 1}"
            key = base
            suffix = 1
            while key in used:
                suffix += 1
                key = f"{base}-{suffix}"
            used[key] = 1
        ids[cell] = key

    plan = _association_plan(table, cells, ids)
    if not plan:
        return None
    changed = False
    for cell, key in ids.items():
        if cell.tag.get("id") != key:
            cell.tag["id"] = key
            changed = True
    for cell, refs in plan.items():
        if cell.tag.get("headers") != refs:
            cell.tag["headers"] = refs
            changed = True
    if not table.has_attr("data-reader-headers-repaired"):
        table["data-reader-headers-repaired"] = ""
        changed = True
    return changed
