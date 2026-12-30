import io
import json
import subprocess
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from unittest.mock import patch

from nasca_md.__main__ import main
from nasca_md.files import WriteTarget, available_output, matches_utf8, write_new
from nasca_md.markdown import MAX_COLUMNS, Builder, clean, escape
from nasca_md.model import Report, Result, Stop
from nasca_md.service import analyze, report_json, save_markdown, save_report
from nasca_md.worker import process


class MarkdownTests(unittest.TestCase):
    def test_clean_controls_and_decode_references_without_changing_identifiers(self):
        self.assertEqual(clean("  R&amp;D  &#160;A_01\u200b  2~8℃  10% ± 2%"), "R&D A_01 2~8℃ 10% ± 2%")
        self.assertEqual(clean("\ufeff시험&#xB7;항목&nbsp;&#xA0;1\u00ad\x07"), "시험·항목 1")
        self.assertEqual(clean("자료_x000D__x000A_다음&#11;끝"), "자료\n다음\n끝")
        self.assertEqual(clean("&#x1f4dd; &#xD800; &#99999999; &notreal;"), "📝 &#xD800; &#99999999; &notreal;")
        self.assertEqual(clean("A&amp;#160;B &amp;lt; 30"), "A B < 30")
        self.assertEqual(clean("=IF(1, \"A  B\", \"C\")"), '=IF(1, "A  B", "C")')
        self.assertEqual(clean(r"C:\work\A_01\x00"), r"C:\work\A_01\x00")
        self.assertEqual(clean("모델_x0041_ 👩\u200d💻"), "모델_x0041_ 👩\u200d💻")

    def test_normalize_before_counting_and_escape_only_for_the_destination(self):
        out = Builder(Report("convert"), True)
        out.text("R&amp;D   A_01 2~8℃ | 3 &lt; 5\v단위 ±0.02 mm")
        out.table([["구분", "범위"], ["R&amp;D", "2~8℃ | A_01\n두 번째 줄"]])
        md, plain = out.render()
        self.assertIn("R&D A_01 2~8℃ | 3 < 5  \n단위 ±0.02 mm", md)
        self.assertIn("3 < 5\n단위 ±0.02 mm", plain)
        self.assertIn(r"| R&D | 2~8℃ \| A_01<br>두 번째 줄 |", md)
        self.assertIn("2~8℃ | A_01\n두 번째 줄", plain)
        self.assertNotIn("&amp;", md)
        self.assertNotIn("<img", escape(clean("&lt;img src=x onerror=x&gt;")))
        out = Builder(Report("probe"), False)
        out.text("고객&#160;  자료\u200b")
        self.assertEqual(out.report.counts["characters"], len("고객 자료"))

    def test_literal_content(self):
        self.assertEqual(clean("가\v나\r\x07"), "가\n나")
        self.assertEqual(escape("A|B\nx"), "A|B\nx")
        self.assertEqual(escape("A|B\nx", cell=True), r"A\|B<br>x")
        self.assertEqual(escape("# 제목"), r"\# 제목")
        self.assertEqual(escape("1. 테스트"), r"1\. 테스트")
        self.assertEqual(escape("=SUM(A1:A3)"), "=SUM(A1:A3)")
        self.assertEqual(escape("-17.5"), "-17.5")
        self.assertNotIn("<img", escape("<img src=x onerror=x>"))
        self.assertEqual(escape("![image](https://invalid.test/a)"), r"!\[image\](https://invalid.test/a)")

    def test_tables_and_lists(self):
        out = Builder(Report("preview"), True)
        out.text("시트", level=1, content=False)
        out.table([["키", "값"], [0, False], ["한글 | text\n두 번째 줄"]])
        out.text("one", marker="- ")
        out.text("two", marker="- ")
        md, plain = out.render()
        self.assertIn("| --- | --- |", md)
        self.assertIn("| 0 | False |", md)
        self.assertIn("| 한글 \\| text<br>두 번째 줄 |  |", md)
        self.assertIn("\n- one\n- two\n", md)
        self.assertIn("한글 | text\n두 번째 줄", plain)
        self.assertEqual(out.report.counts["cells"], 6)

    def test_probe_retains_no_blocks(self):
        out = Builder(Report("probe"), False)
        out.text("민감한 테스트")
        out.table([["secret", "value"]])
        self.assertEqual(out._blocks, [])
        self.assertNotIn("secret", report_json(out.report))
        self.assertNotIn("민감한", report_json(out.report))
        self.assertGreater(out.report.counts["characters"], 0)

    def test_limits(self):
        out = Builder(Report("preview"), True)
        with self.assertRaises(Stop) as raised:
            out.table([[""] * (MAX_COLUMNS + 1)])
        self.assertEqual(raised.exception.code, "LIMIT")

    def test_labels_are_not_content(self):
        out = Builder(Report("preview"), True)
        out.text("총괄", level=1, content=False)
        out.text("", level=1, label="슬라이드 1")
        out.table([[None, "  "]])
        self.assertEqual(out.report.counts.get("characters", 0), 0)


class OperationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.source = self.root / "고객사_123.docx"
        self.source.touch()

    def test_missing_dependency_points_to_common_requirements_and_package(self):
        for suffix, reader, package in (
            (".doc", "nasca_md.office.read_office", "pywin32"),
            (".pptx", "nasca_md.office.read_office", "pywin32"),
            (".png", "nasca_md.ocr.read_image", "winrt"),
        ):
            with self.subTest(suffix=suffix), patch(reader, side_effect=ImportError("private/path")):
                path = self.source.with_suffix(suffix)
                path.touch()
                result = process(path, "convert", True, False, "ko")
                self.assertEqual(result.report.code, "MISSING_DEPENDENCY")
                self.assertIn("requirements.txt", result.report.message)
                self.assertIn(package, result.report.message)
                self.assertNotIn("private/path", report_json(result.report))
                self.assertEqual(result.markdown, "")

    def test_invalid_input_and_approval(self):
        with patch("nasca_md.office.read_office") as reader:
            for name, mode, approved, code in [
                ("a.docm", "probe", False, "UNSUPPORTED"),
                ("a.pdf", "probe", False, "UNSUPPORTED"),
                ("missing.docx", "probe", False, "INPUT"),
                (self.source.name, "convert", False, "APPROVAL_REQUIRED"),
                (self.source.name, "preview", False, "APPROVAL_REQUIRED"),
            ]:
                with self.subTest(code=code):
                    result = process(self.root / name, mode, approved, False, "ko")
                    self.assertEqual(result.report.code, code)
                    self.assertFalse(result.markdown)
            reader.assert_not_called()

    def test_failed_office_does_not_try_ocr_or_leak_content(self):
        def fail(_path, out, _formulas):
            out.text("민감한 본문")
            raise PermissionError("민감한 상세 오류와 고객사_123.docx")

        with patch("nasca_md.office.read_office", side_effect=fail), patch("nasca_md.ocr.read_image") as ocr:
            result = process(self.source, "convert", True, False, "ko")
        self.assertEqual(result.report.code, "ACCESS_DENIED")
        self.assertEqual((result.markdown, result.plain), ("", ""))
        self.assertNotIn("민감한", report_json(result.report))
        self.assertNotIn(self.source.stem, report_json(result.report))
        ocr.assert_not_called()
        target = self.root / "error.md"
        self.assertFalse(save_markdown(result, target).ok)
        self.assertFalse(target.exists())

    def test_no_text(self):
        with patch("nasca_md.ocr.read_image"):
            image = self.source.with_suffix(".png")
            image.touch()
            result = process(image, "preview", True, False, "ko")
        self.assertEqual(result.report.code, "NO_TEXT")
        self.assertFalse(result.markdown)

    def test_timeout_sanitized(self):
        with patch("nasca_md.service.subprocess.run", side_effect=subprocess.TimeoutExpired("private", 2)):
            result = analyze(self.source, timeout=2)
        self.assertEqual(result.report.code, "TIMEOUT")
        self.assertNotIn("private", report_json(result.report))

    def test_failed_cli_has_safe_report(self):
        path = self.root / "report.json"
        stdout = io.StringIO()
        with redirect_stdout(stdout):
            code = main(
                [
                    "convert",
                    str(self.source),
                    "-o",
                    str(self.root / "doc.md"),
                    "--report",
                    str(path),
                    "--json",
                ]
            )
        self.assertEqual(code, 1)
        report = json.loads(stdout.getvalue())
        self.assertEqual(report["code"], "APPROVAL_REQUIRED")
        self.assertEqual(report, json.loads(path.read_text(encoding="utf-8")))
        self.assertNotIn(self.source.stem, stdout.getvalue())
        self.assertNotIn(str(self.root), stdout.getvalue())

    def test_save_only_new_files(self):
        path = self.root / "한글 결과.md"
        report = Report("preview", stage="render")
        report.succeed("OK")
        result = Result(report, "# 제목\n", "제목")
        saved = save_markdown(result, path)
        self.assertTrue(saved.ok)
        self.assertIn("write", saved.completed)
        self.assertIn("verify", saved.completed)
        self.assertNotIn("write", report.completed)
        self.assertEqual(path.read_bytes(), "# 제목\n".encode())
        self.assertEqual(save_markdown(result, path).code, "EXISTS")
        self.assertEqual(save_markdown(result, self.source).code, "OUTPUT_TYPE")
        self.assertEqual(self.source.read_bytes(), b"")
        self.assertEqual(path.read_text(encoding="utf-8"), "# 제목\n")
        diag = self.root / "diag.json"
        save_report(saved, diag)
        self.assertNotIn("제목", diag.read_text(encoding="utf-8"))
        with self.assertRaises(FileExistsError):
            save_report(saved, diag)

    def test_utf8_chunks_preserve_exact_bytes_and_detect_a_changed_tail(self):
        path = self.root / "긴 문서.md"
        prefix = "가" * 65_535 + "🔎"
        source = prefix + "끝\r\n"
        write_new(path, source, ".md")
        self.assertEqual(path.read_bytes(), source.encode("utf-8"))
        self.assertTrue(matches_utf8(path, source))
        for suffix in ("앞\r\n", "끝\r", "끝\r\n "):
            with self.subTest(suffix=suffix):
                self.assertFalse(matches_utf8(path, prefix + suffix))

    def test_explicit_overwrite_verifies_before_replace_and_rejects_late_changes(self):
        result = Result(Report("preview", ok=True), "# 새 문서\n")
        path = self.root / "결과.md"
        path.write_bytes(b"old")
        approved = WriteTarget.inspect(path)
        with patch("nasca_md.service.matches_utf8", return_value=False):
            self.assertEqual(save_markdown(result, approved).code, "MISMATCH")
        self.assertEqual(path.read_bytes(), b"old")
        with patch.object(Path, "replace", side_effect=PermissionError):
            self.assertEqual(save_markdown(result, approved).code, "ACCESS_DENIED")
        self.assertEqual(path.read_bytes(), b"old")

        def edit_during_readback(staged, text):
            self.assertEqual(staged.parent, path.parent)
            self.assertNotEqual(staged, path)
            path.write_bytes(b"other writer")
            return matches_utf8(staged, text)

        with patch("nasca_md.service.matches_utf8", side_effect=edit_during_readback):
            self.assertEqual(save_markdown(result, approved).code, "CHANGED")
        self.assertEqual(path.read_bytes(), b"other writer")
        self.assertTrue(save_markdown(result, WriteTarget.inspect(path)).ok)
        self.assertEqual(path.read_bytes(), result.markdown.encode())
        self.assertEqual(list(self.root.glob("*.md")), [path])
        self.assertEqual(save_markdown(result, approved).code, "CHANGED")

    def test_no_overwrite_authority_for_new_names_or_non_markdown_files(self):
        result = Result(Report("preview", ok=True), "new")
        path = self.root / "결과.md"
        choice = WriteTarget.inspect(path)
        path.write_bytes(b"race")
        self.assertEqual(save_markdown(result, choice).code, "EXISTS")
        self.assertEqual(path.read_bytes(), b"race")
        self.assertEqual(save_markdown(result, WriteTarget.inspect(self.source)).code, "OUTPUT_TYPE")
        self.assertEqual(self.source.read_bytes(), b"")

    def test_available_output_preserves_dots_and_only_suggests_a_name(self):
        for extension in (".md", ".html"):
            original = self.root / ("보고서.v2" + extension)
            self.assertEqual(available_output(original), (original, 1))
            original.touch()
            (self.root / ("보고서.v2 (2)" + extension)).touch()
            target, number = available_output(original)
            self.assertEqual((target.name, number), ("보고서.v2 (3)" + extension, 3))
            self.assertFalse(target.exists())

    def test_failed_write_removes_own_partial_result(self):
        path = self.root / "new.md"
        with patch("nasca_md.files.os.fsync", side_effect=OSError("private")), self.assertRaises(OSError):
            write_new(path, "body", ".md")
        self.assertFalse(path.exists())

    def test_verification_failure_keeps_saved_file(self):
        report = Report("preview", stage="render")
        report.succeed("OK")
        path = self.root / "new.md"
        with patch("nasca_md.service.write_new", side_effect=lambda p, *_: p.write_bytes(b"changed")):
            saved = save_markdown(Result(report, "expected"), path)
        self.assertEqual(saved.code, "MISMATCH")
        self.assertEqual(saved.stage, "verify")
        self.assertIn("write", saved.completed)
        self.assertNotIn("verify", saved.completed)
        self.assertEqual(path.read_bytes(), b"changed")

    def test_readback_denied_is_different_from_write_denied(self):
        report = Report("preview", stage="render")
        report.succeed("OK")
        path = self.root / "new.md"
        with patch("nasca_md.service.write_new"), patch.object(Path, "open", side_effect=PermissionError):
            saved = save_markdown(Result(report, "expected"), path)
        self.assertEqual(saved.stage, "verify")
        self.assertEqual(saved.code, "ACCESS_DENIED")
        self.assertTrue(saved.warnings)

    def test_probe_cannot_be_saved_as_markdown(self):
        report = Report("probe", stage="read")
        report.succeed("OK")
        path = self.root / "probe.md"
        self.assertEqual(save_markdown(Result(report), path).code, "NO_PREVIEW")
        self.assertFalse(path.exists())

    def test_refuses_existing_output_before_open(self):
        path = self.root / "existing.md"
        path.write_text("preserve", encoding="utf-8")
        with patch("nasca_md.__main__.analyze") as reader, redirect_stdout(io.StringIO()):
            code = main(["convert", str(self.source), "-o", str(path), "--approved"])
        self.assertEqual(code, 1)
        reader.assert_not_called()
        self.assertEqual(path.read_bytes(), b"preserve")
