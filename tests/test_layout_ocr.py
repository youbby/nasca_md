"""Optional OCR can fail independently of the authorized PowerPoint object reader."""

import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nasca_md.markdown import Builder
from nasca_md.model import Report, Stop
from nasca_md.powerpoint import read_powerpoint
from nasca_md.service import analyze, report_json


class Items(list):
    @property
    def Count(self):
        return len(self)


def shape(index, x, value):
    text = Mock()
    para = SimpleNamespace(Text=value, ParagraphFormat=SimpleNamespace(Bullet=SimpleNamespace(Visible=False)))
    text.Paragraphs.side_effect = lambda *args: para if args else SimpleNamespace(Count=1)
    return SimpleNamespace(
        Id=index, Visible=True, Type=1, HasTable=False, HasTextFrame=True,
        Left=x, Width=40, Top=20, Height=30,
        TextFrame=SimpleNamespace(HasText=True, TextRange=text),
    )


class LayoutOcrTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.scratch = Path(tmp.name)
        self.export = Mock()
        slides = Items()
        for index in (1, 2):
            shapes = Items([shape(1, 5, "변경 전 45분"), shape(2, 55, "변경 후 12분")])
            shapes.HasTitle = False
            slides.append(SimpleNamespace(
                SlideIndex=index, SlideShowTransition=SimpleNamespace(Hidden=False),
                Shapes=shapes, Export=self.export,
            ))
        self.doc = SimpleNamespace(Slides=slides, PageSetup=SimpleNamespace(SlideWidth=100, SlideHeight=80))

    def check_recovery(self, step):
        normal = Builder(Report("preview"), True)
        read_powerpoint(self.doc, normal)
        output = Builder(Report("convert"), True)
        read_powerpoint(self.doc, output, self.scratch)
        self.assertEqual(output.render(), normal.render())
        self.assertEqual(output.report.counts["split_slides"], 2)
        self.assertEqual(output.report.counts["layout_fallback"], 1)
        self.assertNotIn("layout_ocr", output.report.counts)
        details = report_json(output.report)
        self.assertIn(step, details)
        self.assertIn("슬라이드 1", details)
        self.assertNotIn("private", details)
        self.assertNotIn("45분", details)
        self.export.assert_called_once()
        self.assertEqual(list(self.scratch.iterdir()), [])
        return details

    def test_failed_slide_export_keeps_native_text_without_retry(self):
        def failing_export(name, *args):
            Path(name).write_bytes(b"incomplete")
            exc = Exception("private document and path")
            exc.hresult = -2147352567
            exc.excepinfo = (0, None, "private data", None, 0, -2147467259)
            raise exc

        self.export.side_effect = failing_export
        with patch("nasca_md.ocr._recognize") as recognize:
            details = self.check_recovery("임시 PNG 내보내기")
            recognize.assert_not_called()
        self.assertIn("0x80020009", details)
        self.assertIn("0x80004005", details)

    def test_windows_ocr_failure_removes_the_png(self):
        self.export.side_effect = lambda name, *args: Path(name).write_bytes(b"temporary")
        with patch("nasca_md.ocr._recognize", side_effect=RuntimeError("private")):
            self.check_recovery("Windows OCR 인식")

    def test_text_access_denied_still_stops(self):
        self.doc.Slides[0].Shapes[0].TextFrame.TextRange.Paragraphs.side_effect = PermissionError
        self.export.side_effect = RuntimeError()
        with self.assertRaises(PermissionError):
            read_powerpoint(self.doc, Builder(Report("convert"), True), self.scratch)

    def test_cleanup_failure_is_not_a_success(self):
        self.export.side_effect = RuntimeError()
        with patch.object(Path, "unlink", side_effect=PermissionError), self.assertRaises(Stop) as error:
            read_powerpoint(self.doc, Builder(Report("convert"), True), self.scratch)
        self.assertEqual(error.exception.code, "OCR_CLEANUP")

    def test_unavailable_scratch_directory_runs_worker_once_without_export(self):
        def run(*args, **kwargs):
            request = json.loads(kwargs["input"])
            self.assertIsNone(request["layout_dir"])
            self.assertTrue(request["approved"])
            report = Report("convert", ok=True, code="OK")
            data = {"report": report.public(), "markdown": "native text", "plain": ""}
            return subprocess.CompletedProcess([], 0, json.dumps(data).encode("utf-8"))

        with (
            patch("nasca_md.service.tempfile.TemporaryDirectory", side_effect=OSError("private path")),
            patch("nasca_md.service.subprocess.run", side_effect=run) as worker,
        ):
            result = analyze(Path("private.pptx"), approved=True, mode="convert", layout_output=self.scratch)
        worker.assert_called_once()
        self.assertTrue(result.report.ok)
        self.assertEqual(result.markdown, "native text")
        self.assertIn("임시 폴더 준비", result.report.warnings[0])
        self.assertNotIn("private", report_json(result.report))
