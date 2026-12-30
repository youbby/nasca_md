import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from nasca_md.batch import Options, convert_selected, scan_folder
from nasca_md.files import WriteTarget
from nasca_md.history import HISTORY_WARNING, clear_history, load_history
from nasca_md.md_jobs import SavePlan
from nasca_md.model import OpenDocument, Report, Result


def converted(*args, **kwargs):
    report = Report("convert", stage="render")
    report.succeed("OK")
    return Result(report, "# Private text 7451\n")


class HistoryTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "input"
        self.root.mkdir()
        self.local = Path(tmp.name) / "local"
        local = patch("nasca_md.history._history_dir", return_value=self.local)
        local.start()
        self.addCleanup(local.stop)
        read = patch("nasca_md.batch.analyze", side_effect=converted)
        self.read = read.start()
        self.addCleanup(read.stop)

    def file(self, name="dept/Confidential-123.docx", data=b"private input"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data)
        return path

    def run_batch(self, docs, reconvert=()):
        options = Options(approved=True, reconvert=frozenset(reconvert), model=None)
        return list(convert_selected(self.root, docs, options))

    def test_repeat_skips_office_and_explicit_reconvert_numbers_the_target(self):
        self.file()
        docs = scan_folder(self.root)
        first = self.run_batch(docs)[0]
        self.assertTrue(first.report.ok)
        self.assertEqual(first.target.name, "Confidential-123.md")
        before = first.target.read_bytes()
        again = scan_folder(self.root)
        history = load_history(self.root, again)
        self.assertEqual(history.records[again[0]].state, "raw")
        self.assertTrue(self.run_batch(again)[0].skipped)
        self.assertEqual(self.read.call_count, 1)
        forced = self.run_batch(again, again)[0]
        self.assertEqual(self.read.call_count, 2)
        self.assertEqual(forced.target.name, "Confidential-123 (2).md")
        self.assertEqual(first.target.read_bytes(), before)
        self.assertEqual(load_history(self.root, again).records[again[0]].target, forced.target)
        self.assertTrue(self.run_batch(again)[0].skipped)
        self.assertEqual(self.read.call_count, 2)
        raw = next(self.local.glob("*.sqlite3")).read_bytes()
        for string in (b"Confidential-123", b"confidential-123", b"Private text", b"private input"):
            self.assertNotIn(string, raw)

    def test_timestamp_size_and_output_existence(self):
        path = self.file()
        self.run_batch(scan_folder(self.root))
        original = path.stat()
        os.utime(path, ns=(original.st_atime_ns, original.st_mtime_ns + 5_000_000_000))
        docs = scan_folder(self.root)
        self.assertEqual(load_history(self.root, docs).records[docs[0]].state, "changed")
        self.run_batch(docs)
        stamp = path.stat().st_mtime_ns
        path.write_bytes(b"changed size with same date")
        os.utime(path, ns=(stamp, stamp))
        docs = scan_folder(self.root)
        self.assertEqual(load_history(self.root, docs).records[docs[0]].state, "changed")
        result = self.run_batch(docs)[0]
        result.target.unlink()
        self.assertEqual(load_history(self.root, docs).records[docs[0]].state, "missing")
        self.assertFalse(self.run_batch(docs)[0].skipped)
        self.assertEqual(self.read.call_count, 4)

    def test_open_source_can_replace_an_output_without_claiming_the_old_local_input(self):
        self.file("검토.docx")
        self.file("보존.docx")
        docs = scan_folder(self.root)
        self.run_batch(docs)
        source = OpenDocument("검토.pptx", "session", True, True)
        raw = self.root / "output/raw/검토.md"
        plans = {source: SavePlan(raw=WriteTarget.inspect(raw))}
        options = Options(approved=True, model=None)
        result, = convert_selected(self.root, [source], options, plans=plans)
        self.assertTrue(result.report.ok)
        history = load_history(self.root, docs)
        self.assertEqual([d.path.name for d in history.records], ["보존.docx"])
        self.assertEqual(history.total, 1)

    def test_current_raw_and_final_pair_is_not_a_legacy_conversion_of_a_namesake(self):
        self.file("검토.docx")
        self.file("output/raw/검토.md")
        self.file("output/검토.md")
        self.assertFalse(load_history(self.root, scan_folder(self.root)).records)

    def test_clear_selected_and_folder_preserve_files_and_other_folders(self):
        self.file("A/same.docx")
        self.file("B/same.docx")
        self.file("B/same.pptx")
        docs = scan_folder(self.root)
        results = self.run_batch(docs)
        self.assertEqual(len({r.target for r in results}), 3)
        snapshots = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        other = self.root / "A"
        other_docs = scan_folder(other)
        list(convert_selected(other, other_docs, Options(approved=True, model=None)))
        self.assertEqual(clear_history(self.root, docs[:1]), 1)
        view = load_history(self.root, docs)
        self.assertEqual(set(view.records), set(docs[1:]))
        self.assertEqual(clear_history(self.root), 2)
        self.assertFalse(load_history(self.root, docs).records)
        self.assertTrue(load_history(other, other_docs).records[other_docs[0]].unchanged)
        self.assertEqual({p: p.read_bytes() for p in snapshots}, snapshots)
        self.assertFalse(self.run_batch(docs[:1])[0].skipped)

    def test_import_older_outputs_once_and_honor_clear(self):
        self.file("본사/설계.pptx")
        second = self.file("지사/설계.doc")
        saved = self.file("output/본사/설계 (2).md", b"legacy result")
        self.file("output/지사/설계.md")
        new_time = second.stat().st_mtime_ns + 60_000_000_000
        os.utime(second, ns=(new_time, new_time))
        docs = scan_folder(self.root)
        with patch.object(Path, "open", side_effect=AssertionError("read the body")):
            prior = load_history(self.root, docs)
        self.assertEqual(prior.records[docs[0]].target, saved)
        self.assertEqual([prior.records[d].state for d in docs], ["existing", "changed"])
        self.assertEqual([r.skipped for r in self.run_batch(docs)], [True, False])
        self.assertEqual(self.read.call_count, 1)
        self.assertEqual(clear_history(self.root, docs[:1]), 1)
        self.assertNotIn(docs[0], load_history(self.root, docs).records)
        self.assertEqual(saved.read_bytes(), b"legacy result")

    def test_history_rechecks_intermediate_folders_before_using_output(self):
        self.file("본사/설계/도면.v2.pptx")
        saved = self.file("output/본사/설계/도면.v2 (2).md", b"legacy result")
        docs = scan_folder(self.root)
        redirected = self.root / "output" / "본사"
        with patch("nasca_md.files.is_link", side_effect=lambda p: p == redirected):
            self.assertFalse(load_history(self.root, docs).records)
        record = load_history(self.root, docs).records[docs[0]]
        self.assertEqual(record.target, saved)
        with patch("nasca_md.files.is_link", side_effect=lambda p: p == redirected):
            self.assertEqual(load_history(self.root, docs).records[docs[0]].state, "missing")
        self.assertEqual(saved.read_bytes(), b"legacy result")

    def test_failed_verification_never_becomes_a_legacy_success(self):
        self.file()
        docs = scan_folder(self.root)

        def write_wrong_bytes(path, text, suffix):
            path.write_bytes(b"wrong contents")

        with patch("nasca_md.service.write_new", side_effect=write_wrong_bytes):
            result = self.run_batch(docs)[0]
        self.assertEqual(result.report.code, "MISMATCH")
        self.assertTrue(result.target.exists())
        self.assertEqual(load_history(self.root, docs).total, 0)
        self.assertFalse(self.run_batch(docs)[0].skipped)

    def test_failure_does_not_replace_last_success(self):
        source = self.file()
        original = self.run_batch(scan_folder(self.root))[0]
        source.write_bytes(b"revised content")
        docs = scan_folder(self.root)
        self.read.side_effect = PermissionError()
        self.assertFalse(self.run_batch(docs)[0].report.ok)
        previous = load_history(self.root, docs).records[docs[0]]
        self.assertEqual(previous.state, "changed")
        self.assertEqual(previous.target, original.target)

    def test_history_unavailable_preserves_verified_markdown_with_warning(self):
        self.file()
        self.local.write_text("existing file", encoding="utf-8")
        result = self.run_batch(scan_folder(self.root))[0]
        self.assertTrue(result.report.ok)
        self.assertIn(HISTORY_WARNING, result.report.warnings)
        self.assertEqual(result.target.read_text(encoding="utf-8"), converted().markdown)
        self.assertEqual(self.local.read_text(encoding="utf-8"), "existing file")
