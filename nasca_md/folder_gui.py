"""Selection and status for a folder job. All Tk updates stay on the UI thread."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

from .batch import Document, Options, Outcome, convert_selected, scan_folder
from .diagnostics import summary
from .model import Stop

IDLE = "하위 폴더를 포함해 DOC · DOCX · PPT · PPTX 파일을 찾습니다."


class FolderPanel(ttk.Frame):
    def __init__(self, parent, info: dict, on_busy):
        super().__init__(parent, padding=(0, 10, 0, 0))
        self.on_busy = on_busy
        self.folder: Path | None = None
        self.docs: list[Document] = []
        self.selected: set[Document] = set()
        self.rows: dict[Document, str] = {}
        self.outcomes: dict[Document, Outcome] = {}
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        self.busy = False
        self.total = 0
        self.done = 0
        self.approved = tk.BooleanVar(value=False)
        self.use_ocr = tk.BooleanVar(value=False)
        self.input_name = tk.StringVar(value="입력 폴더와 모든 하위 폴더를 검색합니다.")
        self.output_name = tk.StringVar(value="입력 폴더 안의 output에 하위 폴더 구조를 유지합니다.")
        self.status = tk.StringVar(value=IDLE)
        self.count = tk.StringVar()
        self.languages = info["ocr_languages"]
        self.language = "ko" if "ko" in self.languages else next(iter(self.languages), "ko")
        self.has_office = bool(info["pywin32"])
        self._paths()
        self._list()
        self._actions()
        self.refresh()

    def _paths(self):
        panel = ttk.Frame(self, padding=(14, 10), style="Panel.TFrame")
        panel.pack(fill="x")
        panel.columnconfigure(1, weight=1)
        self.browse_btn = ttk.Button(panel, text="입력 폴더 선택", command=self.choose)
        self.browse_btn.grid(row=0, column=0, sticky="ew")
        ttk.Label(panel, text="저장 위치", style="Panel.TLabel", anchor="center").grid(row=1, column=0, sticky="ew")
        self.entries = []
        for i, var in enumerate((self.input_name, self.output_name)):
            entry = ttk.Entry(panel, textvariable=var, state="readonly", width=30)
            entry.grid(row=i, column=1, sticky="ew", padx=12, pady=3, ipady=4)
            self.entries.append(entry)
        self.reload_btn = ttk.Button(panel, text="새로고침", command=lambda: self.load_folder(self.folder))
        self.reload_btn.grid(row=0, column=2, sticky="ew")
        self.open_btn = ttk.Button(panel, text="output 열기", command=self.open_output)
        self.open_btn.grid(row=1, column=2, sticky="ew", pady=(6, 0))

    def _list(self):
        tools = ttk.Frame(self)
        tools.pack(fill="x", pady=(12, 6))
        ttk.Label(tools, textvariable=self.count, style="Count.TLabel").pack(side="left")
        self.all_btn = ttk.Button(tools, text="전체 선택", command=lambda: self.select(self.docs))
        self.none_btn = ttk.Button(tools, text="선택 해제", command=lambda: self.select([]))
        self.failed_btn = ttk.Button(tools, text="실패만 선택", command=self.select_failed)
        for btn in (self.failed_btn, self.none_btn, self.all_btn):
            btn.pack(side="right", padx=(6, 0))

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        cols = (
            ("mark", "선택", 56, False), ("name", "파일 경로 · 하위 폴더 포함", 310, True),
            ("size", "용량", 82, False), ("stage", "상태", 114, False),
            ("detail", "저장 파일 / 안내", 270, True),
        )
        self.tree = ttk.Treeview(
            box, columns=[c[0] for c in cols], show="headings", selectmode="none", height=7,
        )
        for key, title, width, stretch in cols:
            anchor = "w" if stretch else "center"
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, minwidth=110 if stretch else width, stretch=stretch)
        self.tree.tag_configure("checked", background="#dff3ee")
        self.tree.tag_configure("ok", foreground="#00695d")
        self.tree.tag_configure("error", foreground="#a32f27")
        self.tree.tag_configure("active", background="#fff0cb", foreground="#6c4000")
        self.path_font = font.Font(root=self, font=ttk.Style(self).lookup("Treeview", "font"))
        horizontal = ttk.Scrollbar(box, orient="horizontal", command=self.tree.xview)
        horizontal.pack(fill="x", side="bottom")
        scroll = ttk.Scrollbar(box, orient="vertical", command=self.tree.yview)
        scroll.pack(fill="y", side="right")
        self.tree.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<Button-1>", self._click)
        self.tree.bind("<space>", self._space)
        self.tree.bind("<Return>", self._details)
        self.tree.bind("<Control-a>", lambda _: self.select(self.docs))
        self.tree.bind("<Motion>", self._show_path)
        self.tree.bind("<Leave>", lambda _: self.note.configure(text=self.hint))
        self.empty = ttk.Label(self.tree, text=IDLE, style="Empty.TLabel")
        self.empty.place(relx=0.5, rely=0.58, anchor="center")

    def _actions(self):
        panel = ttk.Frame(self, style="Panel.TFrame", padding=(14, 8))
        panel.pack(fill="x", pady=(10, 0))
        self.ocr_check = ttk.Checkbutton(
            panel, text="PPT 배치 OCR 보조 (임시 PNG 허용)", variable=self.use_ocr, command=self._reset_approval,
        )
        self.ocr_check.pack(side="right")
        ttk.Label(panel, text="PPT 좌우 배치 자동 판별", style="Panel.TLabel").pack(side="left", padx=(0, 22))
        self.note = ttk.Label(self, style="Note.TLabel")
        self.note.pack(fill="x", pady=(6, 4))
        row = ttk.Frame(self, style="Panel.TFrame", padding=(14, 9))
        row.pack(fill="x")
        self.confirm = ttk.Checkbutton(
            row, text="선택한 문서의 추출 및 저장이 허용됩니다.", variable=self.approved, command=self.refresh,
        )
        self.confirm.pack(side="left")
        self.convert_btn = ttk.Button(row, text="선택 문서 변환", style="Main.TButton", command=self.start)
        self.convert_btn.pack(side="right")
        self.stop_btn = ttk.Button(row, text="중지", command=self.request_stop)
        self.stop_btn.pack(side="right", padx=8)
        self.bar = ttk.Progressbar(self, mode="determinate")
        self.bar.pack(fill="x", pady=(0, 6))
        ttk.Label(self, textvariable=self.status, style="Note.TLabel", width=20).pack(fill="x")

    def choose(self):
        name = filedialog.askdirectory(
            parent=self, title="변환할 문서가 있는 폴더 선택", mustexist=True,
            initialdir=str(self.folder) if self.folder else None,
        )
        if name:
            self.load_folder(Path(name))

    def open_output(self):
        if self.folder and not self.busy:
            try:
                os.startfile(str(self.folder / "output"), "explore")
            except OSError:
                self.status.set("저장 폴더를 열 수 없습니다. 경로와 권한을 확인하세요.")

    def _reset_approval(self):
        self.approved.set(False)
        self.refresh()

    def _show_path(self, event):
        iid = self.tree.identify_row(event.y)
        text = str(self.docs[int(iid)].path.relative_to(self.folder)) if iid else self.hint
        self.note.configure(text=text)

    def _click(self, event):
        if self.busy or self.tree.identify_region(event.x, event.y) != "cell":
            return
        iid = self.tree.identify_row(event.y)
        if iid:
            self.tree.focus_set()
            self.tree.focus(iid)
            if self.tree.identify_column(event.x) in ("#4", "#5") and self.docs[int(iid)] in self.outcomes:
                self._details()
            else:
                self._space()
            return "break"

    def _details(self, event=None):
        iid = self.tree.focus()
        if iid and not self.busy and (item := self.outcomes.get(self.docs[int(iid)])):
            body = summary(item.report)
            if item.target:
                body += f"\n\n변환본    {item.target.relative_to(self.folder)}"
            messagebox.showinfo(str(item.document.path.relative_to(self.folder)), body, parent=self)
        return "break"

    def _space(self, event=None):
        iid = self.tree.focus()
        if iid and not self.busy:
            doc = self.docs[int(iid)]
            self.selected.symmetric_difference_update({doc})
            self._paint(doc)
            self._reset_approval()
        return "break"

    def select(self, docs):
        if not self.busy:
            chosen = set(docs)
            changed = chosen ^ self.selected
            self.selected = chosen
            for doc in changed:
                self._paint(doc)
            self._reset_approval()
        return "break"

    def select_failed(self):
        self.select(doc for doc, result in self.outcomes.items() if not result.report.ok)

    def _paint(self, doc, progress=None):
        tag, stage, detail = "", "대기", ""
        selected = doc in self.selected
        if progress:
            stage, tag = progress, "active" if progress not in ("순서 대기", "미처리") else ""
        elif doc in self.outcomes:
            item = self.outcomes[doc]
            if item.report.ok:
                tag, stage, detail = "ok", "완료", item.target.name
                if item.report.counts.get("split_slides"):
                    detail += f" · 좌우 {item.report.counts['split_slides']}장"
                if item.report.counts.get("nested_tables"):
                    detail += f" · 중첩 표 {item.report.counts['nested_tables']}개"
            else:
                tag, stage = "error", "실패"
                detail = f"{item.report.code} · {item.report.message}"
        tags = tuple(t for t in (tag, "checked" if selected and tag != "active" else "") if t)
        unit = f"{doc.size / 1048576:.1f} MB" if doc.size >= 1048576 else f"{doc.size / 1024:.0f} KB"
        relative = str(doc.path.relative_to(self.folder))
        self.tree.item(self.rows[doc], values=("☑" if selected else "☐", relative, unit, stage, detail), tags=tags)

    def refresh(self):
        idle = not self.busy
        checked = len(self.selected)
        self.count.set(f"문서 {len(self.docs)}개    ·    선택 {checked}개")
        self.convert_btn.configure(text=f"선택 {checked}개 변환" if checked else "선택 문서 변환")
        ppt = any(d.path.suffix.lower() in {".ppt", ".pptx"} for d in self.selected)
        if not ppt:
            self.use_ocr.set(False)
        for btn, enabled in (
            (self.browse_btn, idle), (self.reload_btn, idle and self.folder),
            (self.open_btn, idle and self.folder and (self.folder / "output").is_dir()),
            (self.all_btn, idle and checked < len(self.docs)), (self.none_btn, idle and checked),
            (self.failed_btn, idle and any(not o.report.ok for o in self.outcomes.values())),
            (self.confirm, idle and checked),
            (self.ocr_check, idle and ppt and self.languages),
            (self.convert_btn, idle and self.approved.get() and checked),
            (self.stop_btn, self.busy and not self.stop.is_set()),
        ):
            btn.state(["!disabled"] if enabled else ["disabled"])
        if not self.has_office:
            note = "Office 변환에는 현재 Python에 requirements.txt의 pywin32가 필요합니다. 환경 정보를 확인하세요."
        elif ppt and not self.languages:
            note = "PPT는 도형 좌표로 좌우 배치를 읽습니다. OCR 보조는 Windows OCR과 winrt가 필요합니다."
        else:
            note = "PPT는 좌우 배치를 자동 판별합니다. 기존 파일은 유지하고 새 파일명에 번호를 붙입니다."
        self.hint = note
        self.note.configure(text=note, width=20)

    def load_folder(self, folder: Path):
        if self.busy or not folder:
            return
        self.folder = folder.absolute()
        self.input_name.set(str(self.folder))
        self.output_name.set(str(self.folder / "output"))
        for entry in self.entries:
            entry.xview_moveto(1)
        self.docs, self.rows, self.selected, self.outcomes = [], {}, set(), {}
        self.tree.delete(*self.tree.get_children())
        self.tree.column("name", minwidth=310, width=310)
        self.tree.xview_moveto(0)
        self.approved.set(False)
        self.total = self.done = 0
        self.stop.clear()
        self.bar.configure(value=0)
        self.status.set("하위 폴더에서 파일 이름과 크기를 확인하고 있습니다.")
        self.empty.configure(text="문서 목록을 불러오는 중입니다.")
        self.empty.place(relx=0.5, rely=0.58, anchor="center")

        def scan():
            skipped = 0

            def skip():
                nonlocal skipped
                skipped += 1

            docs = scan_folder(folder, stop=self.stop, on_skip=skip)
            self.events.put(("scan", docs, skipped))

        self._launch(scan)

    def _show_files(self, docs, skipped):
        self.docs = docs
        if docs:
            self.empty.place_forget()
            longest = 310
            for i, doc in enumerate(docs):
                self.rows[doc] = self.tree.insert("", "end", iid=str(i))
                self._paint(doc)
                longest = max(longest, self.path_font.measure(str(doc.path.relative_to(self.folder))) + 22)
            self.tree.column("name", minwidth=longest, width=longest)
            self.tree.focus("0")
            self.status.set("파일 경로를 클릭하거나 스페이스 키로 선택하세요. 저장할 때 하위 폴더 구조를 유지합니다.")
        else:
            self.empty.configure(text="선택한 폴더에 DOC, DOCX, PPT, PPTX 파일이 없습니다.")
            self.status.set("다른 입력 폴더를 선택하거나 새로고침하세요.")
        if skipped:
            self.status.set(f"검색 중 {skipped}개 항목을 읽지 못했습니다. 접근 권한과 폴더 상태를 확인하세요.")

    def start(self):
        if self.busy or not self.approved.get() or not self.selected or not self.folder:
            return
        chosen = [doc for doc in self.docs if doc in self.selected]
        self.done, self.total = 0, len(chosen)
        self.bar.configure(maximum=self.total, value=0)
        options = Options(
            approved=True, layout_ocr=self.use_ocr.get(), language=self.language,
            timeout=600 if self.use_ocr.get() else 300,
        )
        self.stop.clear()
        self.approved.set(False)
        for doc in chosen:
            self.outcomes.pop(doc, None)
            self._paint(doc, "순서 대기")
        self.status.set(f"선택한 문서 {self.total}개를 순서대로 처리합니다.")

        def run():
            results = []
            for item in convert_selected(
                self.folder, chosen, options, stop=self.stop,
                on_progress=lambda doc, status: self.events.put(("progress", doc, status)),
            ):
                results.append(item)
                self.events.put(("result", item))
            self.events.put(("summary", results))

        self._launch(run)

    def request_stop(self):
        if self.busy:
            self.stop.set()
            self.status.set("현재 문서를 마치고 중지합니다." if self.total else "폴더 검색을 중지합니다.")
            self.refresh()

    def _launch(self, action):
        self.busy = True
        self.on_busy(True)
        self.refresh()

        def worker():
            try:
                action()
            except Stop as exc:
                self.events.put(("error", str(exc)))
            except OSError:
                self.events.put(("error", "폴더 상태와 접근 권한을 확인한 뒤 다시 시도하세요."))
            finally:
                self.events.put(("end",))

        threading.Thread(target=worker, daemon=True).start()
        self.after(60, self._poll)

    def _poll(self):
        while True:
            try:
                kind, *data = self.events.get_nowait()
            except queue.Empty:
                self.after(90, self._poll)
                return
            if kind == "scan":
                self._show_files(*data)
            elif kind == "progress":
                doc, status = data
                self._paint(doc, status)
                self.tree.see(self.rows[doc])
                if not self.stop.is_set():
                    self.status.set(f"{self.done + 1} / {self.total}    {status}    ·    {doc.path.relative_to(self.folder)}")
            elif kind == "result":
                item = data[0]
                self.outcomes[item.document] = item
                self.done += 1
                self.bar.configure(value=self.done)
                self._paint(item.document)
            elif kind == "summary":
                results = data[0]
                success = sum(r.report.ok for r in results)
                text = f"변환 완료 {success}개   ·   실패 {self.done - success}개"
                if self.done < self.total:
                    text += f"   ·   미처리 {self.total - self.done}개"
                self.status.set(text + "      상태나 저장 파일을 클릭하면 상세 결과가 열립니다.")
            elif kind == "error":
                self.status.set(data[0])
                self.empty.configure(text=data[0])
            elif kind == "end":
                self.busy = False
                for doc in self.selected - self.outcomes.keys():
                    self._paint(doc, "미처리")
                self.on_busy(False)
                self.refresh()
                return
