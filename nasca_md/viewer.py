"""GXW-style navigation and an offline Markdown / HTML viewer in one tab."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from functools import lru_cache
from pathlib import Path
from tkinter import filedialog, font, ttk

from .files import available_output
from .html_export import render_html, save_html
from .md_view import output_files, parse, read_source
from .model import Stop
from .reading import ReadingPane
from .theme import (
    BG,
    DOCUMENT_FONT_SIZE,
    FONT,
    HEADER,
    PANEL,
    TAB,
    TEXT,
    icon,
    pack_scrolled,
    status_bar,
)

MODES = {"read": "읽기", "md": "MD 원문", "html": "HTML 코드"}


class MarkdownViewer(ttk.Frame):
    def __init__(self, parent, output: Path, family: str, on_organize=None):
        super().__init__(parent)
        self.on_organize = on_organize
        self.output = output.absolute()
        self.path: Path | None = None
        self.source = self.html = ""
        self.blocks = []
        self.mode = tk.StringVar(self, "read")
        self.query = tk.StringVar(self)
        self.filter_text = tk.StringVar(self)
        self.location = tk.StringVar(self, str(self.output))
        self.title = tk.StringVar(self, "열린 문서 없음")
        self.status = tk.StringVar(self)
        self.count = tk.StringVar(self, "파일 0개")
        self.ratio = tk.StringVar(self, "100%")
        self.jobs = {}
        self.files: list[Path] = []
        self.skipped = 0
        self.paths: dict[str, Path] = {}
        self.nodes = {}
        self.opened = {}
        self.filter_active = False
        self.filter_timer = None
        self.icons = {k: icon(self, k) for k in ("folder", "md", "html")}
        self._header()
        status_bar(self, self.status, "읽기 전용", "UTF-8")
        self.split = tk.PanedWindow(self, orient="horizontal", sashwidth=5, bg=HEADER, bd=0, opaqueresize=True)
        self.split.pack(fill="both", expand=True)
        self.left = tk.Frame(self.split, bg=BG, bd=1, relief="sunken")
        right = tk.Frame(self.split, bg=PANEL)
        self.split.add(self.left, width=286, minsize=180, stretch="never")
        self.split.add(right, minsize=510, stretch="always")
        self._navigation(self.left)
        self._reader(right, family)
        # Hold space for the controls even with Windows display scaling.
        self.update_idletasks()
        self.split.paneconfigure(self.left, minsize=max(180, self.nav_tools.winfo_reqwidth() + 8))
        self.split.paneconfigure(right, minsize=max(510, self.reader_tools.winfo_reqwidth() + 12))
        self.close_document()

    def _header(self):
        bar = ttk.Frame(self, style="Tools.TFrame")
        bar.pack(fill="x")
        self.open_btn = ttk.Button(bar, text="MD 파일 열기", image=self.icons["folder"], compound="left",
                                  command=self.choose)
        self.open_btn.pack(side="left")
        self.nav_btn = ttk.Button(bar, text="내비게이션", command=self.toggle_navigation)
        self.nav_btn.pack(side="left", padx=3)
        self.organize_btn = ttk.Button(bar, text="로컬 LLM 정리", command=self.on_organize, style="Main.TButton")
        if self.on_organize:
            self.organize_btn.pack(side="left", padx=3)
        ttk.Separator(bar, orient="vertical").pack(side="left", fill="y", padx=4)
        ttk.Label(bar, text="연결 폴더").pack(side="left", padx=4)
        self.refresh_btn = ttk.Button(bar, text="목록 새로고침", command=lambda: self.refresh(reload_current=True))
        self.refresh_btn.pack(side="right")
        self.entry = ttk.Entry(bar, width=20, textvariable=self.location, state="readonly")
        self.entry.pack(side="left", fill="x", expand=True, padx=5)
        self.entry.xview_moveto(1)

    def _navigation(self, parent):
        heading = ttk.Frame(parent, style="Band.TFrame")
        heading.pack(fill="x")
        ttk.Label(heading, text="내비게이션", style="Band.TLabel").pack(side="left")
        tk.Button(heading, text="×", bg=HEADER, bd=0, width=2, pady=0, command=self.toggle_navigation).pack(
            side="right"
        )
        tools = self.nav_tools = ttk.Frame(parent, padding=(3, 2))
        tools.pack(fill="x")
        ttk.Label(tools, text="필터").pack(side="left", padx=(1, 4))
        self.filter_entry = ttk.Entry(tools, textvariable=self.filter_text, width=5)
        self.filter_entry.pack(side="left", expand=True, fill="x")
        self.filter_entry.bind("<Escape>", lambda _: self.filter_text.set(""))
        self.filter_text.trace_add("write", self._filter_changed)
        self.clear_filter = ttk.Button(tools, text="×", width=2, command=lambda: self.filter_text.set(""))
        self.clear_filter.pack(side="left", padx=(2, 4))
        self.expand_btn = ttk.Button(tools, text="＋", width=2, command=lambda: self._expand(True))
        self.collapse_btn = ttk.Button(tools, text="－", width=2, command=lambda: self._expand(False))
        self.expand_btn.pack(side="left")
        self.collapse_btn.pack(side="left")
        foot = tk.Frame(parent, bg=TAB, bd=1, relief="raised")
        foot.pack(side="bottom", fill="x")
        tk.Label(foot, text="  output", image=self.icons["folder"], compound="left", bg=TAB, fg=TEXT,
                 font=(FONT, 9, "bold"), padx=7, pady=4).pack(side="left")
        tk.Label(foot, textvariable=self.count, bg=TAB, fg=TEXT, padx=6).pack(side="right")
        self.tree = ttk.Treeview(parent, show="tree", selectmode="browse", style="Nav.Treeview", height=9)
        self.tree.column("#0", width=260, stretch=True, minwidth=180)
        self.tree.tag_configure("directory", foreground=TEXT)
        self.tree.tag_configure("message", foreground="#46536b")
        self.tree.bind("<<TreeviewSelect>>", self._selected)
        self.tree.bind("<Return>", self._selected)
        pack_scrolled(self.tree)

    def toggle_navigation(self):
        hidden = self.tk.getboolean(self.split.panecget(self.left, "hide"))
        self.split.paneconfigure(self.left, hide=not hidden)

    def _expand(self, opened):
        for node in self.nodes.values():
            if node not in self.paths:
                self.tree.item(node, open=opened)

    def _reader(self, parent, family):
        title = ttk.Frame(parent, style="Band.TFrame", padding=(0, 2, 3, 0))
        title.pack(fill="x")
        tabs = []
        for mode, label in MODES.items():
            tab = ttk.Radiobutton(title, text=label, variable=self.mode, value=mode, style="Toolbutton",
                                  command=self._render)
            tab.pack(side="left", padx=(0, 1))
            tabs.append(tab)
        self.view_btn, self.raw_btn, self.html_btn = tabs
        self.close_btn = ttk.Button(title, text="닫기", width=5, command=self.close_document)
        self.close_btn.pack(side="right", padx=(2, 0))
        self.filename = ttk.Entry(title, textvariable=self.title, state="readonly", width=10)
        self.filename.pack(side="left", fill="x", expand=True, padx=4, pady=(0, 2))

        tools = self.reader_tools = ttk.Frame(parent, padding=(5, 3))
        tools.pack(fill="x")
        self.save_btn = ttk.Button(tools, text="HTML 저장", image=self.icons["html"], compound="left",
                                   style="Main.TButton", command=self.export)
        self.save_btn.pack(side="right")
        self.copy_btn = ttk.Button(tools, text="HTML 복사", command=self.copy)
        self.copy_btn.pack(side="right", padx=(2, 3))
        ttk.Label(tools, text="찾기").pack(side="left", padx=(0, 4))
        self.search = ttk.Entry(tools, textvariable=self.query, width=6)
        self.search.pack(side="left", fill="x", expand=True)
        self.search.bind("<Return>", lambda _: self.find())
        self.search.bind("<Shift-Return>", lambda _: self.find(True))
        self.search.bind("<Escape>", lambda _: self.query.set(""))
        self.query.trace_add("write", self._reset_find)
        self.prev_btn = ttk.Button(tools, text="이전", command=lambda: self.find(True))
        self.next_btn = ttk.Button(tools, text="다음", command=self.find)
        self.prev_btn.pack(side="left", padx=(3, 2))
        self.next_btn.pack(side="left")
        ttk.Separator(tools, orient="vertical").pack(side="left", fill="y", padx=5)
        self.minus = ttk.Button(tools, text="−", width=2, command=lambda: self.zoom(-1))
        self.reset_zoom = ttk.Button(tools, textvariable=self.ratio, width=5, command=lambda: self.zoom(0))
        self.plus = ttk.Button(tools, text="+", width=2, command=lambda: self.zoom(1))
        for button in (self.minus, self.reset_zoom, self.plus):
            button.pack(side="left")
        ttk.Separator(tools, orient="vertical").pack(side="left", fill="y", padx=5)
        ttk.Separator(parent).pack(fill="x")
        self.text = ReadingPane(parent, family)
        self.text.bind("<Control-MouseWheel>", lambda e: self.zoom(1 if e.delta > 0 else -1))
        pack_scrolled(self.text)
        self.hint = ttk.Label(self.text, style="Empty.TLabel", justify="center", anchor="center")
        self.controls = (self.organize_btn, self.close_btn, self.prev_btn, self.next_btn, self.minus, self.reset_zoom, self.plus,
                         self.search, self.view_btn, self.raw_btn, self.html_btn, self.copy_btn, self.save_btn)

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

        threading.Thread(target=work, daemon=True).start()
        self.after(15, self._poll, name, cancel, results, finish)

    def _poll(self, name, cancel, results, finish):
        if cancel.is_set():
            return
        try:
            value, error = results.get_nowait()
        except queue.Empty:
            self.after(40, self._poll, name, cancel, results, finish)
            return
        self.jobs.pop(name, None)
        finish(value, error)

    def attach(self, output: Path):
        output = output.absolute()
        if self.output != output:
            self._cancel("list")
            self.close_document()
            self.output = output
            self.location.set(str(output))
            self.entry.xview_moveto(1)
            self.files = []
            self.opened.clear()
            self.skipped = 0
            self.filter_text.set("")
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

    def _add_entry(self, path, measure):
        current = self.output
        relative = path.relative_to(current)
        parent = ""
        width = 0
        for depth, part in enumerate(relative.parts[:-1]):
            current /= part
            if current not in self.nodes:
                raw = depth == 0 and part.casefold() == "raw"
                label = part + "  ·  변환 원문" if raw else part
                self.nodes[current] = self.tree.insert(
                    parent, "end", text=label, image=self.icons["folder"], tags=("directory",),
                    open=self.filter_active or self.opened.get(current, depth == 0 and not raw),
                )
                width = max(width, measure(label) + 16 * (depth + 1) + 34)
            parent = self.nodes[current]
        iid = self.tree.insert(parent, "end", text=path.name, image=self.icons["md"])
        self.paths[iid] = path
        self.nodes[path] = iid
        return max(width, measure(path.name) + 16 * len(relative.parts) + 34)

    def _show_tree(self, listing, error):
        if error:
            self.files = []
            self._clear_tree()
            self.status.set(error)
            return
        self.files, self.skipped = listing
        if self.path and self.path.is_relative_to(self.output) and self.path not in self.files:
            self.close_document()
        self._filter_tree()

    def _filter_changed(self, *_):
        if self.filter_timer is not None:
            self.after_cancel(self.filter_timer)
        self.filter_timer = self.after_idle(self._filter_tree)

    def _filter_tree(self):
        if self.filter_timer is not None:
            self.after_cancel(self.filter_timer)
            self.filter_timer = None
        self._cancel("tree")
        query = self.filter_text.get().strip().casefold().replace("\\", "/")
        files = self.files
        if query:
            files = [p for p in files if query in p.relative_to(self.output).as_posix().casefold()]
        if files and bool(query) == self.filter_active and files == list(self.paths.values()):
            self._finish_tree()
            return
        if not self.filter_active:
            self.opened = {p: self.tree.item(n, "open") for p, n in self.nodes.items() if n not in self.paths}
        self.filter_active = bool(query)
        self._clear_tree()
        if not files:
            message = "일치하는 파일이 없습니다." if query else "MD 파일이 없습니다."
            self.tree.insert("", "end", text=message, tags=("message",))
            self._finish_tree()
            return

        # Tk calls belong on the main thread. Return to its event loop between groups.
        cancel = self.jobs["tree"] = threading.Event()
        face = font.Font(root=self, font=ttk.Style(self).lookup("Treeview", "font"))
        glyph_width = lru_cache(maxsize=2048)(face.measure)

        def measure(label):
            return sum(map(glyph_width, label))

        self._add_rows(files, cancel, measure)

    def _add_rows(self, files, cancel, measure, start=0, width=180):
        if cancel.is_set():
            return
        stop = min(start + 200, len(files))
        for path in files[start:stop]:
            width = max(width, self._add_entry(path, measure))
        self.tree.column("#0", width=width, minwidth=width)
        if stop < len(files):
            self.count.set(f"{stop:,} / {len(files):,}개")
            self.after(1, self._add_rows, files, cancel, measure, stop, width)
        else:
            self.jobs.pop("tree", None)
            self._finish_tree()

    def _finish_tree(self):
        count = f"{len(self.paths):,} / {len(self.files):,}개" if self.filter_active else f"파일 {len(self.files):,}개"
        self.count.set(count)
        self._mark_current()
        if self.skipped:
            self.status.set(f"읽을 수 없는 항목 {self.skipped}개를 건너뛰었습니다.")
        elif not self.path:
            self.status.set("파일을 선택하세요." if self.paths else "표시할 MD 파일이 없습니다.")

    def _mark_current(self):
        if (iid := self.nodes.get(self.path)) in self.paths:
            self.tree.selection_set(iid)
            self.tree.focus(iid)
            self.tree.see(iid)

    def _selected(self, _event=None):
        if "organize" in self.jobs:
            return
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
        self._cancel("html")
        self.path = None
        self.source = self.html = ""
        self.blocks = []
        self.query.set("")
        self.mode.set("read")
        self.title.set("열린 문서 없음")
        self.text.display("", [])
        self.tree.selection_remove(*self.tree.selection())
        self.hint.configure(text="왼쪽 목록에서 파일을 선택하거나 MD 파일 열기를 누르세요.")
        self.hint.place(relx=0.5, rely=0.46, anchor="center")
        self.status.set("열린 문서 없음")
        for widget in self.controls:
            widget.state(["disabled"])

    def open_file(self, path: Path, *, linked=False):
        self.close_document()
        self.path = path.absolute()
        root = self.output if linked else None
        path = self.path
        if linked and self.filter_active and path not in self.nodes:
            self.filter_text.set("")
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
            self.mode.set("md")
            for widget in (self.view_btn, self.html_btn, self.copy_btn, self.save_btn):
                widget.state(["disabled"])
        self._render()
        if note:
            self.status.set(note)

    def _with_html(self, action=None):
        """Build once per open file, only after an explicit request for HTML."""
        if not self.blocks or "html" in self.jobs:
            return
        if self.html:
            if action:
                action(self.html)
            return
        blocks, title = self.blocks, self.path.stem
        self.status.set("HTML 코드로 변환하고 있습니다.")
        self.copy_btn.state(["disabled"])
        self.save_btn.state(["disabled"])

        def finish(value, error):
            self.copy_btn.state(["!disabled"])
            self.save_btn.state(["!disabled"])
            if error:
                if self.mode.get() == "html":
                    self.mode.set("read")
                    self._render()
                self.status.set(error)
                return
            self.html = value
            if self.mode.get() == "html":
                self._render()
            if action:
                action(value)

        self._background("html", lambda _: render_html(blocks, title), finish)

    def copy(self):
        def put(markup):
            try:
                self.clipboard_clear()
                self.clipboard_append(markup)
            except tk.TclError:
                self.status.set("클립보드에 접근할 수 없습니다. HTML 저장을 사용하세요.")
            else:
                self.status.set(f"HTML 코드 {len(markup):,}자를 복사했습니다.")

        self._with_html(put)

    def export(self):
        if not self.path or not self.blocks or "html" in self.jobs:
            return
        source = self.path
        target, _ = available_output(source.with_suffix(".html"))
        chosen = filedialog.asksaveasfilename(
            parent=self, title="HTML 파일 저장", initialdir=str(source.parent), initialfile=target.name,
            defaultextension=".html", filetypes=[("HTML", "*.html")], confirmoverwrite=False,
        )
        if not chosen or source != self.path:
            return
        path = Path(chosen)

        def write(markup):
            try:
                save_html(path, markup)
            except FileExistsError:
                self.status.set("같은 이름의 파일이 있습니다. 다른 이름으로 저장하세요.")
            except Stop as exc:
                self.status.set(str(exc))
            except (OSError, ValueError):
                self.status.set("HTML을 저장할 수 없습니다. 저장 위치와 권한을 확인하세요.")
            else:
                self.status.set(f"HTML 저장 및 확인 완료   ·   {path}")

        self._with_html(write)

    def _render(self, preserve=False):
        mode = self.mode.get()
        if mode == "html" and not self.html:
            self.text.display("", [])
            self._with_html()
            return
        position = self.text.yview()[0] if preserve else 0
        content = self.html if mode == "html" else self.source
        self.text.display(content, self.blocks, raw=mode != "read", html=mode == "html")
        self.text.yview_moveto(position)
        self._reset_find()

    def _reset_find(self, *_):
        self.text.tag_remove("match", "1.0", "end")
        if self.source:
            mode = self.mode.get()
            content = self.html if mode == "html" else self.source
            self.status.set(f"{MODES[mode]}   ·   {len(content):,}자   ·   {self.text.size}pt")

    def focus_search(self):
        if self.source:
            self.search.focus_set()
            self.search.selection_range(0, "end")
            return "break"
        return None

    def find(self, backwards=False):
        if not self.source or not self.query.get():
            return self.focus_search()
        if self.text.find(self.query.get(), backwards):
            self.status.set("일치하는 문구를 표시했습니다. Enter는 다음, Shift+Enter는 이전 결과로 이동합니다.")
        else:
            self.status.set("일치하는 문구가 없습니다.")
        return "break"

    def zoom(self, amount):
        self.text.size = max(8, min(22, self.text.size + amount)) if amount else DOCUMENT_FONT_SIZE
        self.ratio.set(f"{self.text.size / DOCUMENT_FONT_SIZE:.0%}")
        self.text._styles()
        self._render(preserve=True)
        return "break"

    def destroy(self):
        if self.filter_timer is not None:
            self.after_cancel(self.filter_timer)
        for name in list(self.jobs):
            self._cancel(name)
        super().destroy()
