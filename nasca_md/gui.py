"""Korean Tk desktop UI. Document handling stays in a separate bounded worker."""

from __future__ import annotations

import queue
import threading
import tkinter as tk
from pathlib import Path
from tkinter import filedialog, messagebox, ttk

from . import files
from .batch import Outcome
from .diagnostics import doctor, environment_text, summary
from .folder_gui import FolderPanel
from .history import HISTORY_WARNING, load_history, remember
from .local_llm import LocalModel
from .md_jobs import destination, markdown_digest, organize_saved, save_single
from .model import IMAGES, OFFICE, Report, Result, Stop
from .open_gui import OpenPanel
from .save_dialog import choose_outputs
from .service import ROOT, analyze, save_markdown, save_report
from .theme import (
    BG,
    DOCUMENT_FONT_SIZE,
    FONT,
    PANEL,
    SELECTION,
    TEXT,
    icon,
    pack_scrolled,
    status_bar,
    styles,
)
from .viewer import MarkdownViewer


class App:
    def __init__(self, root: tk.Tk):
        self.root = root
        self.busy = False
        self.organizing = None
        self.saving = None
        self.path: Path | None = None
        self.saved_path: Path | None = None
        self.result: Result | None = None
        self.report: Report | None = None
        self.messages: queue.SimpleQueue[Result | tuple[Report, Path | None]] = queue.SimpleQueue()
        self.approved = tk.BooleanVar(value=False)
        self.formulas = tk.BooleanVar(value=False)
        self.language = tk.StringVar(value="ko")
        self.filename = tk.StringVar()
        self.status = tk.StringVar()
        self.info = doctor()
        langs = self.info["ocr_languages"]
        if langs and "ko" not in langs:
            self.language.set(langs[0])

        root.title("Office → Markdown")
        root.configure(bg=BG)
        styles(root)
        root.protocol("WM_DELETE_WINDOW", self.close)
        self.icons = {kind: icon(root, kind) for kind in ("folder", "inspect", "windows", "md")}
        self.modes = ttk.Notebook(root)
        self.modes.pack(fill="both", expand=True)
        self.folder_panel = FolderPanel(
            self.modes, self.info, lambda busy: self._batch_busy(self.folder_panel, busy), self.open_result,
        )
        self.open_panel = OpenPanel(
            self.modes, self.info, lambda busy: self._batch_busy(self.open_panel, busy), self.open_result,
            model=self.folder_panel.model,
        )
        self.folder_panel.model.trace_add("write", self._model_changed)
        self.single = frame = ttk.Frame(self.modes)
        self.viewer = MarkdownViewer(self.modes, ROOT / "output", FONT, self.organize_document)
        self.open_panel.bind("<<OutputChanged>>", lambda _: self.viewer.attach(self.open_panel.folder / "output"))
        for page, title, glyph in (
            (self.folder_panel, "폴더 변환", "folder"),
            (frame, "개별 파일 점검", "inspect"),
            (self.open_panel, "열린 문서", "windows"),
            (self.viewer, "MD 뷰어", "md"),
        ):
            self.modes.add(page, text=title, image=self.icons[glyph], compound="left")
        self.modes.bind("<<NotebookTabChanged>>", self._change_mode)
        self._menus()

        panel = ttk.Frame(frame, style="Tools.TFrame")
        panel.pack(fill="x")
        selection = ttk.Frame(panel)
        selection.pack(fill="x")
        self.choose_btn = ttk.Button(selection, text="파일 선택", image=self.icons["folder"],
                                     compound="left", command=self.choose)
        self.choose_btn.pack(side="left", padx=(0, 12))
        self.clear_btn = ttk.Button(selection, text="지우기", command=lambda: self.select(None))
        self.clear_btn.pack(side="right", padx=(12, 0))
        self.file_entry = ttk.Entry(selection, textvariable=self.filename, state="readonly", width=36)
        self.file_entry.pack(fill="x", expand=True)

        options = ttk.Frame(panel)
        options.pack(fill="x", pady=4)
        self.confirm = ttk.Checkbutton(
            options,
            text="이 파일의 본문 추출과 Markdown 저장이 허용됩니다.",
            variable=self.approved,
            command=self.reset_result,
        )
        self.confirm.pack(side="left")
        self.formula_check = ttk.Checkbutton(
            options, text="수식 포함", variable=self.formulas, command=self.reset_result
        )
        self.lang_box = ttk.Combobox(
            options, textvariable=self.language, values=langs, width=10, state="readonly"
        )
        self.lang_box.bind("<<ComboboxSelected>>", lambda _: self.reset_result())
        self.lang_label = ttk.Label(options, text="OCR 언어")

        actions = ttk.Frame(panel)
        actions.pack(fill="x")
        self.probe_btn = ttk.Button(
            actions, text="조회 점검", style="Main.TButton", command=lambda: self.start("probe")
        )
        self.preview_btn = ttk.Button(actions, text="미리보기", command=lambda: self.start("preview"))
        self.pair_btn = ttk.Button(actions, text="원문·정리본 저장", command=self.save_pair)
        self.save_btn = ttk.Button(actions, text="직접 저장…", command=self.save)
        self.view_btn = ttk.Button(actions, text="저장본 보기", command=lambda: self.open_result(self.saved_path, False))
        self.report_btn = ttk.Button(actions, text="진단 JSON 저장", command=self.export_report)
        for button in (self.probe_btn, self.preview_btn, self.pair_btn, self.save_btn, self.view_btn):
            button.pack(side="left", padx=(0, 8))
        self.report_btn.pack(side="right")
        self.progress = ttk.Progressbar(frame, mode="indeterminate")
        self.progress.pack(fill="x")
        status_bar(frame, self.status, "개별 파일 점검", "UTF-8")
        self.tabs = ttk.Notebook(frame)
        self.tabs.pack(expand=True, fill="both")
        self.diag = self._tab("점검 결과", size=10)
        self.raw = self._tab("추출 원문")
        self.md = self._tab("Markdown", code=True)
        self.select(None)
        root.update_idletasks()
        sw, sh = root.winfo_screenwidth(), root.winfo_screenheight()
        width, height = min(1440, sw - 60), min(900, sh - 105)
        root.minsize(min(920, width), min(550, height))
        root.geometry(f"{width}x{height}+{max(0, (sw-width-16)//2)}+{max(0, (sh-height-90)//2)}")

    def _menus(self):
        menu = tk.Menu(self.root, tearoff=False)
        self.root.configure(menu=menu)

        def submenu(label):
            sub = tk.Menu(menu, tearoff=False)
            menu.add_cascade(label=label, menu=sub)
            return sub

        files = submenu("파일(F)")
        files.add_command(label="입력 폴더 선택…", command=lambda: self._open(self.folder_panel))
        files.add_command(label="개별 파일 선택…", command=lambda: self._open(self.single))
        files.add_command(label="열린 문서 조회", command=lambda: self._open(self.open_panel))
        files.add_command(label="MD 파일 열기…", accelerator="Ctrl+O", command=lambda: self._open(self.viewer))
        files.add_separator()
        files.add_command(label="HTML 저장…", accelerator="Ctrl+Shift+S", command=self._save_html)
        files.add_command(label="문서 닫기", accelerator="Ctrl+W", command=lambda: self.viewer.close_btn.invoke())
        files.add_separator()
        files.add_command(label="종료", command=self.close)

        def file_actions():
            for name, button in (("HTML 저장…", self.viewer.save_btn), ("문서 닫기", self.viewer.close_btn)):
                enabled = self._viewing() and not button.instate(["disabled"])
                files.entryconfigure(name, state="normal" if enabled else "disabled")

        files.configure(postcommand=file_actions)
        view = submenu("보기(V)")
        for tab in self.modes.tabs():
            view.add_command(label=self.modes.tab(tab, "text"), command=lambda page=tab: self._switch(page))
        view.add_separator()
        view.add_command(label="내비게이션", command=lambda: self._in_viewer(self.viewer.toggle_navigation))
        view.add_command(label="새로고침", accelerator="F5", command=self._refresh_list)
        find = submenu("검색(S)")
        find.add_command(label="본문 찾기", accelerator="Ctrl+F", command=lambda: self._in_viewer(self.viewer.focus_search))
        find.add_command(label="다음 찾기", accelerator="F3", command=lambda: self._in_viewer(self.viewer.find))
        find.add_command(label="이전 찾기", accelerator="Shift+F3", command=lambda: self._in_viewer(self.viewer.find, True))
        menu.add_command(label="환경 정보", command=self.environment)
        self.root.bind("<Control-o>", lambda _: self._open(self.viewer))
        self.root.bind("<Control-Shift-S>", lambda _: self._save_html())
        self.root.bind("<Control-w>", lambda _: self.viewer.close_btn.invoke() if self._viewing() else None)
        self.root.bind("<Control-f>", lambda _: self.viewer.focus_search() if self._viewing() else None)
        self.root.bind("<F3>", lambda _: self.viewer.find() if self._viewing() else None)
        self.root.bind("<Shift-F3>", lambda _: self.viewer.find(True) if self._viewing() else None)
        self.root.bind("<F5>", lambda _: self._refresh_list())

    def _switch(self, page) -> bool:
        if self.modes.tab(page, "state") == "disabled":
            return False
        self.modes.select(page)
        return True

    def _in_viewer(self, action, *args):
        if self._switch(self.viewer):
            action(*args)

    def _open(self, page):
        if self._switch(page):
            buttons = {
                self.folder_panel: self.folder_panel.browse_btn, self.single: self.choose_btn,
                self.open_panel: self.open_panel.reload_btn, self.viewer: self.viewer.open_btn,
            }
            buttons[page].invoke()

    def _save_html(self):
        if self._viewing():
            self.viewer.save_btn.invoke()

    def _refresh_list(self):
        if self._viewing():
            self.viewer.refresh_btn.invoke()
        elif self.modes.select() == str(self.open_panel):
            self.open_panel.reload_btn.invoke()
        elif self.modes.select() == str(self.folder_panel):
            self.folder_panel.reload_btn.invoke()

    def _model_changed(self, *_):
        name = self.folder_panel.model.get()
        for panel in (self.folder_panel, self.open_panel):
            if name and name not in panel.models.cget("values"):
                panel.models.configure(values=[name])
            panel._reset_approval()

    def _lock_tabs(self, active, busy):
        for page in self.modes.tabs():
            if page != str(active):
                self.modes.tab(page, state="disabled" if busy else "normal")

    def _batch_busy(self, panel, busy: bool) -> None:
        self._lock_tabs(panel, busy)
        if busy:
            return
        other = self.open_panel if panel is self.folder_panel else self.folder_panel
        if panel.written and panel.folder == other.folder:
            other.discard_replaced(panel.written)
        if panel.folder and (panel is self.folder_panel or panel.written):
            self.viewer.attach(panel.folder / "output")
        if self.viewer.path in panel.written:
            self.viewer.close_document()

    def _viewing(self):
        return self.modes.select() == str(self.viewer)

    def _change_mode(self, _event):
        if self._viewing():
            self.viewer.refresh()
        elif self.modes.select() == str(self.open_panel) and not self.open_panel.loaded:
            self.open_panel.reload()

    def open_result(self, path: Path | None, linked: bool = True):
        if path and not self.busy and not self.folder_panel.busy and not self.open_panel.busy:
            if linked:
                for panel in (self.open_panel, self.folder_panel):
                    if panel.folder and path.is_relative_to(panel.folder / "output"):
                        self.viewer.attach(panel.folder / "output")
                        break
            self.modes.select(self.viewer)
            self.viewer.open_file(path, linked=linked)

    def organize_document(self):
        viewer, panel = self.viewer, self.folder_panel
        if self.organizing is not None:
            self.organizing.set()
            viewer.status.set("정리를 중지하고 있습니다. 변환 원문은 유지됩니다.")
            return
        if not viewer.path or not viewer.source or self.busy or panel.busy or self.open_panel.busy:
            return
        if not panel.model.get() and not panel.choose_model():
            return
        source, expected = viewer.path, viewer.source
        name = panel.model.get()
        output, target = destination(source)
        selected = target
        folder = panel.folder
        match = next(((doc, p) for doc, p in panel.history.records.items() if p.raw == source and p.unchanged), None)
        number = 1
        if match:
            doc, previous = match
            output = folder / "output"
            target = files.output_path(output, doc.path.relative_to(folder))
            number = previous.number
            selected = target.with_name(previous.target.name)
        if not messagebox.askyesno(
            "로컬 LLM 정리",
            f"{source.name}\n\n이 PC의 {name} 모델로 제목, 목록, 문단을 정리할까요?\n"
            f"저장 폴더    {target.parent}\n\n정리할 원문은 유지합니다. 승인된 문서에만 사용하세요.",
            parent=self.root, default=messagebox.NO,
        ):
            return
        plan = choose_outputs(self.root, source, final=selected)
        if not plan:
            return
        stop = self.organizing = threading.Event()
        self._lock_tabs(viewer, True)
        controls = (viewer.tree, viewer.close_btn, viewer.open_btn, viewer.refresh_btn)
        for widget in controls:
            widget.state(["disabled"])
        viewer.organize_btn.configure(text="정리 중지")
        viewer.status.set(f"로컬 LLM으로 문서 구조를 정리합니다.    ·    {name}")

        def work(_cancel):
            with LocalModel(name, stop) as client:
                result, path, final_number = organize_saved(
                    source, client, output=output, target=target, number=number, expected_digest=markdown_digest(expected),
                    choice=plan.final,
                )
            history = None
            if result.ok and match:
                if not remember(folder, doc, number, final_number, raw=source, target=path):
                    result.warn(HISTORY_WARNING)
                history = load_history(folder, panel.docs, discover=False)
            return result, path, history

        def finish(data, error):
            self.organizing = None
            self._lock_tabs(viewer, False)
            for widget in controls:
                widget.state(["!disabled"])
            viewer.organize_btn.configure(text="로컬 LLM 정리")
            if error:
                viewer.status.set(error)
                return
            result, path, history = data
            if not result.ok:
                viewer.status.set(f"{result.code}  ·  {result.message}")
                return
            if history:
                panel.update_history(history, {doc})
                panel.outcomes[doc] = Outcome(doc, result, path, source)
                panel._paint(doc)
                panel.refresh()
            viewer.refresh()
            viewer.open_file(path, linked=path.is_relative_to(viewer.output))

        viewer._background("organize", work, finish)

    def _tab(self, name: str, *, code: bool = False, size: int = DOCUMENT_FONT_SIZE) -> tk.Text:
        container = ttk.Frame(self.tabs, style="Panel.TFrame")
        self.tabs.add(container, text=name)
        box = tk.Text(
            container,
            font=(FONT, size),
            wrap="none" if code else "word",
            height=10,
            width=60,
            padx=10,
            pady=8,
            relief="flat",
            bg=PANEL,
            fg=TEXT,
            selectbackground=SELECTION,
            selectforeground=TEXT,
            exportselection=False,
            spacing3=4,
            state="disabled",
        )
        pack_scrolled(box, horizontal=code)
        return box

    @staticmethod
    def _set(box: tk.Text, text: str) -> None:
        box.configure(state="normal")
        box.delete("1.0", "end")
        box.insert("1.0", text)
        box.configure(state="disabled")

    def environment(self) -> None:
        messagebox.showinfo("실행 환경", environment_text(self.info), parent=self.root)

    def choose(self) -> None:
        path = filedialog.askopenfilename(
            parent=self.root,
            title="접근이 허용된 문서 또는 이미지 선택",
            filetypes=[
                ("지원 문서와 이미지", "*.doc *.docx *.xlsx *.ppt *.pptx *.png *.jpg *.jpeg"),
                ("Office 문서", "*.doc *.docx *.xlsx *.ppt *.pptx"),
                ("이미지", "*.png *.jpg *.jpeg"),
            ],
        )
        if path:
            self.select(Path(path))

    def select(self, path: Path | None) -> None:
        self.path = path
        self.approved.set(False)
        self.formulas.set(False)
        self.filename.set(str(path) if path else "DOC, DOCX, PPT, PPTX, XLSX 또는 PNG, JPG를 선택하세요.")
        self.file_entry.xview_moveto(1 if path else 0)
        self.formula_check.pack_forget()
        self.lang_label.pack_forget()
        self.lang_box.pack_forget()
        if path and path.suffix.lower() == ".xlsx":
            self.formula_check.pack(side="right")
        if path and path.suffix.lower() in IMAGES:
            self.lang_box.pack(side="right")
            self.lang_label.pack(side="right", padx=8)
        self.reset_result()

    def reset_result(self) -> None:
        self.result = self.report = None
        self.saved_path = None
        self.tabs.select(0)
        self._set(self.raw, "")
        self._set(self.md, "")
        if self.path:
            app = OFFICE.get(self.path.suffix.lower(), "Windows OCR")
            title = f"{app}  ·  파일을 선택했습니다."
        else:
            title = "‘파일 선택’에서 조회가 허용된 문서나 이미지를 선택하세요."
        if not self.info["pywin32"] and (not self.path or self.path.suffix.lower() in OFFICE):
            title += "\n현재 Python에서 Office용 pywin32를 확인할 수 없습니다. ‘환경 정보’를 확인하세요."
        self._set(
            self.diag,
            title + "\n\n"
            "1. 조회 점검으로 본문을 읽을 수 있는지 확인합니다. 내용은 표시하거나 저장하지 않습니다.\n"
            "2. 추출과 저장이 승인된 경우에만 위 항목을 체크하고 미리보기를 실행합니다.\n"
            "3. 원문·정리본 저장은 원본 옆 output에 저장합니다. 직접 저장은 원문만 원하는 위치에 저장합니다.\n\n"
            "진단 JSON에는 문서명, 경로, 본문이 포함되지 않습니다.",
        )
        self.status.set("조회 성공만으로 사내 변환 권한을 판단할 수 없습니다.")
        self.refresh()

    def refresh(self) -> None:
        self._lock_tabs(self.single, self.busy)
        ready = self.path is not None and not self.busy
        allowed = ready and self.approved.get()
        for control, enabled in (
            (self.choose_btn, not self.busy),
            (self.clear_btn, ready),
            (self.confirm, ready),
            (self.formula_check, allowed),
            (self.probe_btn, ready),
            (self.preview_btn, allowed),
            (self.pair_btn, self.saving is not None or (allowed and self.result and self.result.markdown)),
            (self.save_btn, allowed and self.result and self.result.markdown),
            (self.view_btn, allowed and self.saved_path),
            (self.report_btn, self.report and not self.busy),
        ):
            control.state(["!disabled"] if enabled else ["disabled"])
        self.lang_box.configure(state="disabled" if self.busy else "readonly")
        for i in (1, 2):
            self.tabs.tab(i, state="normal" if self.result and self.result.markdown else "disabled")

    def start(self, mode: str) -> None:
        if self.busy or not self.path or (mode == "preview" and not self.approved.get()):
            return
        self.busy = True
        self.reset_result()
        self.progress.start(15)
        self.status.set("문서를 확인하고 있습니다. Office 권한 안내가 표시되면 내용을 확인하세요.")
        self._set(self.diag, "처리 중입니다. 완료될 때까지 기다려 주세요.")
        kwargs = {
            "path": self.path,
            "mode": mode,
            "approved": self.approved.get(),
            "language": self.language.get(),
            "formulas": self.formulas.get() and mode == "preview",
        }

        def work():
            try:
                self.messages.put(analyze(**kwargs))
            except Exception as exc:  # noqa: BLE001 - always notify Tk without exposing input
                report = Report(mode, stage="start")
                report.fail(exc)
                self.messages.put(Result(report))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(90, self.poll)

    def poll(self) -> None:
        try:
            response = self.messages.get_nowait()
        except queue.Empty:
            self.root.after(90, self.poll)
            return
        self.progress.stop()
        self.busy = False
        if isinstance(response, tuple):
            report, self.saved_path = response
            self.saving = None
            self.pair_btn.configure(text="원문·정리본 저장")
            self.show_report(report)
            if self.saved_path:
                self._set(self.diag, summary(report) + f"\n\n저장본    {self.saved_path}")
            return
        self.result = response
        self.show_report(self.result.report)
        if self.result.markdown:
            self._set(self.raw, self.result.plain)
            self._set(self.md, self.result.markdown)
            self.tabs.select(2)
            if self.report.warnings:
                self.status.set("아직 저장하지 않았습니다. 저장 전에 점검 결과 탭의 안내를 확인하세요.")

    def show_report(self, report: Report) -> None:
        self.report = report
        self.refresh()
        self._set(self.diag, summary(report))
        self.tabs.select(0)
        self.status.set(report.message)

    def save_pair(self) -> None:
        if self.saving is not None:
            self.saving.set()
            self.status.set("정리를 중지하고 있습니다. 저장된 변환 원문은 유지됩니다.")
            return
        if self.busy or not self.path or not self.result or not self.approved.get() or not self.result.markdown:
            return
        if not self.folder_panel.model.get() and not self.folder_panel.choose_model():
            return
        source, result = self.path, self.result
        name = self.folder_panel.model.get()
        if not messagebox.askyesno(
            "원문·정리본 저장",
            f"변환 원문을 저장하고 이 PC의 {name} 모델로 정리할까요?\n\n"
            f"변환 원문    {source.parent / 'output' / 'raw'}\n정리본    {source.parent / 'output'}",
            parent=self.root, default=messagebox.NO,
        ):
            return
        output = source.parent / "output"
        relative = Path(source.name)
        plan = choose_outputs(
            self.root, source, raw=files.output_path(output, relative, raw=True), final=files.output_path(output, relative),
        )
        if not plan:
            return
        stop = self.saving = threading.Event()
        self.busy = True
        self.refresh()
        self.pair_btn.configure(text="정리 중지")
        self.progress.start(15)
        self.status.set("변환 원문 저장 후 로컬 모델로 정리합니다.")

        def work():
            try:
                self.messages.put(save_single(result, source, name, stop, plan=plan))
            except Exception as exc:  # noqa: BLE001 - always restore the UI without exposing text
                report = Report("convert", stage="organize")
                report.fail(exc)
                self.messages.put((report, None))

        threading.Thread(target=work, daemon=True).start()
        self.root.after(90, self.poll)

    def save(self) -> None:
        if not self.path or not self.result or not self.approved.get() or not self.result.markdown:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="승인된 위치에 Markdown 파일 저장",
            initialfile=self.path.stem + ".md",
            defaultextension=".md",
            filetypes=[("Markdown", "*.md")],
            confirmoverwrite=False,
        )
        if path:
            plan = choose_outputs(self.root, self.path, raw=Path(path))
            if not plan:
                return
            report = save_markdown(self.result, plan.raw)
            self.saved_path = plan.raw.path if report.ok else None
            self.show_report(report)

    def export_report(self) -> None:
        if not self.report:
            return
        path = filedialog.asksaveasfilename(
            parent=self.root,
            title="진단 결과 저장",
            initialfile="diagnostics.json",
            defaultextension=".json",
            filetypes=[("JSON", "*.json")],
            confirmoverwrite=False,
        )
        if path:
            try:
                save_report(self.report, Path(path))
                self.status.set("본문을 제외한 진단 결과를 저장했습니다.")
            except (OSError, Stop, ValueError):
                messagebox.showerror(
                    "저장 중단", "다른 이름의 새 .json 파일과 저장 권한을 확인하세요.", parent=self.root
                )

    def close(self) -> None:
        if self.organizing is not None:
            self.organize_document()
        elif self.saving is not None:
            self.save_pair()
        elif self.folder_panel.busy or self.open_panel.busy:
            panel = self.open_panel if self.open_panel.busy else self.folder_panel
            panel.request_stop()
            panel.status.set("현재 작업이 끝난 후 창을 닫을 수 있습니다.")
        elif self.busy:
            self.status.set("Office를 정리한 뒤 종료할 수 있습니다. 최대 대기 시간은 120초입니다.")
        else:
            self.root.destroy()


def launch() -> None:
    App(tk.Tk()).root.mainloop()
