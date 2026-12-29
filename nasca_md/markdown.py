"""Convert only the visible text supplied by the selected reader."""

from __future__ import annotations

import html
import re
from dataclasses import dataclass

from .model import Report, Stop

MAX_CHARS = 2_000_000
MAX_CELLS = 25_000
MAX_BLOCKS = 12_000
MAX_COLUMNS = 256
MAX_TABLE_DEPTH = 16

_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f]")
_SPECIAL = re.compile(r"([\\`*_\[\]|~])")
_PREFIX = re.compile(r"^(#|[+\-](?=\s|$)|-(?=--+$)|=(?==*$)|\d{1,9}[.)](?=\s))")


def clean(value: object) -> str:
    if value is None:
        return ""
    text = str(value).replace("\r\n", "\n")
    text = re.sub(r"[\r\v\f]", "\n", text)
    return _CONTROL.sub("", text).strip()


def escape(text: str) -> str:
    """Keep document text literal, including Markdown links and HTML."""
    lines = []
    for line in text.split("\n"):
        line = _SPECIAL.sub(r"\\\1", html.escape(line.strip(), quote=False))
        line = _PREFIX.sub(lambda m: m[0][:-1] + "\\" + m[0][-1], line)
        lines.append(line)
    return "<br>".join(lines)


def check_size(size: int, limit: int) -> None:
    if size > limit:
        raise Stop("LIMIT", "PoC의 문서 크기 한도를 넘었습니다. 일부만 저장하지 않고 중단했습니다.")


@dataclass
class NestedCell:
    """Text fragments and child grids in their original order. Never raw HTML."""

    parts: list[str | list[list[object]]]


def _html_table(rows: list) -> str:
    def cell_html(cell) -> str:
        parts = cell.parts if isinstance(cell, NestedCell) else [cell]
        return "".join(
            html.escape(part, quote=False).replace("\n", "<br>") if isinstance(part, str) else _html_table(part)
            for part in parts
        )

    lines = ["<table>"]
    for row in rows:
        lines.append("<tr>" + "".join(f"<td>{cell_html(cell)}</td>" for cell in row) + "</tr>")
    return "\n".join([*lines, "</table>"])


def _plain_table(rows: list) -> str:
    def cell_text(cell) -> str:
        if isinstance(cell, str):
            return cell
        return "\n".join(part if isinstance(part, str) else _plain_table(part) for part in cell.parts)

    return "\n".join("\t".join(map(cell_text, row)) for row in rows)


class Builder:
    """Probe mode keeps counts only. It never builds a plaintext preview or Markdown."""

    def __init__(self, report: Report, retain: bool):
        self.report = report
        self.retain = retain
        self._blocks: list[tuple[str, str, str | list]] = []

    def _measure(self, text: str) -> None:
        check_size(self.report.count("characters", len(text)), MAX_CHARS)

    def text(
        self,
        value: object,
        *,
        level: int = 0,
        marker: str = "",
        label: str = "",
        kind: str = "paragraphs",
        content: bool = True,
    ) -> None:
        text = clean(value)
        if not text and not label:
            return
        if content and text:
            self._measure(text)
        self.report.count(kind)
        if self.retain:
            prefix = "#" * min(6, level) + " " if level else marker
            self._blocks.append(("list" if marker else "text", prefix, label + text))

    def table(self, rows: list[list[object]]) -> None:
        normalized, nonempty = self._normalize_table(rows, 1)
        if self.retain and nonempty:
            self._blocks.append(("table", "", normalized))

    def _normalize_table(self, rows: list, depth: int) -> tuple[list, bool]:
        check_size(depth, MAX_TABLE_DEPTH)
        width = max(map(len, rows), default=0)
        if not width:
            return [], False
        check_size(width, MAX_COLUMNS)
        check_size(self.report.count("cells", width * len(rows)), MAX_CELLS)
        normalized = []
        nonempty = False
        for row in rows:
            values = []
            for cell in row:
                if isinstance(cell, NestedCell):
                    parts = []
                    for item in cell.parts:
                        if isinstance(item, list):
                            part, has_text = self._normalize_table(item, depth + 1)
                            nonempty |= has_text
                        else:
                            part = clean(item)
                            if part:
                                self._measure(part)
                                nonempty = True
                        if self.retain:
                            parts.append(part)
                    if self.retain:
                        values.append(NestedCell(parts))
                else:
                    value = clean(cell)
                    if value:
                        self._measure(value)
                        nonempty = True
                    if self.retain:
                        values.append(value)
            if self.retain:
                normalized.append(values + [""] * (width - len(values)))
        if nonempty:
            self.report.count("tables")
            if depth > 1:
                self.report.count("nested_tables")
        return normalized, nonempty

    def render(self) -> tuple[str, str]:
        markdown: list[str] = []
        plain: list[str] = []
        last = ""
        for kind, prefix, block in self._blocks:
            if isinstance(block, str):
                md = prefix + escape(block)
                raw = block
            else:
                if any(isinstance(cell, NestedCell) for row in block for cell in row):
                    md = _html_table(block)
                else:
                    rows = ["| " + " | ".join(map(escape, row)) + " |" for row in block]
                    rows.insert(1, "| " + " | ".join(["---"] * len(block[0])) + " |")
                    md = "\n".join(rows)
                raw = _plain_table(block)
            if last:
                markdown.append("\n" if kind == last == "list" else "\n\n")
            markdown.append(md)
            plain.append(raw)
            last = kind
        return "".join(markdown).strip() + "\n", "\n\n".join(plain) + "\n"
