"""Read-only, local Markdown input and the subset emitted by this converter."""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field
from html.parser import HTMLParser
from pathlib import Path
from threading import Event

from .history import is_link
from .markdown import MAX_CELLS, MAX_TABLE_DEPTH, decode_references
from .model import Stop

MAX_VIEW_BYTES = 16 * 1024 * 1024
MAX_VIEW_LINES = 100_000


def output_files(root: Path, cancel: Event | None = None) -> tuple[list[Path], int]:
    """List names only. No document is opened until it is selected."""
    files = []
    skipped = 0
    pending = [root]
    while pending:
        current = pending.pop()
        try:
            if is_link(current):
                continue
            with os.scandir(current) as entries:
                for entry in entries:
                    if cancel and cancel.is_set():
                        return [], 0
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not entry.name.startswith(".slide-"):
                                pending.append(Path(entry.path))
                        elif (
                            entry.name.lower().endswith(".md") and not entry.name.startswith("~$")
                            and entry.is_file(follow_symlinks=False)
                        ):
                            files.append(Path(entry.path))
                    except OSError:
                        skipped += 1
        except FileNotFoundError:
            if current != root:
                skipped += 1
        except OSError:
            skipped += 1

    def tree_order(path):
        # Show subfolders before files at each level, including deep branches.
        parts = path.relative_to(root).parts
        return [(0, folder.casefold()) for folder in parts[:-1]] + [(1, path.name.casefold())]

    return sorted(files, key=tree_order), skipped


def read_source(path: Path, root: Path | None = None) -> str:
    if path.suffix.lower() != ".md" or ":" in path.name:
        raise Stop("NOT_MARKDOWN", "확장자가 .md인 파일을 선택하세요.")
    if root is not None:
        if not path.is_relative_to(root) or ".." in path.relative_to(root).parts:
            raise Stop("OUTSIDE", "현재 output 폴더 안의 파일을 선택하세요.")
        current = root
        for part in path.relative_to(root).parts:
            if is_link(current):
                raise Stop("LINK", "연결된 폴더의 문서는 열 수 없습니다. 목록을 새로고침하세요.")
            current /= part
    if is_link(path) or not path.is_file():
        raise Stop("NOT_FOUND", "원본 MD 파일을 찾을 수 없습니다. 목록을 새로고침하세요.")
    with path.open("rb") as stream:
        data = stream.read(MAX_VIEW_BYTES + 1)
    if len(data) > MAX_VIEW_BYTES:
        raise Stop("VIEW_LIMIT", "뷰어는 16 MB까지 열 수 있습니다. 문서를 나누어 확인하세요.")
    source = data.decode("utf-8-sig")
    if "\x00" in source:
        raise Stop("BINARY", "텍스트로 읽을 수 없는 내용이 있습니다. 파일 형식을 확인하세요.")
    if not source.strip():
        raise Stop("EMPTY", "내용이 비어 있는 Markdown 파일입니다.")
    return source.replace("\r\n", "\n").replace("\r", "\n")


@dataclass
class Paragraph:
    kind: str
    text: str


@dataclass
class Table:
    # Each cell holds text and child tables in their original order.
    rows: list[list[list[str | Table]]] = field(default_factory=list)


_SEPARATOR = re.compile(r":?-{3,}:?")
_HEADING = re.compile(r"^ {0,3}(#{1,6})\s+(.+)")
_LIST = re.compile(r"^([ \t]*)([-+*]|\d{1,9}[.)])\s+(.*)")
_INLINE = re.compile(
    r"\\[^\w\s]|\\_|`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|"
    r"\*[^*\n]+\*|(?<!\w)_[^_\n]+_(?!\w)|!?\[[^\[\]\n]*\]\([^\n)]*\)|<br\s*/?>", re.IGNORECASE
)


def _visible(value: str) -> str:
    # Older output may contain an escaped numeric space such as &amp;#160;.
    value = decode_references(value)
    return value.replace("\u00a0", " ").replace("\u200b", "").replace("\x00", "")


def inline(text: str):
    """Yield literal strings and a display style. Never resolve a link or an image."""
    start = 0
    for match in _INLINE.finditer(text):
        token = match[0]
        if start < match.start():
            yield _visible(text[start:match.start()]), ""
        start = match.end()
        if token.startswith("\\"):
            yield token[1:], ""
        elif token.startswith("`"):
            yield token[1:-1], "mono"
        elif token.startswith(("*", "_")):
            bold = token.startswith(("**", "__"))
            yield _visible(token[2:-2] if bold else token[1:-1]), "bold" if bold else "italic"
        elif token.startswith("<"):
            yield "\n", ""
        else:
            image = token.startswith("!")
            caption, address = token[2 if image else 1:-1].split("](", 1)
            yield ("[그림] " if image else "") + _visible(caption or address), "link"
    if start < len(text):
        yield _visible(text[start:]), ""


def literal(text: str) -> str:
    return "".join(value for value, _ in inline(text))


def _cells(line: str) -> list[str]:
    """Split at unescaped pipes, with or without leading and trailing fences."""
    line = line.strip()
    parts = []
    start = 0
    for m in re.finditer(r"\\.|[|]", line):
        if m[0] == "|":
            if m.start() > 0:
                parts.append(line[start:m.start()].strip())
            start = m.end()
    if start < len(line):
        parts.append(line[start:].strip())
    return parts


