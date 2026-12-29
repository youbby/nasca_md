"""PowerPoint COM objects supply all text, even with layout OCR enabled."""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path

from .layout import Box, reading_order
from .markdown import (
    MAX_BLOCKS,
    MAX_CELLS,
    MAX_COLUMNS,
    MAX_TABLE_DEPTH,
    Builder,
    NestedCell,
    check_size,
    clean,
)
from .ocr import slide_words


@dataclass
class _Item:
    shape: object
    box: Box
    is_table: bool
    children: dict[tuple[int, int], list[_Item]] = field(default_factory=dict)


def _bounds(shape, width, height) -> Box:
    x, y = shape.Left / width, shape.Top / height
    return Box(x, y, x + shape.Width / width, y + shape.Height / height)


def _items(shapes, out: Builder, width, height, title_id, depth=0):
    check_size(depth, 16)
    check_size(shapes.Count, MAX_BLOCKS)
    for shape in shapes:
        if not shape.Visible or shape.Id == title_id:
            continue
        check_size(out.report.count("shapes"), MAX_BLOCKS)
        if shape.Type == 6:  # msoGroup
            yield from _items(shape.GroupItems, out, width, height, None, depth + 1)
        elif shape.HasTable:
            yield _Item(shape, _bounds(shape, width, height), True)
        elif shape.HasTextFrame and shape.TextFrame.HasText:
            yield _Item(shape, _bounds(shape, width, height), False)
        else:
            out.report.count("other_shapes")


def _cells(table):
    height, width = int(table.Rows.Count), int(table.Columns.Count)
    check_size(width, MAX_COLUMNS)
    check_size(height * width, MAX_CELLS)
    for row in range(1, height + 1):
        for col in range(1, width + 1):
            yield row, col, table.Cell(row, col).Shape


def _group_tables(items: list[_Item], width, height) -> list[_Item]:
    """PPT often represents a smaller table in one cell as a separate shape."""
    def area(item):
        b = item.box
        return (b.right - b.left) * (b.bottom - b.top)

    tables = sorted((item for item in items if item.is_table), key=area)
    placed = set()
    # Assign a child to the smallest enclosing table only if one cell
    # unambiguously contains it. Partial overlaps stay independent.
    for index, parent in enumerate(tables):
        candidates = [
            child for child in tables[:index]
            if id(child) not in placed and area(child) < area(parent) * 0.98
            and parent.box.contains(child.box, tolerance=0.002)
        ]
        if not candidates:
            continue
        bounds = [(r, c, _bounds(shape, width, height)) for r, c, shape in _cells(parent.shape.Table)]
        for child in candidates:
            hits = [(r, c) for r, c, box in bounds if box.contains(child.box, tolerance=0.002)]
            if len(hits) == 1:
                parent.children.setdefault(hits[0], []).append(child)
                placed.add(id(child))
    return [item for item in items if id(item) not in placed]


def _table_rows(item: _Item, depth: int = 1) -> list[list[object]]:
    check_size(depth, MAX_TABLE_DEPTH)
    rows = []
    for r, c, shape in _cells(item.shape.Table):
        if c == 1:
            rows.append([])
        text = shape.TextFrame.TextRange.Text
        children = item.children.get((r, c))
        if children:
            ordered = sorted(children, key=lambda child: (child.box.top, child.box.left))
            rows[-1].append(NestedCell([text, *(_table_rows(child, depth + 1) for child in ordered)]))
        else:
            rows[-1].append(text)
    return rows


def _write(item: _Item, out: Builder) -> None:
    if item.is_table:
        out.table(_table_rows(item))
        return
    text = item.shape.TextFrame.TextRange
    count = text.Paragraphs().Count
    check_size(count, MAX_BLOCKS)
    for i in range(1, count + 1):
        para = text.Paragraphs(i, 1)
        marker = ""
        if para.ParagraphFormat.Bullet.Visible:
            marker = "  " * max(0, int(para.IndentLevel) - 1) + "- "
        out.text(para.Text, marker=marker)


def _content_box(item: _Item, width: float) -> Box:
    """Remove horizontal padding when adjacent text frames overlap."""
    frame = item.box
    if item.is_table or frame.right - frame.left >= 0.68:
        return frame  # Keep a spanning heading/footer or a whole table intact.
    text = item.shape.TextFrame.TextRange
    left = text.BoundLeft / width
    right = left + text.BoundWidth / width
    if left >= right or right < frame.left or left > frame.right:
        return frame
    return Box(left, frame.top, right, frame.bottom)


def read_powerpoint(doc, out: Builder, layout_dir: Path | None = None, language: str = "ko") -> None:
    check_size(doc.Slides.Count, MAX_BLOCKS)
    width, height = doc.PageSetup.SlideWidth, doc.PageSetup.SlideHeight
    for slide in doc.Slides:
        if slide.SlideShowTransition.Hidden:
            out.report.count("hidden_slides")
            continue
        title_id, title = None, ""
        if slide.Shapes.HasTitle:
            shape = slide.Shapes.Title
            title_id = shape.Id
            if shape.Visible and shape.HasTextFrame and shape.TextFrame.HasText:
                title = clean(shape.TextFrame.TextRange.Text, decode=False)

        items = list(_items(slide.Shapes, out, width, height, title_id))
        items = _group_tables(items, width, height)
        words = None
        if layout_dir is not None and len(items) >= 2:
            words = slide_words(slide, layout_dir, width / height, language, out.report)
            if words is None:
                layout_dir = None  # Do not repeatedly attempt a failed export in this file.
            else:
                out.report.count("layout_ocr")
        plan = reading_order([item.box for item in items], words)
        if len(items) > 1 and not plan.split:
            # Empty parts of two text boxes can overlap even when their actual
            # text has a wide gap. Only then request the additional COM bounds.
            plan = reading_order([_content_box(item, width) for item in items], words)
        if plan.split:
            out.report.count("split_slides")
        if plan.confirmed:
            out.report.count("ocr_splits")
        elif plan.split and words is not None:
            out.report.warn("일부 슬라이드는 OCR로 열 간격을 확인하지 못해 PowerPoint 좌표만 사용했습니다.")
        label = f"슬라이드 {slide.SlideIndex}" + (" · " if title else "")
        out.text(title, label=label, level=1, kind="slides")
        for section, indexes in plan.sections:
            if section:
                out.text(section, level=2, content=False, kind="layout_labels")
            for index in indexes:
                _write(items[index], out)
