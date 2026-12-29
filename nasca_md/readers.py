"""Office object readers. No input file bytes, screenshots or clipboard access."""

from __future__ import annotations

from .markdown import (
    MAX_BLOCKS,
    MAX_CELLS,
    MAX_CHARS,
    MAX_COLUMNS,
    MAX_TABLE_DEPTH,
    Builder,
    NestedCell,
    check_size,
    clean,
)
from .model import Stop


def _word_text(rng) -> str:
    rng.TextRetrievalMode.IncludeHiddenText = False
    rng.TextRetrievalMode.IncludeFieldCodes = False
    # Word range offsets stay in Office coordinates. Decode references once in Builder.
    return clean(rng.Text, decode=False)


def _word_grid(rows: dict[int, dict[int, tuple[float, object]]]) -> list[list[object]]:
    """Word renumbers cells after horizontal merges, but skips vertical spans."""
    starts: set[float] = set()
    placed = []
    prior_widths: dict[int, float] = {}
    for row_number in sorted(rows):
        row = rows[row_number]
        left = 0.0
        positioned = []
        for col in range(1, max(row) + 1):
            if col in row:
                width, value = row[col]
                prior_widths[col] = width
                starts.add(left)
                positioned.append((left, value))
            # A missing ordinal usually continues a vertical merge from above.
            left += prior_widths.get(col, 1.0)
        placed.append(positioned)

    indexes: dict[float, int] = {}
    anchor = -1.0
    count = 0
    for start in sorted(starts):
        if start - anchor > 0.5:  # group minor layout rounding differences in points
            count += 1
            anchor = start
        indexes[start] = count - 1
    check_size(count, MAX_COLUMNS)
    check_size(count * len(placed), MAX_CELLS)
    result = []
    for cells in placed:
        line = [""] * count
        previous = -1
        for offset, text in cells:
            index = indexes[offset]
            if index <= previous:
                raise Stop("TABLE_LAYOUT", "Word 표의 열을 구분할 수 없어 중단했습니다.")
            line[index] = text
            previous = index
        result.append(line)
    return result


def _word_table(table, out: Builder) -> None:
    # Bound the whole in-progress tree before Builder sees the completed grid.
    cells_seen = out.report.counts.get("cells", 0)
    characters = out.report.counts.get("characters", 0)

    def text(rng):
        nonlocal characters
        value = _word_text(rng)
        characters += len(value)
        check_size(characters, MAX_CHARS)
        return value

    def cell_content(cell, depth):
        rng = cell.Range
        if not cell.Tables.Count:
            return text(rng)
        children = sorted(
            ((t.Range.Start, t.Range.End, t) for t in cell.Tables if t.NestingLevel == depth + 1),
            key=lambda entry: entry[0],
        )
        if not children:
            raise Stop("TABLE_LAYOUT", "하위 표의 위치를 확인할 수 없습니다.")
        parts = []
        cursor = rng.Start
        for start, end, child in children:
            if not cursor <= start < end <= rng.End:
                raise Stop("TABLE_LAYOUT", "하위 표의 범위가 셀을 벗어나거나 겹칩니다.")
            # Word positions include hidden runs. Slicing Range.Text would lose
            # those offsets and include the child's flattened text a second time.
            if cursor < start:
                segment = rng.Duplicate
                segment.SetRange(cursor, start)
                parts.append(text(segment))
            parts.append(grid(child, depth + 1))
            cursor = end
        if cursor < rng.End:
            segment = rng.Duplicate
            segment.SetRange(cursor, rng.End)
            parts.append(text(segment))
        return NestedCell(parts)

    def grid(current, depth):
        nonlocal cells_seen
        check_size(depth, MAX_TABLE_DEPTH)
        cells = current.Range.Cells
        cells_seen += cells.Count
        check_size(cells_seen, MAX_CELLS)
        nested = bool(current.Tables.Count)
        uniform = current.Uniform
        if not uniform:
            out.report.warn("Word 병합 표는 셀 너비로 정렬했습니다. 복잡한 표는 미리보기로 열 위치를 확인하세요.")
        rows = {}
        for cell in cells:
            if nested and cell.NestingLevel != depth:
                continue
            col = int(cell.ColumnIndex)
            check_size(col, MAX_COLUMNS)
            width = 1.0 if uniform else float(cell.Width)
            row = rows.setdefault(int(cell.RowIndex), {})
            if col in row:
                raise Stop("TABLE_LAYOUT", "Word 표에서 같은 위치의 셀이 중복되었습니다.")
            row[col] = (width, cell_content(cell, depth) if nested else text(cell.Range))
        return _word_grid(rows)

    out.table(grid(table, 1))


