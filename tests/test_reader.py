import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nasca_md.model import Report, Result
from nasca_md.service import ROOT, save_markdown
from read_md import check_markdown, read_markdown


class PythonReaderTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="후속 처리 ")
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name) / "시험 파일.md"

    def run_reader(self):
        proc = subprocess.run(
            [sys.executable, str(ROOT / "read_md.py"), str(self.path)],
            cwd=self.path.parent,
            capture_output=True,
            timeout=15,
            check=False,
        )
        self.assertFalse(proc.stderr)
        result = json.loads(proc.stdout)
        self.assertEqual(proc.returncode, 0 if result["ok"] else 1)
        self.assertNotIn(self.path.name, str(result))
        return result

    def test_after_save_in_fresh_interpreter(self):
        text = "# 한글 테스트\n\n| A | B |\n| --- | --- |\n| 0012 | 27% |\n"
        report = Report("convert", stage="render")
        report.succeed("OK")
        self.assertTrue(save_markdown(Result(report, text), self.path).ok)
        self.assertEqual(read_markdown(self.path), text)
        details = self.run_reader()
        self.assertTrue(details["ok"])
        self.assertEqual(details["characters"], len(text))
        self.assertEqual(details["lines"], len(text.splitlines()))
        self.assertNotIn("0012", str(details))
        self.assertNotIn("한글 테스트", str(details))

    def test_strict_utf8_and_no_silent_substitution(self):
        self.path.write_bytes(b"# title\n\xff")
        self.assertEqual(self.run_reader()["code"], "INVALID_UTF8")
        with self.assertRaises(UnicodeDecodeError):
            read_markdown(self.path)

    def test_newlines_preserved(self):
        self.path.write_bytes(b"# Heading\r\n\r\nText\r\n")
        self.assertEqual(read_markdown(self.path), "# Heading\r\n\r\nText\r\n")

    def test_empty_or_binary_content(self):
        for value, code in [(b" \n\t", "EMPTY"), (b"abc\x00def", "NUL_IN_TEXT")]:
            self.path.write_bytes(value)
            self.assertEqual(check_markdown(self.path)["code"], code)

    def test_missing_denied_and_non_markdown(self):
        self.assertEqual(check_markdown(self.path)["code"], "NOT_FOUND")
        self.assertEqual(check_markdown(self.path.with_suffix(".docx"))["code"], "NOT_MARKDOWN")
        with patch.object(Path, "open", side_effect=PermissionError("private details")):
            denied = check_markdown(self.path)
        self.assertEqual(denied["code"], "ACCESS_DENIED")
        self.assertNotIn("private", str(denied))
