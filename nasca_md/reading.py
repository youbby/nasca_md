"""GitHub-style light reading surface using only selectable, inert Tk text."""

from __future__ import annotations

import re
import tkinter as tk
from functools import lru_cache
from tkinter import font

from .md_view import ListItem, Table, inline, table_lines
from .theme import DOCUMENT_FONT_SIZE

INK = "#1f2328"
MUTED = "#59636e"
LINE = "#d1d9e0"
SUBTLE = "#f6f8fa"
ACCENT = "#0969da"


class ReadingPane(tk.Text):
    def __init__(self, parent, family):
        super().__init__(
            parent, width=28, height=12, bg="#ffffff", fg=INK, relief="flat", borderwidth=0,
            padx=28, pady=20, exportselection=False, undo=False, state="disabled",
            selectbackground="#b6d7ff", selectforeground=INK, wrap="word", cursor="xterm",
        )
        self.family = family
        self.size = DOCUMENT_FONT_SIZE
        self.tab_tags = {}
        self.is_source = False
        self.bind("<Configure>", self._page)
        self._styles()

    def _page(self, event=None):
        width = event.width if event else self.winfo_width()
        margin = 12 if self.is_source else max(24, (width - self.page_width) // 2)
        if self.winfo_pixels(self.cget("padx")) != margin:
            self.configure(padx=margin)

    def _styles(self):
        face, size = self.family, self.size
        self.page_width = round(62 * size * self.winfo_fpixels("1p"))
        self.configure(font=(face, size))
        self.grid_font = font.Font(root=self, family=face, size=size, weight="bold")
        self.tag_configure("body", spacing1=3, spacing2=4, spacing3=10)
        self.tag_configure("list", lmargin1=12, lmargin2=32, spacing1=2, spacing3=3)
        self.tag_configure("task", foreground=ACCENT, font=("Segoe UI Symbol", size))
        self.tag_configure("quote", lmargin1=2, lmargin2=26, foreground=MUTED, spacing1=4, spacing3=6)
        # Source and code inherit the body font so Korean and Latin use the same face.
        self.tag_configure("pre", wrap="none", background=SUBTLE,
                           lmargin1=13, lmargin2=13, spacing1=4, spacing3=4)
        self.tag_configure("rule", background=LINE, font=(face, -4))
        self.tag_configure("hairline", background=LINE, font=(face, -1))
        self.tag_configure("bold", font=(face, size, "bold"))
        self.tag_configure("italic", font=(face, size, "italic"))
        self.tag_configure("strike", overstrike=True)
        self.tag_configure("mono", background="#eff1f3")
        self.tag_configure("link", foreground=ACCENT, underline=True)
        self.tag_configure("image", foreground=MUTED)
        for n, ratio in enumerate((2, 1.5, 1.25, 1, .875, .875), 1):
            self.tag_configure(
                f"h{n}", font=(face, round(size * ratio), "bold"), foreground=MUTED if n == 6 else INK,
                spacing1=14 if n <= 2 else 9, spacing2=3, spacing3=6,
            )
        self.tag_configure("table", wrap="none", spacing1=5, spacing3=5, tabstyle="tabular")
        self.tag_configure("header", background="#ffffff")
        self.tag_configure("even", background="#ffffff")
        self.tag_configure("odd", background=SUBTLE)
        self.tag_configure("column", font=self.grid_font, foreground=INK)
        self.tag_configure("subhead", font=self.grid_font, foreground=INK)
        self.tag_configure("subcell", foreground=INK)
        self.tag_configure("edge", foreground=LINE)
        self.tag_configure("gap", font=(face, 5))
        self.tag_configure("raw", spacing3=2)
        self.tag_configure("html_tag", foreground="#116329")
        self.tag_configure("html_attr", foreground="#0550ae")
        self.tag_configure("match", foreground=INK, background="#ffdb75")
        self.tag_raise("sel")

    def _highlight_html(self, source):
        # Compute offsets in Unicode characters per line. Never embed an HTML widget.
        for n, line in enumerate(source.split("\n"), 1):
            if len(line) > 4096:
                continue
            for tag in re.finditer(r'</?[\w!:-]+|/?>|"[^"]*"', line):
                style = "html_attr" if tag[0].startswith('"') else "html_tag"
                self.tag_add(style, f"{n}.{tag.start()}", f"{n}.{tag.end()}")

    @staticmethod
    def _runs(text, kind):
        # Tk traverses the existing tagged segments on a line on every insertion.
        # Wrap dense runs at an existing space in the reading surface only.
        runs = 0
        for span in inline(text):
            value = span.text
            if runs >= 64 and not span.style and " " in value:
                head, _, value = value.partition(" ")
                yield head + "\n", (kind,)
                runs = 0
            if value:
                yield value, (kind, span.style) if span.style else (kind,)
                runs = 0 if "\n" in value else runs + 1

    def _parts(self, blocks):
        measure = lru_cache(maxsize=2048)(self.grid_font.measure)
        for block in blocks:
            if isinstance(block, Table):
                yield "\n", ("gap",)
                yield " \n", ("hairline",)
                _, lines = table_lines(block, measure)
                previous = ""
                for shade, runs in lines:
                    if previous == "header" and shade != previous:
                        yield " \n", ("hairline",)
                    previous = shade
                    stops = tuple(x for x, _, _ in runs if x)
                    if stops not in self.tab_tags:
                        tag = f"tabs{len(self.tab_tags)}"
                        self.tab_tags[stops] = tag
                        self.tag_configure(tag, tabs=stops)
                    base = ("table", shade, self.tab_tags[stops])
                    for x, value, style in runs:
                        yield ("\t" if x else "") + value, (*base, style)
                    yield "\n", base
                yield " \n", ("hairline",)
                yield "\n", ("gap",)
            elif isinstance(block, ListItem):
                prefix = " " * block.indent + block.prefix + "  "
                yield prefix, ("list", "task") if block.checked is not None else ("list",)
                yield from self._runs(block.body, "list")
                yield "\n", ("list",)
            elif block.kind == "pre":
                yield block.text + "\n", ("pre",)
                yield "\n", ("gap",)
            elif block.kind == "rule":
                yield " \n", ("rule",)
            else:
                if block.kind == "quote":
                    yield "▍  ", ("quote", "edge")
                yield from self._runs(block.text, block.kind)
                yield "\n", (block.kind,)
                if block.kind in ("h1", "h2"):
                    yield " \n", ("hairline",)
                    yield "\n", ("gap",)

    def display(self, source, blocks, raw=False, *, html=False):
        self.is_source = raw
        self._page()
        self.configure(state="normal", wrap="none" if raw else "word")
        try:
            self.delete("1.0", "end")
            if self.tab_tags:
                self.tag_delete(*self.tab_tags.values())
                self.tab_tags.clear()
            if raw:
                self.insert("end", source, ("raw",))
                if html and len(source) <= 150_000:
                    self._highlight_html(source)
            else:
                batch = []
                for text, tags in self._parts(blocks):
                    if text:
                        batch.extend((text, tags))
                    if len(batch) >= 400:
                        self.insert("end", *batch)
                        batch.clear()
                if batch:
                    self.insert("end", *batch)
            self.mark_set("insert", "1.0")
            self.yview_moveto(0)
            self.xview_moveto(0)
        finally:
            self.configure(state="disabled")

    def find(self, query, backwards=False):
        active = self.tag_ranges("match")
        self.tag_remove("match", "1.0", "end")
        if not query:
            return False
        origin = "end-1c" if backwards else "1.0"
        limit = "1.0" if backwards else "end-1c"
        start = active[0 if backwards else 1] if active else origin
        count = tk.IntVar(master=self)
        pos = self.search(query, start, limit, backwards=backwards, nocase=True, count=count)
        if not pos and start != origin:
            pos = self.search(query, origin, limit, backwards=backwards, nocase=True, count=count)
        if pos:
            self.tag_add("match", pos, f"{pos} + {count.get()} chars")
            self.see(pos)
        return bool(pos)
