import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import run
from nasca_md.service import ROOT, analyze


class DirectScriptTests(unittest.TestCase):
    def test_pip_uses_the_configured_index_and_windows_wheels(self):
        requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        self.assertNotIn("index-url", requirements)
        self.assertNotIn("https://", requirements)
        self.assertIn("--only-binary=:all:", requirements)
        self.assertIn("--require-hashes", requirements)
        for package in ("pywin32", "winrt-runtime", "winrt-Windows.Media.Ocr", "cyllama"):
            self.assertIn(package + "==", requirements)
        self.assertNotIn("llama-cpp-python", requirements)

    def test_no_arguments_launches_gui(self):
        gui = Mock()
        with (
            patch.dict(sys.modules, {"nasca_md.gui": gui}),
            patch.object(sys, "argv", ["run.py"]),
        ):
            self.assertEqual(run.main(), 0)
        gui.launch.assert_called_once_with()

    def test_worker_uses_same_python_and_keeps_request_off_command_line(self):
        path = Path("사내 문서.docx")
        with patch("nasca_md.service.subprocess.run") as start:
            start.return_value.returncode = 1
            result = analyze(path)
        self.assertEqual(result.report.code, "WORKER")
        self.assertEqual(
            start.call_args.args[0], [sys.executable, str(ROOT / "run.py"), "--worker"]
        )
        self.assertEqual(
            json.loads(start.call_args.kwargs["input"])["path"], str(path.absolute())
        )

    def test_source_only_from_another_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / "문서 변환"
            package = root / "nasca_md"
            package.mkdir(parents=True)
            for source in (ROOT / "nasca_md").glob("*.py"):
                shutil.copyfile(source, package / source.name)
            script = root / "run.py"
            shutil.copyfile(ROOT / "run.py", script)
            proc = subprocess.run(
                [sys.executable, str(script), "probe", "비공개.docx", "--json"],
                cwd=tmp,
                check=False,
                env={**os.environ, "PYTHONIOENCODING": "utf-8"},
                capture_output=True,
                encoding="utf-8",
                timeout=15,
            )
            self.assertEqual(proc.returncode, 1, proc.stderr)
            self.assertEqual(json.loads(proc.stdout)["code"], "INPUT")
            self.assertNotIn("비공개", proc.stdout)
            self.assertFalse((root / ".venv").exists())
            self.assertFalse((root / "vendor").exists())
