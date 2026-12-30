"""Selection and status for batch jobs. All Tk updates stay on the UI thread."""

from __future__ import annotations

import os
import queue
import threading
import tkinter as tk
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

from . import files
from .batch import Options, Outcome, convert_selected, scan_folder
from .diagnostics import summary
from .history import HISTORY_WARNING, History, clear_history, load_history
from .local_llm import probe_model
from .model import FOLDER_FORMATS, OpenDocument, Source, Stop
from .model_location import installed_models, select_model
from .save_dialog import BatchChoices, choose_outputs
from .theme import BLUE, ERROR, SELECTION, TAB, GridTree, icon, status_bar

IDLE = "하위 폴더를 포함해 DOC · DOCX · PPT · PPTX 파일을 찾습니다."
HISTORY_LABELS = {
    "current": "변환됨", "existing": "기존 결과", "changed": "원본 변경", "missing": "결과 없음", "raw": "원문 저장됨",
}


def _file_version(size: int, modified: int) -> str:
    try:
        when = datetime.fromtimestamp(modified // 1_000_000_000).strftime("%Y-%m-%d %H:%M:%S")
    except (OSError, OverflowError, ValueError):
        when = "수정 시각 확인 불가"
    return f"{when}    ·    {size:,} 바이트"


class FolderPanel(ttk.Frame):
    opened = False

    def __init__(self, parent, info: dict, on_busy, on_view=None, *, model=None):
        super().__init__(parent)
        self.on_busy = on_busy
        self.on_view = on_view
        self.folder: Path | None = None
        self.docs: list[Source] = []
        self.selected: set[Source] = set()
        self.rows: dict[Source, str] = {}
        self.outcomes: dict[Source, Outcome] = {}
        self.written: set[Path] = set()
        self.history = History()
        self.events = queue.SimpleQueue()
        self.stop = threading.Event()
        self.busy = False
        self.clearing = False
        self.total = 0
        self.done = 0
        self.step = ""
        self.approved = tk.BooleanVar(value=False)
        self.use_ocr = tk.BooleanVar(value=False)
        try:
            models = installed_models()
        except Stop:
            models = []
        self.use_llm = tk.BooleanVar(value=bool(models))
        self.model = model if model is not None else tk.StringVar(value=models[0] if models else "")
        self.input_name = tk.StringVar(value="입력 폴더와 모든 하위 폴더를 검색합니다.")
        self.output_name = tk.StringVar(value="정리본은 output, 변환 원문은 output\\raw에 하위 폴더 구조를 유지합니다.")
        self.status = tk.StringVar(value=IDLE)
        self.count = tk.StringVar()
        self.languages = info["ocr_languages"]
        self.language = "ko" if "ko" in self.languages else next(iter(self.languages), "ko")
        self.has_office = bool(info["pywin32"])
        self.folder_icon = icon(self, "folder")
        self._paths()
        self._list()
        self._actions(models)
        self.refresh()

    def _paths(self):
        panel = ttk.Frame(self, style="Tools.TFrame")
        panel.pack(fill="x")
        panel.columnconfigure(1, weight=1)
        self.browse_btn = ttk.Button(panel, text="입력 폴더 선택", image=self.folder_icon,
                                     compound="left", command=self.choose)
        self.browse_btn.grid(row=0, column=0, sticky="ew")
        ttk.Label(panel, text="저장 위치", anchor="center").grid(row=1, column=0, sticky="ew")
        self.entries = []
        for i, var in enumerate((self.input_name, self.output_name)):
            entry = ttk.Entry(panel, textvariable=var, state="readonly", width=30)
            entry.grid(row=i, column=1, sticky="ew", padx=5, pady=1)
            self.entries.append(entry)
        self.reload_btn = ttk.Button(panel, text="새로고침", command=lambda: self.load_folder(self.folder))
        self.reload_btn.grid(row=0, column=2, sticky="ew")
        self.open_btn = ttk.Button(panel, text="output 열기", command=self.open_output)
        self.open_btn.grid(row=1, column=2, sticky="ew", pady=(2, 0))

    def _list(self):
        tools = ttk.Frame(self, style="Band.TFrame", padding=(2, 2))
        tools.pack(fill="x")
        ttk.Label(tools, text="열린 문서" if self.opened else "변환 목록", style="Band.TLabel").pack(side="left")
        ttk.Label(tools, textvariable=self.count, style="Count.TLabel").pack(side="left")
        self.all_btn = ttk.Button(tools, text="전체 선택", command=lambda: self.select(self.docs))
        self.new_btn = ttk.Button(tools, text="신규·변경만 선택", command=self.select_new)
        self.none_btn = ttk.Button(tools, text="선택 해제", command=lambda: self.select([]))
        self.failed_btn = ttk.Button(tools, text="실패만 선택", command=self.select_failed)
        self.history_btn = ttk.Menubutton(tools, text="이력 지우기")
        self.history_menu = tk.Menu(self.history_btn, tearoff=False)
        self.history_menu.add_command(label="선택한 문서 이력 지우기", command=self.forget_selected)
        self.history_menu.add_command(label="현재 폴더 전체 이력 지우기", command=self.forget_folder)
        self.history_btn.configure(menu=self.history_menu)
        for btn in (self.history_btn, self.failed_btn, self.none_btn, self.new_btn, self.all_btn):
            if self.opened and btn in (self.history_btn, self.new_btn):
                continue
            btn.pack(side="right", padx=1)

        box = ttk.Frame(self)
        box.pack(fill="both", expand=True)
        cols = (
            ("mark", "선택", 56, False),
            ("name", "문서 이름" if self.opened else "파일 경로 · 하위 폴더 포함", 310, True),
            ("size", "프로그램 · 열기 상태", 174, False) if self.opened else ("size", "용량", 82, False),
            ("stage", "상태", 114, False),
            ("detail", "저장 파일 열기 / 안내", 270, True),
        )
        self.tree = GridTree(
            box, columns=[c[0] for c in cols], show="headings", selectmode="none", height=7,
        )
        for key, title, width, stretch in cols:
            anchor = "w" if stretch else "center"
            self.tree.heading(key, text=title, anchor=anchor)
            self.tree.column(key, width=width, anchor=anchor, minwidth=110 if stretch else width, stretch=stretch)
        self.tree.tag_configure("checked", background=SELECTION)
        self.tree.tag_configure("ok", foreground=BLUE)
        self.tree.tag_configure("error", foreground=ERROR)
        self.tree.tag_configure("active", background=TAB)
        self.path_font = font.Font(root=self, font=ttk.Style(self).lookup("Treeview", "font"))
        self.tree.pack_table()
        self.tree.bind("<Button-1>", self._click)
        self.tree.bind("<space>", self._space)
        self.tree.bind("<Return>", self._details)
        self.tree.bind("<Control-a>", lambda _: self.select(self.docs))
        self.tree.bind("<Motion>", self._show_path)
        self.tree.bind("<Leave>", lambda _: self.note.configure(text=self.hint))
        self.empty = ttk.Label(self.tree, text=self.status.get(), style="Empty.TLabel")
        self.empty.place(relx=0.5, rely=0.58, anchor="center")

    def _actions(self, models: list[str]):
        status_bar(self, self.status, "DOC · DOCX · PPT · PPTX", "UTF-8")
        panel = ttk.Frame(self, style="Tools.TFrame")
        panel.pack(fill="x")
        self.ocr_check = ttk.Checkbutton(
            panel, text="PPT 배치 OCR 보조 (임시 PNG 허용)", variable=self.use_ocr, command=self._reset_approval,
        )
        self.ocr_check.pack(side="left")
        ttk.Separator(panel, orient="vertical").pack(side="left", fill="y", padx=5)
        self.note = ttk.Label(panel, style="Note.TLabel", width=20)
        self.note.pack(side="left", fill="x", expand=True)
        llm = ttk.Frame(self, style="Tools.TFrame")
        llm.pack(fill="x")
        self.llm_check = ttk.Checkbutton(
            llm, text="로컬 LLM 정리", variable=self.use_llm, command=self._toggle_llm,
        )
        self.llm_check.pack(side="left")
        self.models = ttk.Combobox(llm, textvariable=self.model, values=models, width=35, state="readonly")
        self.models.pack(side="left", padx=5)
        self.models.bind("<<ComboboxSelected>>", lambda _: self._reset_approval())
        self.pick_btn = ttk.Button(llm, text="모델 선택…", command=self.choose_model)
        self.pick_btn.pack(side="left", padx=(0, 4))
        self.check_btn = ttk.Button(llm, text="모델 확인", command=self.check_models)
        self.check_btn.pack(side="left")
        self.llm_note = ttk.Label(llm, style="Note.TLabel", width=18)
        self.llm_note.pack(side="left", fill="x", expand=True, padx=7)
        row = ttk.Frame(self, padding=(5, 3))
        row.pack(fill="x")
        self.confirm = ttk.Checkbutton(
            row, text="선택한 문서의 추출 및 저장이 허용됩니다.", variable=self.approved, command=self.refresh,
        )
        self.confirm.pack(side="left")
        self.convert_btn = ttk.Button(row, text="선택 문서 변환", style="Main.TButton", command=self.start)
        self.convert_btn.pack(side="right")
        if self.opened:
            self.probe_btn = ttk.Button(row, text="조회 점검", command=self.probe)
            self.probe_btn.pack(side="right", padx=(0, 4))
        self.stop_btn = ttk.Button(row, text="중지", command=self.request_stop)
        self.stop_btn.pack(side="right", padx=4)
        self.bar = ttk.Progressbar(row, mode="determinate")
        self.bar.pack(fill="x", expand=True, padx=6, pady=8)

    def _toggle_llm(self):
        if self.use_llm.get() and not self.model.get() and not self.choose_model():
            self.use_llm.set(False)
        self._reset_approval()

    def choose_model(self) -> bool:
        if self.busy:
            return False
        filename = filedialog.askopenfilename(
            parent=self.winfo_toplevel(), title="이 PC에 보관한 Qwen3 모델 선택",
            filetypes=[("Qwen3 GGUF", "*.gguf")],
        )
        if not filename:
            return False
        path = Path(filename)
        try:
            select_model(path)
        except Stop as exc:
            messagebox.showerror("모델 선택", str(exc), parent=self.winfo_toplevel())
            return False
        self.models.configure(values=[path.name])
        self.model.set(path.name)
        self.use_llm.set(True)
        self._reset_approval()
        self.status.set("모델 위치를 기억했습니다. ‘모델 확인’으로 시험 문장을 처리해 보세요.")
        return True

    def check_models(self):
        if self.busy:
            return
        self._reset_approval()
        self.stop.clear()
        selected = self.model.get()
        self.status.set("선택한 Qwen3로 시험 문장을 정리합니다.")

        def check():
            names = []
            try:
                names = installed_models()
                probe_model(selected if selected in names else names[0], self.stop)
                self.events.put(("models", names, ""))
            except Stop as exc:
                self.events.put(("models", names, f"{exc.code}  ·  {exc}"))
            except OSError:
                self.events.put(("models", names, "모델 파일과 Python 실행 권한을 확인하세요."))

        self._launch(check)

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
        text = str(self.docs[int(iid)].relative_to(self.folder)) if iid else self.hint
        view = iid and self.tree.identify_column(event.x) == "#5" and self._target(self.docs[int(iid)])
        self.tree.configure(cursor="hand2" if view and not self.busy else "")
        self.note.configure(text=text)

    def _target(self, doc):
        if result := self.outcomes.get(doc):
            return result.target if result.report.ok else result.raw
        if (previous := self.history.records.get(doc)) and previous.state != "missing":
            return previous.target
        return None

    def _click(self, event):
        if self.busy or self.tree.identify_region(event.x, event.y) != "cell":
            return None
        iid = self.tree.identify_row(event.y)
        if not iid:
            return None
        self.tree.focus_set()
        self.tree.focus(iid)
        doc = self.docs[int(iid)]
        column = self.tree.identify_column(event.x)
        if column == "#5" and self.on_view and (target := self._target(doc)):
            self.on_view(target)
        elif column in ("#4", "#5") and (doc in self.outcomes or doc in self.history.records):
            self._details()
        else:
            self._space()
        return "break"

    def _details(self, _event=None):
        iid = self.tree.focus()
        if not iid or self.busy:
            return "break"
        doc = self.docs[int(iid)]
        if item := self.outcomes.get(doc):
            body = summary(item.report)
            if item.raw:
                body += f"\n\n변환 원문    {item.raw.relative_to(self.folder)}"
            if item.target and item.target != item.raw:
                body += f"\n\n저장 파일    {item.target.relative_to(self.folder)}"
        elif prior := self.history.records.get(doc):
            body = f"{HISTORY_LABELS[prior.state]}\n\n현재 원본    {_file_version(doc.size, doc.modified)}"
            if prior.modified is not None:
                body += f"\n변환 당시    {_file_version(prior.size, prior.modified)}"
            else:
                body += "\n이전 버전의 결과로 추정합니다. 파일명과 수정 시각을 비교했습니다."
            body += f"\n\n결과 경로    {prior.target.relative_to(self.folder)}"
            if prior.raw and prior.raw != prior.target:
                body += f"\n변환 원문    {prior.raw.relative_to(self.folder)}"
        else:
            return "break"
        messagebox.showinfo(str(doc.relative_to(self.folder)), body, parent=self)
        return "break"

    def _space(self, _event=None):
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

    def select_new(self):
        self.select(d for d in self.docs if not self._unchanged(d))

    def _unchanged(self, doc):
        previous = self.history.records.get(doc)
        return bool(previous and previous.complete(self.use_llm.get()))

    def update_history(self, history, processed):
        """Drop stale viewer links when an overwrite reassigned an older result."""
        old, self.history = self.history, history
        if history.warning:
            return
        for doc, prior in old.records.items():
            current = history.records.get(doc)
            if doc in processed or current == prior:
                continue
            if (item := self.outcomes.get(doc)) and item.skipped:
                item.target = current.target if current and current.unchanged else None
            else:
                self.outcomes.pop(doc, None)
            self._paint(doc)

    def discard_replaced(self, paths, keep=()):
        """An overwrite from a different selection may have taken a displayed result."""
        affected = {
            doc for records in (self.history.records, self.outcomes)
            for doc, item in records.items()
            if doc not in keep and (item.raw in paths or item.target in paths)
        }
        if not affected:
            return
        for doc in affected:
            self.outcomes.pop(doc, None)
            if self.history.records.pop(doc, None):
                self.history.total -= 1
            self._paint(doc)
        self._reset_approval()
        self.status.set("저장 결과가 다른 문서로 교체되었습니다. 필요한 경우 목록을 새로고침하세요.")

    def forget_selected(self):
        self._forget([doc for doc in self.selected if doc in self.history.records])

    def forget_folder(self):
        self._forget(None)

    def _forget(self, docs):
        count = self.history.total if docs is None else len(docs)
        if self.busy or not self.folder or not count:
            return
        scope = "현재 입력 폴더와 모든 하위 폴더" if docs is None else "선택한 문서"
        if not messagebox.askyesno(
            "변환 이력 지우기",
            f"{scope}의 이력 {count}건을 지울까요?\n\n원본과 저장된 Markdown 파일은 그대로 유지됩니다.",
            parent=self, default=messagebox.NO,
        ):
            return
        self.approved.set(False)
        self.total = self.done = 0
        self.bar.configure(value=0)
        self.stop.clear()
        self.clearing = True
        self.status.set("변환 이력을 지우고 있습니다.")

        def clear():
            removed = clear_history(self.folder, docs)
            updated = load_history(self.folder, self.docs, discover=False)
            self.events.put(("cleared", docs, removed, updated))

        self._launch(clear)

    def _paint(self, doc, progress=None):
        tag, stage, detail = "", "대기", ""
        selected = doc in self.selected
        if progress:
            stage, tag = progress, "active" if progress not in ("순서 대기", "정리 대기", "미처리") else ""
        elif doc in self.outcomes:
            item = self.outcomes[doc]
            if item.skipped:
                stage, detail = "건너뜀", item.target.name if item.target else ""
            elif item.report.ok and item.report.mode == "probe":
                tag, stage = "ok", "조회 성공"
                detail = f"{item.report.counts.get('characters', 0):,}자 · 저장하지 않음"
            elif item.report.ok:
                tag, stage, detail = "ok", "정리 완료" if item.raw != item.target else "원문 저장", item.target.name
                if item.report.counts.get("layout_fallback"):
                    stage = "완료 · 좌표"
                if HISTORY_WARNING in item.report.warnings:
                    stage = "이력 미저장"
                if item.report.counts.get("split_slides"):
                    detail += f" · 좌우 {item.report.counts['split_slides']}장"
                if item.report.counts.get("nested_tables"):
                    detail += f" · 중첩 표 {item.report.counts['nested_tables']}개"
            elif item.raw:
                tag, stage = "error", "정리 중지" if item.report.code == "CANCELLED" else "정리 실패"
                detail = f"원문 열기 · {item.raw.name} · {item.report.code}"
            else:
                tag, stage = "error", "실패"
                detail = f"{item.report.code} · {item.report.message}"
        elif previous := self.history.records.get(doc):
            stage = HISTORY_LABELS[previous.state]
            if previous.state == "current" and previous.raw:
                stage = "정리됨"
            detail = previous.target.name
            if previous.state == "existing":
                detail += " · 파일명과 수정 시각으로 추정"
        tags = tuple(t for t in (tag, "checked" if selected and tag != "active" else "") if t)
        relative = str(doc.relative_to(self.folder))
        if isinstance(doc, OpenDocument):
            mode = "읽기 전용" if doc.read_only else "편집 가능"
            unit = f"{FOLDER_FORMATS[doc.path.suffix.lower()]} · {mode}"
            if not doc.saved:
                relative += "  (미저장 변경)"
        else:
            unit = f"{doc.size / 1048576:.1f} MB" if doc.size >= 1048576 else f"{doc.size / 1024:.0f} KB"
        self.tree.item(self.rows[doc], values=("☑" if selected else "☐", relative, unit, stage, detail), tags=tags)

    def refresh(self):
        idle = not self.busy
        checked = len(self.selected)
        organize = self.use_llm.get()
        self.models.configure(state="readonly" if idle and organize else "disabled")
        if not self.model.get():
            hint = "원문만 저장합니다. 정리하려면 GGUF 파일을 한 번 선택하세요."
        elif organize:
            hint = "원문을 output\\raw에 모두 저장한 뒤 Qwen이 정리합니다."
        else:
            hint = "변환 원문만 output\\raw에 저장합니다. 나중에 정리할 수 있습니다."
        self.llm_note.configure(text=hint)
        self.confirm.configure(text=(
            "선택 문서의 추출·로컬 정리·저장이 허용됩니다." if organize else "선택한 문서의 추출 및 저장이 허용됩니다."
        ))
        self.count.set(f"문서 {len(self.docs)}개    ·    선택 {checked}개")
        self.convert_btn.configure(text=f"선택 {checked}개 변환" if checked else "선택 문서 변환")
        ppt = any(d.path.suffix.lower() in {".ppt", ".pptx"} for d in self.selected)
        if not ppt:
            self.use_ocr.set(False)
        can_clear = idle and bool(self.history.total)
        self.history_menu.entryconfigure(
            0, state="normal" if can_clear and any(d in self.history.records for d in self.selected) else "disabled",
        )
        for btn, enabled in (
            (self.browse_btn, idle), (self.reload_btn, idle and self.folder),
            (self.open_btn, idle and self.folder and (self.folder / "output").is_dir()),
            (self.all_btn, idle and checked < len(self.docs)), (self.none_btn, idle and checked),
            (self.new_btn, idle and any(not self._unchanged(d) for d in self.docs)),
            (self.history_btn, can_clear),
            (self.failed_btn, idle and any(not o.report.ok for o in self.outcomes.values())),
            (self.confirm, idle and checked),
            (self.ocr_check, idle and ppt and self.languages),
            (self.llm_check, idle), (self.pick_btn, idle), (self.check_btn, idle),
            (self.convert_btn, idle and self.approved.get() and checked),
            (self.stop_btn, self.busy and not self.clearing and not self.stop.is_set()),
        ):
            btn.state(["!disabled"] if enabled else ["disabled"])
        if self.opened:
            self.probe_btn.state(["!disabled"] if idle and checked else ["disabled"])
        if not self.has_office:
            note = "Office 변환에는 현재 Python에 requirements.txt의 pywin32가 필요합니다. 환경 정보를 확인하세요."
        elif ppt and not self.languages:
            note = "PPT는 도형 좌표로 좌우 배치를 읽습니다. OCR 보조는 Windows OCR과 winrt가 필요합니다."
        elif self.opened:
            note = "미저장 변경도 포함됩니다. 조회·변환 중에는 문서를 편집하거나 닫지 마세요."
        else:
            note = "PPT는 좌우 배치를 자동 판별합니다. 같은 이름의 MD가 있으면 저장 방법을 선택합니다."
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
        self._begin_scan("하위 폴더에서 파일 이름과 크기를 확인하고 있습니다.")

        def scan():
            skipped = 0

            def skip():
                nonlocal skipped
                skipped += 1

            docs = scan_folder(self.folder, stop=self.stop, on_skip=skip)
            history = load_history(self.folder, docs)
            self.events.put(("scan", docs, skipped, history))

        self._launch(scan)

    def _begin_scan(self, message):
        self.docs, self.rows, self.selected, self.outcomes = [], {}, set(), {}
        self.history = History()
        self.tree.delete(*self.tree.get_children())
        self.tree.column("name", minwidth=310, width=310)
        self.tree.xview_moveto(0)
        self.approved.set(False)
        self.total = self.done = 0
        self.stop.clear()
        self.bar.configure(value=0)
        self.status.set(message)
        self.empty.configure(text="문서 목록을 불러오는 중입니다.")
        self.empty.place(relx=0.5, rely=0.58, anchor="center")

    def _show_rows(self, docs):
        self.docs = docs
        if docs:
            self.empty.place_forget()
            longest = 310
            for i, doc in enumerate(docs):
                self.rows[doc] = self.tree.insert("", "end", iid=str(i))
                self._paint(doc)
                longest = max(longest, self.path_font.measure(self.tree.set(str(i), "name")) + 22)
            self.tree.column("name", minwidth=longest, width=longest)
            self.tree.focus("0")

    def _show_files(self, docs, skipped, history):
        self.history = history
        self._show_rows(docs)
        if docs:
            self.status.set("파일 경로를 클릭하거나 스페이스 키로 선택하세요. 저장할 때 하위 폴더 구조를 유지합니다.")
            count = sum(p.complete(self.use_llm.get()) for p in history.records.values())
            if count:
                self.status.set(f"기존 결과 {count}개를 찾았습니다. 신규·변경만 선택하면 중복 변환을 피할 수 있습니다.")
            if self.use_llm.get() and (pending := sum(p.state == "raw" for p in history.records.values())):
                self.status.set(f"원문 {pending}개는 Office를 다시 열지 않고 정리할 수 있습니다.")
        else:
            self.empty.configure(text="선택한 폴더에 DOC, DOCX, PPT, PPTX 파일이 없습니다.")
            self.status.set("다른 입력 폴더를 선택하거나 새로고침하세요.")
        if skipped:
            self.status.set(f"검색 중 {skipped}개 항목을 읽지 못했습니다. 접근 권한과 폴더 상태를 확인하세요.")
        if history.warning:
            self.status.set(history.warning)

    def _plan_outputs(self, chosen):
        """Collect all decisions before starting Office, including collisions within this selection."""
        output = self.folder / "output"
        organize = self.use_llm.get()
        reuse = {
            doc: prior.raw for doc in chosen
            if organize and (prior := self.history.records.get(doc)) and prior.state == "raw"
        }
        batch = BatchChoices(set(reuse.values()), len(chosen))
        plans, declined = {}, []
        for doc in chosen:
            batch.remaining -= 1
            relative = doc.relative_to(self.folder)
            prior = self.history.records.get(doc)
            raw = files.output_path(output, relative, raw=True)
            final = files.output_path(output, relative)
            note = ""
            if prior and prior.state != "missing":
                raw = prior.raw or raw.with_name(prior.target.name)
                final = final.with_name(prior.target.name)
                if prior.complete(organize):
                    note = (
                        "파일명과 수정 시각으로 기존 결과를 추정했습니다." if prior.state == "existing"
                        else "변환 이력이 있고 원본의 크기와 수정 시각이 같습니다."
                    )
            plan = choose_outputs(
                self, doc.path, raw=None if doc in reuse else raw, final=final if organize else None,
                batch=batch, history=note,
            )
            if plan is None:
                return None
            if not plan.paths:
                declined.append(Outcome.skip(doc, prior.target if prior and prior.unchanged else None))
                continue
            plans[doc] = plan
            batch.reserved.update(plan.paths)
        return plans, declined

    def _begin_job(self, chosen):
        self.done, self.total = 0, len(chosen)
        self.bar.configure(maximum=self.total, value=0)
        self.stop.clear()
        self.approved.set(False)
        for doc in chosen:
            self.outcomes.pop(doc, None)
            self._paint(doc, "순서 대기")
        self.step = ""

    def start(self):
        if self.busy or not self.approved.get() or not self.selected or not self.folder:
            return
        chosen = [doc for doc in self.docs if doc in self.selected]
        decisions = self._plan_outputs(chosen)
        if decisions is None:
            return
        plans, declined = decisions
        self._begin_job(chosen)
        options = Options(
            approved=True, layout_ocr=self.use_ocr.get(), language=self.language,
            timeout=600 if self.use_ocr.get() else 300, reconvert=frozenset(d for d in plans if plans[d].raw),
            model=self.model.get() if self.use_llm.get() else None,
        )
        self.status.set(f"선택한 문서 {self.total}개의 원문을 먼저 확인합니다.")

        def run():
            results = list(declined)
            for item in declined:
                self.events.put(("result", item))
            for item in convert_selected(
                self.folder, list(plans), options, stop=self.stop, plans=plans,
                on_progress=lambda doc, status: self.events.put(("progress", doc, status)),
                on_step=lambda phase, n, total: self.events.put(("step", phase, n, total)),
            ):
                results.append(item)
                self.events.put(("result", item))
            history = History() if self.opened else load_history(self.folder, self.docs, discover=False)
            self.events.put(("summary", results, history))

        self._launch(run)

    def request_stop(self):
        if self.busy and not self.clearing:
            self.stop.set()
            self.status.set("중지 요청을 받았습니다. 이미 저장된 파일은 유지합니다.")
            self.refresh()

    def _launch(self, action):
        self.busy = True
        self.written.clear()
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
            elif kind == "models":
                names, error = data
                if names:
                    self.models.configure(values=names)
                    if self.model.get() not in names:
                        self.model.set(names[0])
                self.status.set(error or f"시험 문장 정리 성공    ·    {self.model.get()}    ·    모델 {len(names)}개")
            elif kind == "cleared":
                docs, removed, self.history = data
                for doc in self.docs if docs is None else docs:
                    self.outcomes.pop(doc, None)
                    self._paint(doc)
                self.status.set(f"이력 {removed}건을 지웠습니다. 원본과 저장된 Markdown은 유지했습니다.")
            elif kind == "step":
                phase, index, count = data
                self.step = f"{phase}    {index} / {count}"
                self.bar.configure(maximum=count, value=index - 1)
            elif kind == "progress":
                doc, status = data
                self._paint(doc, status)
                self.tree.see(self.rows[doc])
                if not self.stop.is_set():
                    self.status.set(f"{self.step}    {status}    ·    {doc.relative_to(self.folder)}")
            elif kind == "result":
                item = data[0]
                self.outcomes[item.document] = item
                self.done += 1
                self._paint(item.document)
            elif kind == "probed":
                self.bar.configure(value=self.done)
                passed = data[0]
                self.status.set(
                    f"조회 성공 {passed}개   ·   실패 {self.done - passed}개   ·   미처리 {self.total - self.done}개"
                    "      파일을 저장하지 않았습니다. 상태를 클릭하면 상세 결과가 열립니다."
                )
            elif kind == "summary":
                results, history = data
                processed = {r.document for r in results if not r.skipped}
                for result in results:
                    if result.raw and not result.skipped:
                        self.written.add(result.raw)
                    if result.target and result.report.ok and not result.skipped:
                        self.written.add(result.target)
                self.update_history(history, processed)
                if self.opened:
                    self.discard_replaced(self.written, processed)
                self.bar.configure(maximum=self.total, value=self.done)
                skipped = sum(r.skipped for r in results)
                failed = sum(not r.report.ok for r in results)
                fallback = sum(r.report.ok and "layout_fallback" in r.report.counts for r in results)
                cleaned = sum(r.report.ok and not r.skipped and r.raw != r.target for r in results)
                raw_only = sum(bool(r.raw and (not r.report.ok or r.target == r.raw)) for r in results)
                text = f"정리 완료 {cleaned}개   ·   원문만 {raw_only}개   ·   실패·중지 {failed}개"
                if self.stop.is_set():
                    text = "작업 중지   ·   " + text
                if skipped:
                    text += f"   ·   건너뜀 {skipped}개"
                if fallback:
                    text += f"   ·   OCR 중단 후 좌표 판별 {fallback}개"
                if self.done < self.total:
                    text += f"   ·   미처리 {self.total - self.done}개"
                if self.history.warning or any(HISTORY_WARNING in r.report.warnings for r in results):
                    text += "   ·   이력 저장 상태를 확인하세요."
                self.status.set(text + "      상태는 상세 결과, 저장 파일은 MD 뷰어로 열립니다.")
            elif kind == "error":
                self.status.set(data[0])
                self.empty.configure(text=data[0])
            elif kind == "end":
                self.busy = False
                self.clearing = False
                if self.total and self.done < self.total:
                    for doc in self.selected - self.outcomes.keys():
                        self._paint(doc, "미처리")
                self.on_busy(False)
                self.refresh()
                return
