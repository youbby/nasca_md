"""Select documents from running Office windows, independently of local folder scans."""

from pathlib import Path
from tkinter import filedialog, ttk

from .batch import Outcome
from .folder_gui import FolderPanel
from .service import ROOT, analyze, list_open_documents

EMPTY = "Word 또는 PowerPoint에서 문서를 연 뒤 새로고침(F5)하세요."


class OpenPanel(FolderPanel):
    opened = True

    def _paths(self):
        self.loaded = False
        self.folder = ROOT
        self.output_name.set(str(self.folder / "output"))
        self.status.set(EMPTY)
        panel = ttk.Frame(self, style="Tools.TFrame")
        panel.pack(fill="x")
        panel.columnconfigure(1, weight=1)
        ttk.Label(panel, text="Office 연결", anchor="center").grid(row=0, column=0, sticky="ew")
        ttk.Label(
            panel, text="링크에서 직접 연 Word·PowerPoint 문서를 선택하세요. 원본을 저장하거나 닫지 않습니다.",
        ).grid(row=0, column=1, sticky="w", padx=5)
        self.reload_btn = ttk.Button(panel, text="새로고침 (F5)", command=self.reload)
        self.reload_btn.grid(row=0, column=2, sticky="ew")
        self.browse_btn = ttk.Button(
            panel, text="저장 폴더 선택", image=self.folder_icon, compound="left", command=self.choose,
        )
        self.browse_btn.grid(row=1, column=0, sticky="ew")
        self.destination = ttk.Entry(panel, textvariable=self.output_name, state="readonly", width=30)
        self.destination.grid(row=1, column=1, sticky="ew", padx=5, pady=1)
        self.open_btn = ttk.Button(panel, text="output 열기", command=self.open_output)
        self.open_btn.grid(row=1, column=2, sticky="ew", pady=(2, 0))

    def choose(self):
        if self.busy:
            return
        name = filedialog.askdirectory(
            parent=self, title="결과를 저장할 기준 폴더 선택 (아래에 output 생성)",
            mustexist=True, initialdir=str(self.folder),
        )
        if name and Path(name) != self.folder:
            self.folder = Path(name).absolute()
            self.output_name.set(str(self.folder / "output"))
            self.destination.xview_moveto(1)
            self.outcomes.clear()
            for doc in self.docs:
                self._paint(doc)
            self._reset_approval()
            self.event_generate("<<OutputChanged>>")
            self.status.set("선택한 폴더 아래 output에 저장합니다. 변환 원문은 output\\raw에 남습니다.")

    def reload(self):
        if self.busy:
            return
        self.loaded = True
        self._begin_scan("실행 중인 Word와 PowerPoint에서 문서 목록을 확인하고 있습니다.")

        def scan():
            docs, warnings = list_open_documents()
            if self.stop.is_set():
                docs, warnings = [], ["목록 조회를 중지했습니다."]
            self.events.put(("scan", docs, warnings))

        self._launch(scan)

    def _show_files(self, docs, warnings):
        self._show_rows(docs)
        if not docs:
            self.empty.configure(text=warnings[0] if warnings else EMPTY)
        self.status.set("  ".join(warnings) or (
            "문서를 선택하세요. 조회 점검은 파일을 저장하지 않습니다." if docs else EMPTY
        ))

    def probe(self):
        if self.busy or not self.selected:
            return
        chosen = [doc for doc in self.docs if doc in self.selected]
        self._begin_job(chosen)
        self.status.set("선택한 문서의 본문 조회 가능 여부를 확인합니다.")

        def run():
            passed = 0
            for index, doc in enumerate(chosen, 1):
                if self.stop.is_set():
                    break
                self.events.put(("step", "조회 점검", index, len(chosen)))
                self.events.put(("progress", doc, "조회 중"))
                result = analyze(doc, mode="probe")
                self.events.put(("result", Outcome(doc, result.report)))
                passed += int(result.report.ok)
            self.events.put(("probed", passed))

        self._launch(run)
