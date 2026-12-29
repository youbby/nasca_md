"""Opt-in integration tests using locally generated synthetic samples."""

import json
import os
import shutil
import tempfile
import time
import unittest
from pathlib import Path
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

        def wait_for_idle():
            limit = time.monotonic() + 130
            while panel.busy and time.monotonic() < limit:
                root.update()
                time.sleep(0.02)
            self.assertFalse(panel.busy)

        with tempfile.TemporaryDirectory() as tmp:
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
            target = base / "output" / "B" / "설계" / "검토.md"
            self.assertEqual(list((base / "output").rglob("*.md")), [target])
            self.assertEqual(target.read_text("utf-8"), (EXAMPLES / "word.md").read_text("utf-8"))
            self.assertFalse(panel.approved.get())
            self.assertEqual(app.modes.tab(1, "state"), "normal")
            panel.reload_btn.invoke()
            wait_for_idle()
            self.assertEqual(len(panel.docs), 2)
            self.assertFalse(panel.selected)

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
        app.confirm.invoke()
        self.assertEqual(app.md.get("1.0", "end-1c"), "")
        self.assertEqual(app.raw.get("1.0", "end-1c"), "")
        self.assertIsNone(app.result)
        self.assertIn("disabled", app.save_btn.state())
        app.clear_btn.invoke()
        self.assertIsNone(app.path)
