"""Opt-in integration tests using locally generated synthetic samples."""

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from nasca_md.service import ROOT, analyze, report_json, save_markdown

EXAMPLES = ROOT / "examples"
LIVE = os.environ.get("NASCA_MD_LIVE") == "1"


@unittest.skipUnless(LIVE, "set NASCA_MD_LIVE=1 to run Office and Windows OCR")
class DesktopTests(unittest.TestCase):
    def check_sample(self, ext: str, golden: str, engine: str):
        source = EXAMPLES / f"sample.{ext}"
        # Check that Office doesn't change the synthetic input.
        before = source.read_bytes()
        probe = analyze(source)
        self.assertTrue(probe.report.ok, report_json(probe.report))
        self.assertEqual(probe.report.engine, engine)
        self.assertGreater(probe.report.counts["characters"], 0)
        self.assertEqual(probe.markdown, "")
        self.assertEqual(probe.plain, "")
        self.assertNotIn("sample", report_json(probe.report))
        result = analyze(source, mode="convert", approved=True)
        self.assertTrue(result.report.ok, report_json(result.report))
        self.assertEqual(probe.report.counts, result.report.counts)
        self.assertEqual(result.plain, "")
        self.assertNotIn("HIDDEN", result.markdown)
        expected = (EXAMPLES / golden).read_text(encoding="utf-8")
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "테스트 결과.md"
            report = save_markdown(result, target)
            self.assertTrue(report.ok, report_json(report))
            self.assertEqual(target.read_bytes().decode("utf-8"), expected)
        self.assertEqual(before, source.read_bytes())

    def test_word(self):
        self.check_sample("docx", "word.md", "Word")

    @unittest.skipUnless(os.environ.get("NASCA_MD_LLM_LIVE") == "1", "requires a selected Qwen3 GGUF")
    def test_batch_worker_order_for_office_then_qwen(self):
        import subprocess

        from nasca_md.batch import Options, convert_selected, scan_folder
        from nasca_md.model_location import default_model

        with tempfile.TemporaryDirectory() as tmp:
            folder = Path(tmp) / "업무"
            folder.mkdir()
            for ext in ("docx", "pptx"):
                shutil.copyfile(EXAMPLES / f"sample.{ext}", folder / f"문서.{ext}")
            docs = scan_folder(folder)
            children = []
            launch = subprocess.Popen

            def trace(args, *pos, **kw):
                if args[-1] == "--llm-worker":
                    self.assertEqual([p.poll() for _, p in children], [0, 0])
                    self.assertEqual(len(list((folder / "output/raw").glob("*.md"))), 2)
                    self.assertFalse(list((folder / "output").glob("*.md")))
                process = launch(args, *pos, **kw)
                children.append((args[-1], process))
                return process

            options = Options(True, model=os.environ.get("NASCA_MD_MODEL", default_model()))
            with (
                patch("nasca_md.history._history_dir", return_value=Path(tmp) / "history"),
                patch("subprocess.Popen", side_effect=trace),
            ):
                results = list(convert_selected(folder, docs, options))
            self.assertEqual([name for name, _ in children], ["--worker", "--worker", "--llm-worker"])
            self.assertTrue(all(process.poll() == 0 for _, process in children))
            self.assertEqual(len(results), 2)
            for item in results:
                self.assertTrue(item.report.ok, report_json(item.report))
                self.assertEqual(item.raw.name, item.target.name)
                self.assertNotEqual(item.raw, item.target)
                self.assertTrue(item.raw.is_file() and item.target.is_file())

    def test_excel(self):
        self.check_sample("xlsx", "excel.md", "Excel")

    def test_powerpoint(self):
        self.check_sample("pptx", "powerpoint.md", "PowerPoint")

    def test_ocr(self):
        self.check_sample("png", "ocr.md", "Windows OCR")

    def test_folder_gui_converts_only_the_selected_relative_path(self):
        from nasca_md.gui import App, tk

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root)
        panel = app.folder_panel
        self.assertEqual(app.modes.index("current"), 0)
        if panel.use_llm.get():
            panel.llm_check.invoke()  # This suite only needs Office and Windows OCR.

        def wait_for_idle():
            limit = time.monotonic() + 130
            while panel.busy and time.monotonic() < limit:
                root.update()
                time.sleep(0.02)
            self.assertFalse(panel.busy)

        with tempfile.TemporaryDirectory() as tmp, patch("nasca_md.history._history_dir", return_value=Path(tmp)):
            base = Path(tmp)
            for team in ("A", "B"):
                source = base / team / "설계" / "검토.docx"
                source.parent.mkdir(parents=True)
                shutil.copyfile(EXAMPLES / "sample.docx", source)
            (base / "자료.xlsx").touch()
            with patch("nasca_md.folder_gui.filedialog.askdirectory", return_value=tmp):
                panel.browse_btn.invoke()
            wait_for_idle()
            self.assertEqual(len(panel.docs), 2)
            self.assertFalse(panel.selected)
            self.assertEqual(panel.tree.set("0", "name"), str(Path("A/설계/검토.docx")))
            self.assertFalse((base / "output").exists())
            panel.all_btn.invoke()
            panel.confirm.invoke()
            panel.tree.focus("0")
            panel._space()
            self.assertFalse(panel.approved.get())
            self.assertIn("disabled", panel.convert_btn.state())
            panel.confirm.invoke()
            panel.convert_btn.invoke()
            self.assertEqual(app.modes.tab(1, "state"), "disabled")
            wait_for_idle()
            target = base / "output" / "raw" / "B" / "설계" / "검토.md"
            self.assertEqual(list((base / "output").rglob("*.md")), [target])
            self.assertEqual(target.read_text("utf-8"), (EXAMPLES / "word.md").read_text("utf-8"))
            self.assertFalse(panel.approved.get())
            self.assertEqual(app.modes.tab(1, "state"), "normal")
            with (
                patch.object(panel.tree, "identify_region", return_value="cell"),
                patch.object(panel.tree, "identify_row", return_value="1"),
                patch.object(panel.tree, "identify_column", return_value="#5"),
            ):
                panel._click(SimpleNamespace(x=0, y=0))
            self.wait_for_viewer(root, app.viewer)
            self.assertTrue(app._viewing())
            self.assertEqual(app.viewer.path, target)
            self.assertIn("문서 변환 테스트", app.viewer.text.get("1.0", "end"))
            self.assertEqual(set(app.viewer.paths.values()), {target})
            self.assertEqual(panel.selected, {panel.docs[1]})
            app.modes.select(panel)
            panel.reload_btn.invoke()
            wait_for_idle()
            self.assertEqual(len(panel.docs), 2)
            self.assertFalse(panel.selected)
            self.assertEqual(panel.tree.set("1", "stage"), "원문 저장됨")
            panel.tree.focus("1")
            with patch("nasca_md.folder_gui.messagebox.showinfo") as details:
                panel._details()
                info = details.call_args.args[1]
                self.assertIn("현재 원본", info)
                self.assertIn("변환 당시", info)
                self.assertIn(str(target.relative_to(base)), info)
            self.assertFalse(panel.selected)
            panel.new_btn.invoke()
            self.assertEqual(panel.selected, {panel.docs[0]})
            panel.all_btn.invoke()
            panel.confirm.invoke()
            with patch("nasca_md.folder_gui.messagebox.askyesnocancel", return_value=None):
                panel.convert_btn.invoke()
            self.assertFalse(panel.busy)
            self.assertEqual(list((base / "output").rglob("*.md")), [target])
            with patch("nasca_md.folder_gui.messagebox.askyesnocancel", return_value=False) as confirm:
                panel.convert_btn.invoke()
                self.assertEqual(confirm.call_args.kwargs["default"], "no")
            wait_for_idle()
            self.assertEqual(panel.tree.set("1", "stage"), "건너뜀")
            self.assertEqual(panel.tree.set("0", "stage"), "원문 저장")
            self.assertEqual(len(list((base / "output").rglob("*.md"))), 2)
            panel.select([panel.docs[1]])
            panel.confirm.invoke()
            with patch("nasca_md.folder_gui.messagebox.askyesnocancel", return_value=True):
                panel.convert_btn.invoke()
            wait_for_idle()
            self.assertTrue(target.with_name("검토 (2).md").is_file())
            files = {p: p.read_bytes() for p in base.rglob("*") if p.suffix in (".docx", ".md")}
            with patch("nasca_md.folder_gui.messagebox.askyesno", return_value=False):
                panel.history_menu.invoke(0)
            self.assertEqual(panel.history.total, 2)
            with patch("nasca_md.folder_gui.messagebox.askyesno", return_value=True):
                panel.history_menu.invoke(0)
                wait_for_idle()
                self.assertEqual(set(panel.history.records), {panel.docs[0]})
                self.assertEqual(panel.tree.set("1", "stage"), "대기")
                panel.history_menu.invoke(1)
                wait_for_idle()
            panel.reload_btn.invoke()
            wait_for_idle()
            self.assertEqual(panel.history.total, 0)
            self.assertIn("disabled", panel.history_btn.state())
            self.assertEqual({p: p.read_bytes() for p in files}, files)

    def test_gui_preview_save_and_clear(self):
        from nasca_md.gui import App, tk

        root = tk.Tk()
        root.withdraw()
        self.addCleanup(root.destroy)
        app = App(root)
        self.assertIn("disabled", app.probe_btn.state())
        app.select(EXAMPLES / "sample.xlsx")
        self.assertIn("disabled", app.preview_btn.state())
        app.confirm.invoke()
        app.formula_check.invoke()
        app.preview_btn.invoke()
        self.assertTrue(app.busy)
        limit = time.monotonic() + 130
        while app.busy and time.monotonic() < limit:
            root.update()
            time.sleep(0.02)
        self.assertFalse(app.busy)
        self.assertTrue(app.report.ok, report_json(app.report))
        self.assertEqual(app.tabs.index("current"), 2)
        self.assertIn("=SUM(B2:B3)", app.md.get("1.0", "end"))
        self.assertNotIn("HIDDEN", app.raw.get("1.0", "end"))
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "테스트 결과.md"
            diag = Path(tmp) / "진단.json"
            with patch("nasca_md.gui.filedialog.asksaveasfilename", side_effect=[str(target), str(diag)]):
                app.save_btn.invoke()
                app.report_btn.invoke()
            self.assertIn("=SUM(B2:B3)", target.read_text(encoding="utf-8"))
            details = diag.read_text(encoding="utf-8")
            self.assertNotIn("=SUM", details)
            self.assertNotIn("sample.xlsx", details)
            self.assertIn("write", json.loads(details)["completed"])
            app.view_btn.invoke()
            self.wait_for_viewer(root, app.viewer)
            self.assertEqual(app.viewer.path, target)
            self.assertIn("=SUM(B2:B3)", app.viewer.text.get("1.0", "end"))
            app.modes.select(1)
        app.confirm.invoke()
        self.assertEqual(app.md.get("1.0", "end-1c"), "")
        self.assertEqual(app.raw.get("1.0", "end-1c"), "")
        self.assertIsNone(app.result)
        self.assertIn("disabled", app.save_btn.state())
        app.clear_btn.invoke()
        self.assertIsNone(app.path)

    def wait_for_viewer(self, root, viewer):
        root.update()
        limit = time.monotonic() + 10
        while viewer.jobs and time.monotonic() < limit:
            root.update()
            time.sleep(0.01)
        root.update()
        self.assertFalse(viewer.jobs)
