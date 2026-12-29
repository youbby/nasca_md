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

_CONTROL = re.compile(r"[\x00-\x08\x0e-\x1f\x7f-\x9f\u00ad\u200b\u2060\ufeff]")
_SPACES = re.compile(r"[ \t\u00a0\u1680\u2000-\u200a\u202f\u205f\u3000]+")
_REFERENCE = re.compile(r"&(?:#[0-9]{1,8}|#[xX][0-9a-fA-F]{1,6}|[a-zA-Z][a-zA-Z0-9]{1,31});")
_OFFICE_CONTROL = re.compile(r"_x(00(?:[01][0-9a-f]|7f))_", re.IGNORECASE)
_SPECIAL = re.compile(r"([`*\[\]]|\\(?=[^\w\s]|_|$)|(?<![^\W_])_|_(?![^\W_])|~(?=~)|(?<=~)~)")
_PREFIX = re.compile(r"^(#|>|[+\-](?=\s|$)|-(?=--+$)|=(?==*$)|\d{1,9}[.)](?=\s))")


def _decode_reference(match: re.Match) -> str:
    token = match[0][1:-1]
    if token.startswith("#"):
        number = token[1:]
        code = int(number[1:], 16) if number.startswith(("x", "X")) else int(number)
        if code <= 0x10FFFF and not 0xD800 <= code <= 0xDFFF:
            return chr(code)
        return match[0]
    return html.entities.html5.get(token + ";", match[0])


def decode_references(text: str) -> str:
    """Only complete, recognized entities. Leave ordinary ampersands and identifiers alone."""
    if "&" not in text:
        return text
    # A previous conversion may have escaped the ampersand of a reference.
    if "&amp;" in text:
        text = re.sub(r"&amp;(?=#(?:[0-9]{1,8}|[xX][0-9a-fA-F]{1,6});|[a-zA-Z][a-zA-Z0-9]{1,31};)", "&", text)
    return _REFERENCE.sub(_decode_reference, text)


def clean(value: object, *, decode: bool = True) -> str:
    if value is None:
        return ""
    text = str(value)
    if decode:
        text = decode_references(text)
        text = _OFFICE_CONTROL.sub(lambda m: chr(int(m[1], 16)), text)
    text = re.sub(r"[\r\v\f\u2028\u2029]", "\n", text.replace("\r\n", "\n"))
    text = _CONTROL.sub("", text).strip()
    # A formula can intentionally contain repeated spaces inside a string literal.
    return "\n".join(
        line.strip() if line.lstrip().startswith("=") else _SPACES.sub(" ", line).strip()
        for line in text.split("\n")
    )


def escape(text: str, *, cell: bool = False, continuation: str = "") -> str:
    """Protect Markdown syntax without changing ordinary comparisons, IDs or ranges."""
    lines = []
    for line in text.split("\n"):
        line = re.sub(r"<(?=[A-Za-z/!?])", "&lt;", line.strip())
        line = _SPECIAL.sub(r"\\\1", line)
        if cell:
            line = line.replace("|", r"\|")
        line = _PREFIX.sub(lambda m: m[0][:-1] + "\\" + m[0][-1], line)
        lines.append(line)
    return ("<br>" if cell else "\n" + continuation).join(lines)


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
    for index, row in enumerate(rows):
        tag = "th" if index == 0 else "td"
        lines.append("<tr>" + "".join(f"<{tag}>{cell_html(cell)}</{tag}>" for cell in row) + "</tr>")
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
                # A single newline in a GitHub Markdown paragraph is a soft break.
                # Preserve explicit Office line breaks without inserting HTML into prose.
                text = escape(block, continuation=" " * len(prefix) if kind == "list" else "")
                md = prefix + text.replace("\n", "  \n")
                raw = block
            else:
                if any(isinstance(cell, NestedCell) for row in block for cell in row):
                    md = _html_table(block)
                else:
                    rows = ["| " + " | ".join(escape(value, cell=True) for value in row) + " |" for row in block]
                    rows.insert(1, "| " + " | ".join(["---"] * len(block[0])) + " |")
                    md = "\n".join(rows)
                raw = _plain_table(block)
            if last:
                markdown.append("\n" if kind == last == "list" else "\n\n")
            markdown.append(md)
            plain.append(raw)
            last = kind
        return "".join(markdown).strip() + "\n", "\n\n".join(plain) + "\n"