def read_word(doc, out: Builder) -> None:
    if doc.Revisions.Count:
        raise Stop(
            "REVISIONS",
            "변경 내용 추적이 남아 있어 삭제된 문구가 섞일 수 있습니다. 검토 완료본을 사용하세요.",
        )
    paragraphs = doc.Paragraphs
    check_size(paragraphs.Count, MAX_BLOCKS)
    if doc.InlineShapes.Count or doc.Shapes.Count:
        out.report.warn("Word 그림과 별도 도형의 내용은 생략합니다.")
    # Table cell paragraphs are also in doc.Paragraphs. Use Word's own range
    # offsets (not Python string lengths) to replace each table exactly once.
    tables = [(t.Range.Start, t.Range.End, t) for t in doc.Tables]
    title_style = doc.Styles(-63).NameLocal  # wdStyleTitle has body outline level.
    has_title = False
    index = 0
    skip_until = -1
    for para in paragraphs:
        rng = para.Range
        start = rng.Start
        while index < len(tables) and start >= tables[index][0]:
            _, skip_until, table = tables[index]
            _word_table(table, out)
            index += 1
        if start < skip_until:
            continue
        text = _word_text(rng)
        if not text:
            continue
        level = int(para.OutlineLevel)
        if level == 10 and para.Style.NameLocal == title_style:
            has_title = True
            out.text(text, level=1, kind="headings")
        elif 1 <= level <= 9:
            out.text(text, level=level + int(has_title), kind="headings")
        else:
            fmt = rng.ListFormat
            list_type = int(fmt.ListType)
            marker = ""
            if list_type:
                indent = "  " * max(0, min(8, int(fmt.ListLevelNumber) - 1))
                marker = indent + ("- " if list_type in (2, 6) else "1. ")
            out.text(text, marker=marker)
    for _, _, table in tables[index:]:
        _word_table(table, out)


def _visible_areas(used, size: int):
    # Excel expands SpecialCells on a single-cell Range to the whole worksheet.
    if size == 1:
        if not used.EntireRow.Hidden and not used.EntireColumn.Hidden:
            yield used
        return
    visible = used.SpecialCells(12)  # xlCellTypeVisible
    yield from visible.Areas


def _sheet_rows(sheet, out: Builder, formulas: bool) -> list[list[str]]:
    used = sheet.UsedRange
    size = int(used.Rows.Count) * int(used.Columns.Count)
    check_size(size + out.report.counts.get("cells", 0), MAX_CELLS)
    check_size(used.Columns.Count, MAX_COLUMNS)
    if formulas and sheet.ProtectContents:
        formulas = False
        out.report.warn("보호된 Excel 시트에서는 수식을 읽지 않았습니다.")
    rows: dict[int, dict[int, str]] = {}
    columns: set[int] = set()
    seen = 0
    for area in _visible_areas(used, size):
        top, left, width = int(area.Row), int(area.Column), int(area.Columns.Count)
        for i, cell in enumerate(area.Cells):
            row, column = divmod(i, width)
            row, column = row + top, column + left
            seen += 1
            check_size(seen, size)
            # Use formatted text so dates, percentages and leading zeroes survive.
            value = clean(cell.Text, decode=False)
            if value and not value.strip("#"):
                out.report.warn("Excel에서 열 너비가 좁은 셀은 #으로 표시될 수 있습니다.")
            if formulas and value and cell.HasFormula:
                value += "\n" + str(cell.Formula)
                out.report.count("formulas")
            columns.add(column)
            rows.setdefault(row, {})[column] = value
    if seen < size:
        out.report.count("hidden_cells", size - seen)
    visible = sorted(columns)
    return [[rows[r].get(c, "") for c in visible] for r in sorted(rows)]


def read_excel(doc, out: Builder, formulas: bool) -> None:
    check_size(doc.Worksheets.Count, MAX_BLOCKS)
    for sheet in doc.Worksheets:
        if sheet.Visible != -1:  # xlSheetVisible
            out.report.count("hidden_sheets")
            continue
        out.text(sheet.Name, level=1, kind="sheets", content=False)
        out.table(_sheet_rows(sheet, out, formulas))
