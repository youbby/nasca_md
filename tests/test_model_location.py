"""The user's GGUF and model preference outlive every source download."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nasca_md import model_location as location
from nasca_md.model import Stop
from nasca_md.service import ROOT


class ModelLocationTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=str(self.root / "user")))
        self.enterContext(patch.object(location, "MODELS", self.root / "legacy"))
        self.model = self.root / "Qwen 보관" / "회사 모델.GGUF"
        self.model.parent.mkdir()
        self.model.write_bytes(b"GGUF test model")

    def test_two_source_downloads_share_the_same_file_without_dependencies(self):
        def run(folder, *args):
            return subprocess.run(
                [sys.executable, "-B", "-S", str(folder / "run.py"), "models", *args],
                check=False, cwd=self.root, capture_output=True, encoding="utf-8", timeout=15,
                env={**os.environ, "PYTHONIOENCODING": "utf-8", "PYTHONPATH": ""},
            )

        first = self.root / "처음" / "nasca_md-main"
        second = self.root / "업데이트" / "nasca_md-main (2)"
        for folder in (first, second):
            package = folder / "nasca_md"
            package.mkdir(parents=True)
            shutil.copyfile(ROOT / "run.py", folder / "run.py")
            for script in (ROOT / "nasca_md").glob("*.py"):
                shutil.copyfile(script, package / script.name)
        before = self.model.stat()
        self.assertEqual(run(first).returncode, 1)
        self.assertFalse(location._settings_file().exists())
        result = run(first, "--select", str(self.model))
        self.assertEqual(result.returncode, 0, result.stderr)
        shutil.rmtree(first)
        result = run(second)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), self.model.name)
        self.assertNotIn(str(self.model.parent), result.stdout)
        self.assertEqual(location.model_path(location.default_model()), self.model)
        self.assertEqual(location._settings_file().read_text("utf-8"), str(self.model))
        self.assertEqual(list(self.root.rglob("*.GGUF")), [self.model])
        self.assertEqual(before.st_mtime_ns, self.model.stat().st_mtime_ns)
        self.assertEqual({p.name for p in second.iterdir()}, {"run.py", "nasca_md"})

    def test_bad_selection_or_failed_save_preserves_the_previous_file(self):
        location.select_model(self.model)
        invalid = self.model.with_name("broken.gguf")
        invalid.write_bytes(b"<!DOCTYPE html>")
        for path in (invalid, self.model.with_suffix(".md"), self.model.parent, self.root / "missing.gguf"):
            with self.subTest(path=path), self.assertRaises(Stop) as error:
                location.select_model(path)
            self.assertEqual(error.exception.code, "LLM_MODEL")
        with patch.object(location, "is_link", return_value=True), self.assertRaises(Stop):
            location.select_model(self.model)
        other = self.model.with_name("new.gguf")
        other.write_bytes(b"GGUF new")
        with patch.object(Path, "replace", side_effect=PermissionError), self.assertRaises(Stop) as error:
            location.select_model(other)
        self.assertEqual(error.exception.code, "LLM_SETTINGS")
        self.assertEqual(location.model_path(location.default_model()), self.model)
        self.assertEqual(list(location._settings_file().parent.iterdir()), [location._settings_file()])

    def test_missing_file_does_not_substitute_a_different_model(self):
        location.MODELS.mkdir()
        (location.MODELS / self.model.name).write_bytes(b"GGUF other version")
        location.select_model(self.model)
        self.model.unlink()
        with self.assertRaises(Stop) as error:
            location.model_path(self.model.name)
        self.assertEqual(error.exception.code, "LLM_MODEL")
        self.assertNotIn(str(self.root), str(error.exception))
        replacement = self.root / "다른 모델.gguf"
        replacement.write_bytes(b"GGUF replacement")
        location.select_model(replacement)
        self.assertEqual(location.installed_models(), [replacement.name])
        self.assertEqual(location.model_path(replacement.name), replacement)

    def test_invalid_settings_are_not_interpreted_as_paths_to_open(self):
        settings = location._settings_file()
        settings.parent.mkdir(parents=True)
        for value in ("", "../model.gguf", "https://example.org/a.gguf", r"\\server\share\model.gguf", "/path/\0.gguf"):
            with self.subTest(value=value):
                settings.write_text(value, encoding="utf-8")
                with self.assertRaises(Stop):
                    location.installed_models()
