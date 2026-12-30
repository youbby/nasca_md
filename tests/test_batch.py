import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import Mock, patch

from nasca_md.batch import Options, convert_selected, scan_folder
from nasca_md.model import OpenDocument, Report, Result, Stop
from nasca_md.service import analyze


def success(*args, **kwargs):
    report = Report("convert", stage="render")
    report.succeed("OK")
    return Result(report, "# 한글 결과\n")


class FolderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        local = patch("nasca_md.history._history_dir", return_value=self.root / "local")
        local.start()
        self.addCleanup(local.stop)
        self.output = self.root / "output" / "raw"
        self.options = Options(approved=True, model=None)

    def make(self, name):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(b"source")
        return path

    def test_recursive_metadata_only(self):
        valid = ["회의.DOC", "본부/일정.pptX", "팀/공정/자료.PPT", "팀/기준.Docx"]
        for name in valid + [
            "~$잠금.docx", "팀/~$임시.ppt", "output/이전.doc", "output/팀/보고/대상.pptx",
            "이전.md", "업무.docm", "test.pptm", "파일.xlsx", "문서.docx.txt",
        ]:
            self.make(name)
        (self.root / "폴더.doc").mkdir()
        with patch.object(Path, "open", side_effect=AssertionError("read file contents")):
            files = scan_folder(self.root)
        self.assertCountEqual([item.path.relative_to(self.root).as_posix() for item in files], valid)

    def test_open_sources_require_no_local_input_or_history_and_keep_distinct_namesakes(self):
        word = OpenDocument("회의.docx", "first", False, False)
        other = OpenDocument("회의.docx", "second", True, True)
        ppt = OpenDocument("자료.pptx", "third", True, True)
        with (
            patch("nasca_md.batch._input_path", side_effect=AssertionError("local file")),
            patch("nasca_md.batch.load_history", side_effect=AssertionError("local history")),
            patch("nasca_md.batch.analyze", side_effect=success) as read,
        ):
            options = Options(approved=True, layout_ocr=True, model=None)
            results = list(convert_selected(self.root, [word, ppt, other, word], options))
        self.assertEqual([c.args[0] for c in read.call_args_list], [word, ppt, other])
        self.assertEqual([c.kwargs["layout_output"] for c in read.call_args_list], [None, self.output, None])
        self.assertEqual([r.raw.name for r in results], ["회의.md", "자료.md", "회의 (2).md"])
        self.assertFalse((self.root / "local").exists())

    def test_skip_unreadable_subdirectory_and_stop_search(self):
        self.make("가능.docx")
        self.make("접근불가/문서.ppt")
        real = os.scandir

        def guarded(path):
            if Path(path).name == "접근불가":
                raise PermissionError
            return real(path)

        skipped = Mock()
        with patch("nasca_md.files.os.scandir", side_effect=guarded):
            self.assertEqual([f.path.name for f in scan_folder(self.root, on_skip=skipped)], ["가능.docx"])
        skipped.assert_called_once_with()
        stop = Event()
        stop.set()
        with self.assertRaises(Stop):
            scan_folder(self.root, stop=stop)

    def test_only_explicit_selection_preserves_tree_and_existing_files(self):
        for name in ["A/분류/보고서.doc", "B/분류/보고서.docx", "A/제외.ppt", "미선택.pptx"]:
            self.make(name)
        existing = self.make("output/raw/A/분류/보고서.md")
        selected = [d for d in scan_folder(self.root) if d.path.stem == "보고서"]
        with patch("nasca_md.batch.analyze", side_effect=success) as read:
            results = list(convert_selected(self.root, selected + selected, self.options))
        self.assertEqual([c.args[0] for c in read.call_args_list], [d.path for d in selected])
        self.assertEqual(
            [r.target.relative_to(self.output).as_posix() for r in results],
            ["A/분류/보고서 (2).md", "B/분류/보고서.md"],
        )
        self.assertTrue(all(r.report.ok and "verify" in r.report.completed for r in results))
        self.assertEqual(existing.read_bytes(), b"source")
        self.assertEqual(len(list(self.output.rglob("*.md"))), 3)
        self.assertTrue(all(r.target.read_bytes() == "# 한글 결과\n".encode() for r in results))

    def test_same_stem_and_optional_ocr_only_for_slides(self):
        for ext in ("doc", "docx", "ppt", "pptx"):
            self.make("같은 이름." + ext)
        docs = scan_folder(self.root)
        with patch("nasca_md.batch.analyze", side_effect=success) as read:
            results = list(convert_selected(self.root, docs, Options(True, layout_ocr=True, model=None)))
        self.assertEqual(len({r.target for r in results}), 4)
        for call in read.call_args_list:
            self.assertEqual(call.kwargs["layout_output"], self.output if ".ppt" in call.args[0].suffix else None)

    def test_none_selected_or_not_approved_does_nothing(self):
        self.make("비공개.pptx")
        docs = scan_folder(self.root)
        with patch("nasca_md.batch.analyze") as start:
            self.assertEqual(list(convert_selected(self.root, [], self.options)), [])
            with self.assertRaises(Stop):
                list(convert_selected(self.root, docs, Options()))
            start.assert_not_called()
        self.assertFalse(self.output.exists())

    def test_changed_missing_and_failed_files_do_not_block_the_next(self):
        for name in ["a.doc", "b.docx", "c.ppt", "d.pptx"]:
            self.make(name)
        docs = scan_folder(self.root)
        docs[0].path.write_bytes(b"new content")
        docs[1].path.unlink()
        with patch("nasca_md.batch.analyze", side_effect=[PermissionError("private"), success()]) as read:
            results = list(convert_selected(self.root, docs, self.options))
        self.assertEqual(read.call_count, 2)
        self.assertEqual([r.report.code for r in results], ["CHANGED", "CHANGED", "ACCESS_DENIED", "OK"])
        self.assertNotIn("private", results[2].report.message)
        self.assertEqual(list(self.output.glob("*")), [self.output / "d.md"])

    def test_stop_between_documents(self):
        self.make("a.doc")
        self.make("b.doc")
        stop = Event()
        with patch("nasca_md.batch.analyze", side_effect=success) as read:
            jobs = convert_selected(self.root, scan_folder(self.root), self.options, stop=stop)
            self.assertTrue(next(jobs).report.ok)
            stop.set()
            self.assertEqual(list(jobs), [])
            self.assertEqual(read.call_count, 1)

    def test_file_changed_during_conversion_is_not_saved(self):
        source = self.make("설계/문서.docx")
        docs = scan_folder(self.root)

        def edit_during_read(*args, **kwargs):
            source.write_bytes(b"replacement document")
            return success()

        with patch("nasca_md.batch.analyze", side_effect=edit_during_read):
            item = next(convert_selected(self.root, docs, self.options))
        self.assertEqual(item.report.code, "CHANGED")
        self.assertFalse(item.report.ok)
        self.assertFalse(list(self.output.rglob("*.md")))

    def test_another_writer_takes_name_between_check_and_save(self):
        from nasca_md.service import save_markdown

        self.make("공정.pptx")
        original = self.output / "공정.md"

        def compete(result, target):
            if target == original:
                target.write_text("먼저 저장된 파일", encoding="utf-8")
            return save_markdown(result, target)

        with (
            patch("nasca_md.batch.analyze", side_effect=success),
            patch("nasca_md.md_jobs.save_markdown", side_effect=compete),
        ):
            item = next(convert_selected(self.root, scan_folder(self.root), self.options))
        self.assertTrue(item.report.ok)
        self.assertEqual(original.read_text(encoding="utf-8"), "먼저 저장된 파일")
        self.assertEqual(item.target.name, "공정 (2).md")

    def test_do_not_follow_redirected_paths(self):
        self.make("원본/a.doc")
        docs = scan_folder(self.root)
        with patch("nasca_md.files.is_link", side_effect=lambda p: p.name == "원본"):
            self.assertEqual(scan_folder(self.root), [])
            with patch("nasca_md.batch.analyze") as read:
                self.assertEqual(next(convert_selected(self.root, docs, self.options)).report.code, "CHANGED")
                read.assert_not_called()
        with patch("nasca_md.files.is_link", side_effect=lambda p: p.name == "output"):
            item = next(convert_selected(self.root, docs, self.options))
            self.assertEqual(item.report.code, "OUTPUT_LINK")
        self.assertFalse(self.output.exists())

    def test_ocr_scratch_removed_on_worker_timeout(self):
        path = self.make("공정.pptx")

        def timeout(*args, **kwargs):
            scratch = Path(json.loads(kwargs["input"])["layout_dir"])
            self.assertEqual(scratch.parent, self.root)
            (scratch / "slide-1.png").touch()
            raise subprocess.TimeoutExpired("worker", 1)

        with patch("nasca_md.service.subprocess.run", side_effect=timeout) as run:
            for mode, approved in (("probe", True), ("preview", True), ("convert", False)):
                result = analyze(path, mode=mode, approved=approved, layout_output=self.root)
                self.assertEqual(result.report.code, "INVALID_LAYOUT")
            run.assert_not_called()
            result = analyze(path, mode="convert", approved=True, layout_output=self.root)
            self.assertEqual(result.report.code, "TIMEOUT")
        self.assertEqual(list(self.root.iterdir()), [path])
