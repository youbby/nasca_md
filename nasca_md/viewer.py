"""Offline Markdown tab. All content is drawn as inert text by Tk."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from functools import lru_cache
from pathlib import Path
from tkinter import filedialog, font, ttk

from .md_view import Table, inline, output_files, parse, read_source, table_lines
from .model import Stop

PAPER = "#ffffff"
INK = "#1a3340"
TEAL = "#006e65"
MUTED = "#506574"


class ReadingPane(tk.Text):
    def __init__(self, parent, family):
        super().__init__(
            parent, width=28, height=12, bg=PAPER, fg=INK, relief="flat", borderwidth=0,
            padx=23, pady=17, exportselection=False, undo=False, state="disabled",
            selectbackground="#b7e5dc", selectforeground=INK, wrap="word", cursor="xterm",
        )
        self.family = family
        self.size = 11
        self.tab_tags = {}
        self._styles()

    def _styles(self):
        face, size = self.family, self.size
        self.configure(font=(face, size))
        self.grid_font = font.Font(root=self, family=face, size=size, weight="bold")
        self.tag_configure("body", spacing1=3, spacing2=3, spacing3=6)
        self.tag_configure("list", lmargin1=10, lmargin2=28, spacing1=2, spacing3=3)
        self.tag_configure("quote", lmargin1=15, lmargin2=15, foreground=MUTED, background="#eff5f6",
                           spacing1=5, spacing3=5)
        self.tag_configure("pre", font=("Consolas", size), wrap="none", background="#edf3f6",
                           lmargin1=9, lmargin2=9, spacing1=5, spacing3=5)
        self.tag_configure("rule", background="#d5e1e5", font=(face, 2), spacing3=0)
        self.tag_configure("bold", font=(face, size, "bold"))
        self.tag_configure("italic", font=(face, size, "italic"))
        self.tag_configure("mono", font=("Consolas", size), background="#edf3f6")
        self.tag_configure("link", foreground=TEAL, underline=True)
        for n, delta in enumerate((7, 4, 2, 1, 0, 0), 1):
            self.tag_configure(
                f"h{n}", font=(face, size + delta, "bold"), foreground=TEAL if n == 2 else INK,
                spacing1=11 if n <= 2 else 6, spacing3=6,
            )
        self.tag_configure("table", wrap="none", spacing1=4, spacing3=4, tabstyle="tabular")
        self.tag_configure("header", background="#d8efeb")
        self.tag_configure("even", background="#edf4f6")
        self.tag_configure("odd", background="#f8fbfc")
        self.tag_configure("column", font=self.grid_font, foreground="#114c4a")
        self.tag_configure("subhead", font=self.grid_font, foreground=TEAL)
        self.tag_configure("subcell", foreground="#275063")
        self.tag_configure("edge", foreground="#57a69d")
        self.tag_configure("gap", font=(face, 5))
        self.tag_configure("raw", font=("Consolas", size), spacing3=2)
        self.tag_configure("match", foreground=INK, background="#ffdb75")
        self.tag_raise("sel")

    def _parts(self, blocks):
        measure = lru_cache(maxsize=2048)(self.grid_font.measure)
        for block in blocks:
            if isinstance(block, Table):
                yield "\n", ("gap",)
                _, lines = table_lines(block, measure)
                for shade, runs in lines:
                    stops = tuple(x for x, _, _ in runs if x)
                    if stops not in self.tab_tags:
                        tag = f"tabs{len(self.tab_tags)}"
                        self.tab_tags[stops] = tag
                        self.tag_configure(tag, tabs=stops)
                    base = ("table", shade, self.tab_tags[stops])
                    for x, value, style in runs:
                        yield ("\t" if x else "") + value, (*base, style)
                    yield "\n", base
                yield "\n", ("gap",)
            elif block.kind == "pre":
                yield block.text + "\n", ("pre",)
            elif block.kind == "rule":
                yield " \n", ("rule",)
            else:
                for value, extra in inline(block.text):
                    yield value, (block.kind, extra) if extra else (block.kind,)
                yield "\n", (block.kind,)

    def display(self, source, blocks, raw=False):
        self.configure(state="normal", wrap="none" if raw else "word")
        try:
            self.delete("1.0", "end")
            if self.tab_tags:
                self.tag_delete(*self.tab_tags.values())
                self.tab_tags.clear()
            if raw:
                self.insert("end", source, ("raw",))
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

    def find(self, query, backwards=False, reset=False):
        active = self.tag_ranges("match")
        self.tag_remove("match", "1.0", "end")
        if not query:
            return False
        origin = "end-1c" if backwards else "1.0"
        limit = "1.0" if backwards else "end-1c"
        start = origin if reset or not active else active[0 if backwards else 1]
        count = tk.IntVar(master=self)
        pos = self.search(query, start, limit, backwards=backwards, nocase=True, count=count)
        if not pos and start != origin:
            pos = self.search(query, origin, limit, backwards=backwards, nocase=True, count=count)
        if pos:
            self.tag_add("match", pos, f"{pos} + {count.get()} chars")
            self.see(pos)
        return bool(pos)


class MarkdownViewer(ttk.Frame):
    def __init__(self, parent, output: Path, family: str):
        super().__init__(parent, padding=(0, 10, 0, 0))
        self.output = output.absolute()
        self.path: Path | None = None
        self.source = ""
        self.blocks = []
        self.raw = tk.BooleanVar(self)
        self.query = tk.StringVar(self)
        self.location = tk.StringVar(self, str(self.output))
        self.title = tk.StringVar(self, "열린 문서 없음")
        self.status = tk.StringVar(self)
        self.count = tk.StringVar(self, "파일 0개")
        self.jobs = {}
        self.paths: dict[str, Path] = {}
        self.nodes = {}
        self._header()
        split = ttk.Panedwindow(self, orient="horizontal")
        split.pack(fill="both", expand=True, pady=(10, 5))
        left = ttk.Frame(split, style="Panel.TFrame", width=235)
        right = ttk.Frame(split, style="Panel.TFrame")
        split.add(left, weight=0)
        split.add(right, weight=1)
        self._navigation(left)
        self._reader(right, family)
        ttk.Label(self, textvariable=self.status, style="Note.TLabel", width=20).pack(fill="x")
        self.close_document()

    def _header(self):
        bar = ttk.Frame(self, style="Panel.TFrame", padding=(12, 8))
        bar.pack(fill="x")
        ttk.Label(bar, text="연결 폴더", style="Panel.TLabel").pack(side="left")
        self.open_btn = ttk.Button(bar, text="MD 파일 열기", style="Main.TButton", command=self.choose)
        self.open_btn.pack(side="right")
        self.refresh_btn = ttk.Button(bar, text="목록 새로고침", command=lambda: self.refresh(reload_current=True))
        self.refresh_btn.pack(side="right", padx=(0, 7))
        self.entry = ttk.Entry(bar, width=24, textvariable=self.location, state="readonly")
        self.entry.pack(side="left", fill="x", expand=True, padx=12, ipady=4)
        self.entry.xview_moveto(1)

    def _navigation(self, parent):
        heading = ttk.Frame(parent, style="Panel.TFrame", padding=(11, 10))
        heading.pack(fill="x")
        ttk.Label(heading, text="output", style="Panel.TLabel", foreground=TEAL).pack(side="left")
        ttk.Label(heading, textvariable=self.count, style="Panel.TLabel", foreground=MUTED).pack(side="right")
        self.tree = ttk.Treeview(parent, show="tree", selectmode="browse", height=9)
        self.tree.column("#0", width=220, stretch=True, minwidth=180)
        self.tree.tag_configure("directory", foreground=TEAL)
        self.tree.tag_configure("message", foreground=MUTED)
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.tree.bind("<Return>", self._selected)
        self._scrollbars(parent, self.tree)

    @staticmethod
    def _scrollbars(parent, widget):
        x = ttk.Scrollbar(parent, orient="horizontal", command=widget.xview)
        y = ttk.Scrollbar(parent, orient="vertical", command=widget.yview)
        widget.configure(xscrollcommand=x.set, yscrollcommand=y.set)
        x.pack(side="bottom", fill="x")
        y.pack(side="right", fill="y")
        widget.pack(fill="both", expand=True)

    def _reader(self, parent, family):
        title = ttk.Frame(parent, style="Panel.TFrame", padding=(12, 8))
        title.pack(fill="x")
        self.close_btn = ttk.Button(title, text="닫기", width=5, command=self.close_document)
        self.close_btn.pack(side="right", padx=(9, 0))
        self.raw_btn = ttk.Radiobutton(
            title, text="MD 원문", variable=self.raw, value=True, style="Toolbutton", command=self._render
        )
        self.view_btn = ttk.Radiobutton(
            title, text="읽기", variable=self.raw, value=False, style="Toolbutton", command=self._render
        )
        self.raw_btn.pack(side="right")
        self.view_btn.pack(side="right")
        self.filename = ttk.Entry(title, textvariable=self.title, state="readonly", width=18)
        self.filename.pack(side="left", fill="x", expand=True, padx=(0, 8), ipady=3)
        tools = ttk.Frame(parent, style="Panel.TFrame", padding=(12, 0, 12, 8))
        tools.pack(fill="x")
        ttk.Label(tools, text="찾기", style="Panel.TLabel").pack(side="left", padx=(0, 6))
        self.search = ttk.Entry(tools, textvariable=self.query, width=10)
        self.search.pack(side="left", fill="x", expand=True, ipady=3)
        self.search.bind("<Return>", lambda _: self.find())
        self.search.bind("<Shift-Return>", lambda _: self.find(True))
        self.search.bind("<Escape>", lambda _: self.query.set(""))
        self.query.trace_add("write", self._reset_find)
        self.prev_btn = ttk.Button(tools, text="이전", width=4, command=lambda: self.find(True))
        self.next_btn = ttk.Button(tools, text="다음", width=4, command=self.find)
        self.prev_btn.pack(side="left", padx=(6, 2))
        self.next_btn.pack(side="left")
        self.minus = ttk.Button(tools, text="가−", width=3, command=lambda: self.zoom(-1))
        self.plus = ttk.Button(tools, text="가+", width=3, command=lambda: self.zoom(1))
        self.plus.pack(side="right", padx=(2, 0))
        self.minus.pack(side="right", padx=(12, 0))
        ttk.Separator(parent).pack(fill="x")
        self.text = ReadingPane(parent, family)
        self._scrollbars(parent, self.text)
        self.hint = ttk.Label(self.text, style="Empty.TLabel", justify="center", anchor="center")
        self.controls = (self.close_btn, self.prev_btn, self.next_btn, self.minus, self.plus,
                         self.search, self.view_btn, self.raw_btn)

    def _cancel(self, name):
        if previous := self.jobs.pop(name, None):
            previous.set()

    def _background(self, name, read, finish):
        """Tk never waits for a directory or file. Ignore stale work after switching folders."""
        self._cancel(name)
        cancel = self.jobs[name] = threading.Event()
        results = queue.SimpleQueue()

        def work():
            try:
                results.put((read(cancel), ""))
                return
            except Stop as exc:
                error = str(exc)
            except UnicodeDecodeError:
                error = "UTF-8로 저장된 Markdown 파일을 선택하세요."
            except PermissionError:
                error = "파일을 읽을 권한이 없습니다."
            except (OSError, ValueError):
                error = "파일 또는 폴더를 읽을 수 없습니다. 경로와 접근 권한을 확인하세요."
            except Exception:  # noqa: BLE001 - don't expose document text or leave a worker waiting forever
                error = "문서를 표시할 수 없습니다. 파일 형식과 크기를 확인하세요."
            results.put((None, error))

        def poll():
            if cancel.is_set():
                return
            try:
                value, error = results.get_nowait()
            except queue.Empty:
                self.after(40, poll)
                return
            self.jobs.pop(name, None)
            finish(value, error)

        threading.Thread(target=work, daemon=True).start()
        self.after(15, poll)

    def attach(self, output: Path):
        output = output.absolute()
        if self.output != output:
            self._cancel("list")
            self.close_document()
            self.output = output
            self.location.set(str(output))
            self.entry.xview_moveto(1)
            self._clear_tree()

    def _clear_tree(self):
        self._cancel("tree")
        self.tree.delete(*self.tree.get_children())
        self.tree.column("#0", minwidth=180, width=220)
        self.tree.xview_moveto(0)
        self.paths.clear()
        self.nodes.clear()
        self.count.set("파일 0개")

    def refresh(self, *, reload_current=False):
        self._cancel("tree")
        root = self.output
        if reload_current and self.path and self.path.is_relative_to(root):
            self.open_file(self.path, linked=True)
        self.count.set("불러오는 중")
        self._background("list", lambda cancel: output_files(root, cancel), self._show_tree)

    def _add_entry(self, path, opened, measure):
        current = self.output
        relative = path.relative_to(current)
        parent = ""
        width = 0
        for depth, part in enumerate(relative.parts[:-1]):
            current /= part
            if current not in self.nodes:
                self.nodes[current] = self.tree.insert(
                    parent, "end", text=part, open=opened.get(current, depth == 0), tags=("directory",)
                )
                width = max(width, measure(part) + 28 * (depth + 1) + 12)
            parent = self.nodes[current]
        iid = self.tree.insert(parent, "end", text=path.name)
        self.paths[iid] = path
        self.nodes[path] = iid
        return max(width, measure(path.name) + 28 * len(relative.parts) + 12)

    def _show_tree(self, listing, error):
        if error:
            self._clear_tree()
            self.status.set(error)
            return
        files, skipped = listing
        if files and files == list(self.paths.values()):
            self._finish_tree(skipped)
            return
        opened = {path: self.tree.item(node, "open") for path, node in self.nodes.items() if node not in self.paths}
        self._clear_tree()
        if not files:
            self.tree.insert("", "end", text="MD 파일이 없습니다.", tags=("message",))
            self._finish_tree(skipped)
            return

        # Tk calls belong on the main thread. Return to its event loop between groups.
        cancel = self.jobs["tree"] = threading.Event()
        face = font.Font(root=self, font=ttk.Style(self).lookup("Treeview", "font"))
        glyph_width = lru_cache(maxsize=2048)(face.measure)

        def measure(label):
            return sum(map(glyph_width, label))

        def add_rows(start=0, width=180):
            if cancel.is_set():
                return
            stop = min(start + 200, len(files))
            for path in files[start:stop]:
                width = max(width, self._add_entry(path, opened, measure))
            self.tree.column("#0", width=width, minwidth=width)
            if stop < len(files):
                self.count.set(f"{stop:,} / {len(files):,}개")
                self.after(1, add_rows, stop, width)
            else:
                self.jobs.pop("tree", None)
                self._finish_tree(skipped)

        add_rows()

    def _finish_tree(self, skipped):
        self.count.set(f"파일 {len(self.paths):,}개")
        if self.path and self.path.is_relative_to(self.output) and self.nodes.get(self.path) not in self.paths:
            self.close_document()
        self._mark_current()
        if skipped:
            self.status.set(f"목록에서 읽을 수 없는 항목 {skipped}개를 건너뛰었습니다.")
        elif not self.path:
            self.status.set("왼쪽에서 MD 파일을 선택하세요." if self.paths else
                            "입력 폴더를 선택하고 문서를 변환하거나 MD 파일 열기를 사용하세요.")

    def _mark_current(self):
        if (iid := self.nodes.get(self.path)) in self.paths:
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)

    def _selected(self, event=None):
        selection = self.tree.selection()
        if selection and (path := self.paths.get(selection[0])) and path != self.path:
            self.open_file(path, linked=True)

    def choose(self):
        name = filedialog.askopenfilename(
            parent=self, title="Markdown 문서 열기",
            initialdir=str(self.output) if self.output.is_dir() else None,
            filetypes=[("Markdown", "*.md")],
        )
        if name:
            self.open_file(Path(name))

    def close_document(self):
        self._cancel("file")
        self.path = None
        self.source = ""
        self.blocks = []
        self.query.set("")
        self.raw.set(False)
        self.title.set("열린 문서 없음")
        self.text.display("", [])
        self.tree.selection_remove(*self.tree.selection())
        self.hint.configure(text="왼쪽 목록에서 파일을 선택하거나\nMD 파일 열기를 누르세요.")
        self.hint.place(relx=0.5, rely=0.46, anchor="center")
        self.status.set("읽기 전용    ·    입력 폴더의 output과 하위 폴더를 표시합니다.")
        for widget in self.controls:
            widget.state(["disabled"])

    def open_file(self, path: Path, *, linked=False):
        self.close_document()
        self.path = path.absolute()
        root = self.output if linked else None
        path = self.path
        self.title.set(str(path.relative_to(self.output) if path.is_relative_to(self.output) else path))
        self.filename.xview_moveto(1)
        self._mark_current()
        self.close_btn.state(["!disabled"])
        self.hint.configure(text="문서를 읽고 있습니다.")
        self.status.set("UTF-8 Markdown을 읽고 있습니다.")

        def read(cancel):
            source = read_source(path, root)
            if cancel.is_set():
                return None
            try:
                return source, parse(source), ""
            except Stop as exc:
                return source, [], str(exc)

        self._background("file", read, self._loaded)

    def _loaded(self, data, error):
        if error:
            self.close_document()
            self.status.set(error)
            self.hint.configure(text=error)
            return
        self.source, self.blocks, note = data
        self.hint.place_forget()
        for widget in self.controls:
            widget.state(["!disabled"])
        if not self.blocks:
            self.raw.set(True)
            self.view_btn.state(["disabled"])
        self._render()
        if note:
            self.status.set(note)

    def _render(self, preserve=False):
        position = self.text.yview()[0] if preserve else 0
        self.text.display(self.source, self.blocks, self.raw.get())
        self.text.yview_moveto(position)
        self._reset_find()

    def _reset_find(self, *_):
        self.text.tag_remove("match", "1.0", "end")
        if self.source:
            mode = "MD 원문" if self.raw.get() else "읽기"
            self.status.set(f"{mode}   ·   {len(self.source):,}자   ·   {self.text.size}pt     Ctrl+F로 검색")

    def focus_search(self, event=None):
        if self.source:
            self.search.focus_set()
            self.search.selection_range(0, "end")
            return "break"

    def find(self, backwards=False):
        if not self.source or not self.query.get():
            return self.focus_search()
        if self.text.find(self.query.get(), backwards):
            self.status.set("일치하는 문구를 표시했습니다. Enter는 다음, Shift+Enter는 이전 결과로 이동합니다.")
        else:
            self.status.set("일치하는 문구가 없습니다.")
        return "break"

    def zoom(self, amount):
        self.text.size = max(8, min(22, self.text.size + amount))
        self.text._styles()
        self._render(preserve=True)

    def destroy(self):
        self._cancel("list")
        self._cancel("tree")
        self._cancel("file")
        super().destroy()
