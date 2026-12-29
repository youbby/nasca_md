"""Offline delivery uses a fresh destination and an explicit list of runtime files."""

import hashlib
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import setup_offline
from nasca_md import ABI
from tools import prepare_offline as transfer


class OfflineTransferTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.base = Path(folder.name)
        self.root = self.base / "준비 폴더"
        self.model = self.root / "models" / "qwen3.gguf"
        self.license = self.model.with_suffix(".LICENSE.txt")
        self.dest = self.base / "dist" / "nasca_md"
        self.model.parent.mkdir(parents=True)
        self.model.write_bytes(b"GGUF test data")
        self.license.write_text("model license", encoding="utf-8")
        for name in (
            "README.md", "run.py", "read_md.py", "requirements.txt", "nasca_md/__init__.py",
            "nasca_md/local_llm.py", "nasca_md/private.log", "models/other.gguf", ".env",
            "output/raw/document.md", "examples/document.docx", "history.sqlite", "llm/old.exe",
        ):
            file = self.root / name
            file.parent.mkdir(exist_ok=True, parents=True)
            file.touch()
        self.enterContext(patch.object(transfer, "ROOT", self.root))
        self.enterContext(patch("builtins.print"))
        self.enterContext(patch.object(transfer, "install_wheels", side_effect=self.fake_dependencies))
        self.test_run = self.enterContext(patch.object(transfer.subprocess, "run"))

    @staticmethod
    def fake_dependencies(target):
        for name in ("llama_cpp/lib/llama.dll", "llama_cpp/lib/llama.lib", "bin/tools.exe", "numpy/__init__.py"):
            path = target / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.touch()

    def test_package_is_self_contained_and_contains_no_user_files(self):
        transfer.prepare(self.dest, self.model)
        self.assertEqual(self.test_run.call_count, 2)
        args = self.test_run.call_args.args[0]
        self.assertEqual(args[:3], [sys.executable, "-B", "-S"])
        self.assertEqual(args[-3:], ["models", "--test", self.model.name])
        installed = {p.relative_to(self.dest).as_posix() for p in self.dest.rglob("*") if p.is_file()}
        self.assertEqual(installed, {
            "README.md", "run.py", "read_md.py", "requirements.txt", "nasca_md/__init__.py",
            "nasca_md/local_llm.py", "사용안내.txt", "models/SHA256.txt", "models/qwen3.gguf",
            "models/qwen3.LICENSE.txt", f"vendor/{ABI}/llama_cpp/lib/llama.dll", f"vendor/{ABI}/numpy/__init__.py",
        })
        digest = hashlib.sha256(self.model.read_bytes()).hexdigest()
        self.assertEqual((self.dest / "models/SHA256.txt").read_text().strip(), digest + "  " + self.model.name)
        self.assertIn(self.model.name, (self.dest / "사용안내.txt").read_text(encoding="utf-8-sig"))
        self.assertFalse(list(self.base.rglob("*.zip")))

    def test_existing_directory_is_never_overwritten(self):
        self.dest.mkdir(parents=True)
        existing = self.dest / "run.py"
        existing.write_bytes(b"previous")
        with self.assertRaises(ValueError):
            transfer.prepare(self.dest, self.model)
        self.assertEqual(existing.read_bytes(), b"previous")
        self.test_run.assert_not_called()

    def test_malformed_or_corrupt_model_is_never_published(self):
        self.model.write_bytes(b"an HTML download page")
        with self.assertRaises(ValueError):
            transfer.prepare(self.dest, self.model)
        self.assertFalse(self.dest.exists())
        self.model.write_bytes(b"GGUF test data")
        with patch.object(transfer, "_digest", side_effect=["a", "b"]), self.assertRaises(ValueError):
            transfer.prepare(self.dest, self.model)
        self.assertFalse(self.dest.exists())
        self.test_run.assert_not_called()

    def test_failure_of_the_real_model_check_does_not_publish_partial_files(self):
        self.test_run.side_effect = [None, subprocess.CalledProcessError(1, ["run.py", "models", "--test"])]
        with self.assertRaises(subprocess.CalledProcessError):
            transfer.prepare(self.dest, self.model)
        self.assertEqual(list(self.dest.parent.iterdir()), [])
        self.assertTrue(self.model.is_file())

    def test_rejects_wrong_abi_or_existing_dependency_directory(self):
        with patch.object(setup_offline, "ABI", "cp314-win32"), self.assertRaises(ValueError):
            setup_offline.install_wheels(self.base / "fresh")
        with self.assertRaises(ValueError):
            setup_offline.install_wheels(self.root)
        self.test_run.assert_not_called()