class _HtmlTable(HTMLParser):
    """Interpret only the table structure. Other HTML stays inert text."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.stack: list[Table] = []
        self.root = None
        self.count = 0

    def handle_starttag(self, tag, attrs):
        if tag == "table":
            if len(self.stack) >= MAX_TABLE_DEPTH:
                raise ValueError("table depth")
            table = Table()
            if self.stack:
                self.stack[-1].rows[-1][-1].append(table)
            elif self.root is None:
                self.root = table
            else:
                raise ValueError("multiple tables")
            self.stack.append(table)
        elif tag == "tr":
            self.stack[-1].rows.append([])
        elif tag in ("td", "th"):
            self.count += 1
            if self.count > MAX_CELLS:
                raise ValueError("cell limit")
            self.stack[-1].rows[-1].append([])
        elif tag == "br":
            self.handle_data("\n")
        elif tag not in ("thead", "tbody", "tfoot"):
            raise ValueError("unknown element")

    def handle_endtag(self, tag):
        if tag == "table":
            table = self.stack.pop()
            if not table.rows or not all(table.rows):
                raise ValueError("empty table")
        elif tag not in ("tr", "th", "td", "thead", "tbody", "tfoot", "br"):
            raise ValueError("unknown element")

    def handle_data(self, data):
        if data.isspace() and data != "\n":
            return
        if not self.stack or not self.stack[-1].rows or not self.stack[-1].rows[-1]:
            if data.strip():
                raise ValueError("outside a cell")
            return
        cell = self.stack[-1].rows[-1][-1]
        if cell and isinstance(cell[-1], str):
            cell[-1] += _visible(data)
        else:
            cell.append(_visible(data))


def _read_table(lines, start):
    parser = _HtmlTable()
    i = start
    try:
        while i < len(lines):
            parser.feed(lines[i])
            i += 1
            if not parser.stack:
                parser.close()
                if parser.root:
                    return parser.root, i
                break
    except (ValueError, IndexError, AssertionError):
        i = max(i, start + 1)
    return Paragraph("pre", "\n".join(lines[start:i])), i


def parse(source: str) -> list[Paragraph | Table]:
    """Parse headings, paragraphs, lists, fenced text and Markdown/HTML tables."""
    if source.count("\n") > MAX_VIEW_LINES:
        raise Stop("VIEW_LINES", "줄 수가 많아 MD 원문으로 표시합니다.")
    blocks = []
    lines = source.split("\n")
    i = 0
    while i < len(lines):
        raw = lines[i]
        line = raw.strip()
        i += 1
        if not line:
            continue
        if line.startswith(("```", "~~~")):
            start = i
            while i < len(lines) and not lines[i].strip().startswith(line[:3]):
                i += 1
            blocks.append(Paragraph("pre", "\n".join(lines[start:i])))
            i += 1
        elif re.match(r"^<table(?:\s|>)", line, re.IGNORECASE):
            table, i = _read_table(lines, i - 1)
            blocks.append(table)
        elif (
            "|" in line and i < len(lines) and "|" in lines[i]
            and (rule := _cells(lines[i])) and all(_SEPARATOR.fullmatch(c) for c in rule)
            and len(rule) == len(header := _cells(line))
        ):
            table = Table([[[literal(cell)] for cell in header]])
            i += 1
            cells = len(header)
            while i < len(lines) and "|" in lines[i]:
                row = _cells(lines[i])
                cells += len(row)
                if cells > MAX_CELLS:
                    raise Stop("VIEW_TABLE", "표가 커서 MD 원문으로 표시합니다.")
                table.rows.append([[literal(cell)] for cell in row])
                i += 1
            blocks.append(table)
        elif title := _HEADING.match(raw):
            blocks.append(Paragraph("h" + str(len(title[1])), title[2]))
        elif marker := _LIST.match(raw):
            bullet = marker[2] if marker[2][0].isdigit() else "•"
            blocks.append(Paragraph("list", f"{marker[1]}{bullet}  {marker[3]}"))
        elif line.startswith(">"):
            blocks.append(Paragraph("quote", line[1:].lstrip()))
        elif re.fullmatch(r"-{3,}|\*{3,}|_{3,}", line):
            blocks.append(Paragraph("rule", ""))
        else:
            blocks.append(Paragraph("body", raw.rstrip()))
    return blocks


def table_lines(table: Table, measure, depth=0):
    """Place nested rows inside their parent column using measured pixel tab stops.

    Each line contains (x, text, style) runs, so all table text stays selectable
    and searchable without allocating a Tk widget for every cell.
    """
    widths = [0] * max(len(row) for row in table.rows)
    rows = []
    for index, row in enumerate(table.rows):
        prepared = []
        for col, cell in enumerate(row):
            lines = []
            style = ("subhead" if depth else "column") if index == 0 else ("subcell" if depth else "cell")
            for part in cell:
                if isinstance(part, Table):
                    width, subrows = table_lines(part, measure, depth + 1)
                    widths[col] = max(widths[col], width + 18)
                    for _, subline in subrows:
                        lines.append([(0, "│", "edge")] + [(x + 18, s, tag) for x, s, tag in subline])
                else:
                    for line in part.expandtabs(4).split("\n"):
                        widths[col] = max(widths[col], measure(line))
                        lines.append([(0, line, style)])
            prepared.append(lines or [[(0, "", style)]])
        rows.append(prepared)
    starts = []
    width = 0
    for value in widths:
        starts.append(width)
        width += max(36, value) + 26
    output = []
    for index, row in enumerate(rows):
        shade = "header" if index == 0 else "odd" if index % 2 else "even"
        by_line = [[] for _ in range(max(map(len, row)))]
        for start, cell in zip(starts, row):
            for line, runs in zip(by_line, cell):
                line.extend((start + x, text, tag) for x, text, tag in runs)
        output.extend((shade, line) for line in by_line)
    return width, output
