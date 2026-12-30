import gc
import sys
import tempfile
import time
import unittest
from pathlib import Path
from threading import Event
from unittest.mock import patch

from nasca_md.markdown import Builder, NestedCell, escape
from nasca_md.md_view import (
    Paragraph,
    Table,
    literal,
    output_files,
    parse,
    read_source,
    table_lines,
)
from nasca_md.model import OpenDocument, Report, Result, Stop


class OutputNavigationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "output"

    def make(self, name, content=b"# text"):
        file = self.root / name
        file.parent.mkdir(exist_ok=True, parents=True)
        file.write_bytes(content)
        return file

    def test_list_relative_directories_without_opening_contents_or_links(self):
        self.assertEqual(output_files(self.root), ([], 0))
        expected = [self.make(name) for name in ("동부/영업/비교.md", "서부/영업/비교.md", "결과.MD")]
        for name in ("a.docx", ".slide-tmp/메모.md", "확인.md.txt", "~$임시.md", "바로가기/기밀.md"):
            self.make(name)
        with (
            patch("nasca_md.files.is_link", side_effect=lambda p: p.name == "바로가기"),
            patch.object(Path, "open", side_effect=AssertionError("opened contents while browsing")),
        ):
            files, skipped = output_files(self.root)
        self.assertEqual(files, expected)
        self.assertEqual(skipped, 0)

    def test_cancelled_navigation_discards_partial_results(self):
        cancel = Event()
        self.make("파일.md")
        self.make("하위/문서.md")

        def cancel_on_subfolder(path):
            if path.name == "하위":
                cancel.set()
            return False

        with patch("nasca_md.files.is_link", side_effect=cancel_on_subfolder):
            self.assertEqual(output_files(self.root, cancel), ([], 0))
        self.assertTrue(cancel.is_set())

    def test_utf8_read_only_and_recheck_navigation_root(self):
        data = b"\xef\xbb\xbf" + "# 제목\r\n\r\n정상 본문".encode()
        file = self.make("부서/공유.md", data)
        self.assertEqual(read_source(file, self.root), "# 제목\n\n정상 본문")
        self.assertEqual(file.read_bytes(), data)
        with patch("nasca_md.files.is_link", side_effect=lambda p: p.name == "부서"), self.assertRaises(Stop):
            read_source(file, self.root)
        outside = self.base / "외부.md"
        outside.write_text("# 외부", encoding="utf-8")
        self.assertEqual(read_source(outside), "# 외부")
        for path in (outside, self.root / ".." / "외부.md"):
            with self.assertRaises(Stop):
                read_source(path, self.root)

    def test_invalid_missing_or_large_file(self):
        for file, code in [
            (self.make("empty.md", b" "), "EMPTY"),
            (self.make("binary.md", b"text\x00"), "BINARY"),
            (self.make("wrong.txt"), "NOT_MARKDOWN"),
            (self.root / "missing.md", "NOT_FOUND"),
        ]:
            with self.subTest(code=code), self.assertRaises(Stop) as exc:
                read_source(file)
            self.assertEqual(exc.exception.code, code)
        with self.assertRaises(UnicodeDecodeError):
            read_source(self.make("encoding.md", b"\xff"))
        with patch("nasca_md.md_view.MAX_VIEW_BYTES", 4), self.assertRaises(Stop):
            read_source(self.make("big.md"))


class ViewerTextTests(unittest.TestCase):
    def test_paths_and_identifiers_roundtrip_as_text_and_table_cells(self):
        for value in (r"C:\data\_folder_\설계.md", r"\\서버\공유\A_01", r"A\|B", "2~8℃", "1. R&D < 5%"):
            with self.subTest(value=value):
                self.assertEqual(literal(escape(value)), value)
                table = parse("| 항목 | 값 |\n| --- | --- |\n| 위치 | " + escape(value, cell=True) + " |")[0]
                self.assertEqual(table.rows[1], [["위치"], [value]])

    def test_old_markdown_and_slide_sections(self):
        source = (
            "# 슬라이드 2 · 시험\n\n## 왼쪽\n- R&amp;D A\\_01 · 2\\~8℃\n"
            "## 오른쪽\n적용&amp;#160;기준<br>3 &lt; 4\n\n## 공통\n확인"
        )
        result = parse(source)
        self.assertEqual([b.text for b in result if b.kind == "h2"], ["왼쪽", "오른쪽", "공통"])
        self.assertEqual(literal(result[2].text), "•  R&D A_01 · 2~8℃")
        self.assertEqual(literal(result[4].text), "적용 기준\n3 < 4")

    def test_tables_with_escaped_pipes_and_breaks(self):
        md = "| 항목 | 값 |\n| :--- | ---: |\n| 기존 | A\\|B<br />다음 |\n| C | 21 |"
        self.assertEqual(
            parse(md),
            [Table([[["항목"], ["값"]], [["기존"], ["A|B\n다음"]], [["C"], ["21"]]], align=("left", "right"))],
        )
        self.assertEqual(parse("a | b\n---|---\n1 | 2")[0].rows[-1], [["1"], ["2"]])
        self.assertIsInstance(parse("A | B\n값 | 다른 값")[0], Paragraph)

    def test_nested_html_becomes_searchable_text_with_stable_columns(self):
        out = Builder(Report("preview"), True)
        part = NestedCell(["앞", [["조건", "판정"], ["2~8℃", NestedCell(["습도", [["50% 이하"]]])]], "뒤"])
        out.table([["분류", "내용", "확인"], ["R&D", part, "완료"]])
        md, _ = out.render()
        table = parse(md)[0]
        inside = table.rows[1][1]
        self.assertEqual(inside[0], "앞")
        self.assertEqual(inside[1].rows[1][1][1].rows[0][0], ["50% 이하"])
        self.assertEqual(inside[2], "뒤")
        _, lines = table_lines(table, lambda s: len(s) * 14)
        text = [s for _, line in lines for _, s, _ in line]
        self.assertEqual(text.count("50% 이하"), 1)
        self.assertLess(text.index("앞"), text.index("50% 이하"))
        self.assertLess(text.index("50% 이하"), text.index("뒤"))
        self.assertIn("R&D", text)
        self.assertEqual(lines[0][1][-1][0], lines[1][1][-1][0])
        self.assertNotIn("<table>", "".join(text))

    def test_markdown_styles_and_inert_urls(self):
        self.assertEqual(literal("**중요**와 *강조*, `A_B`"), "중요와 강조, A_B")
        with patch("socket.create_connection", side_effect=AssertionError("network")):
            self.assertEqual(literal("[문서](https://invalid.test/a)"), "문서")
            self.assertEqual(literal("![도면](file:///test.png)"), "[그림] 도면")
            self.assertEqual(literal(r"\[문서\](a)"), "[문서](a)")
            code = parse("```py\n# keep\n1 * 2\n```")[0]
            self.assertEqual(code, Paragraph("pre", "# keep\n1 * 2", language="py"))
            raw = '<table><tr><td><script>alert(1)</script></td></tr></table>'
            self.assertEqual(parse(raw), [Paragraph("pre", raw)])

    def test_over_limit_falls_back_to_source(self):
        with patch("nasca_md.md_view.MAX_VIEW_LINES", 1), self.assertRaises(Stop):
            parse("a\nb\nc")
        self.assertIsInstance(parse("<table>\n<tr><td>incomplete")[0], Paragraph)


@unittest.skipUnless(sys.platform == "win32", "Windows Tk desktop")
class ViewerTabTests(unittest.TestCase):
    dialog_wait = "nasca_md.save_dialog._NameDialog.wait_window"
    def setUp(self):
        # Each test creates a new Tcl interpreter. Collect the previous test's widgets
        # on their owning thread before starting any file workers.
        gc.collect()
        try:
            import tkinter as tk
        except ImportError:
            self.skipTest("Tk is unavailable")
        from nasca_md.gui import App

        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.root.destroy)
        self.errors = []
        self.root.report_callback_exception = lambda *exc: self.errors.append(str(exc[1]))
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        history = patch("nasca_md.history._history_dir", return_value=self.base / "history")
        history.start()
        self.addCleanup(history.stop)
        self.enterContext(patch("nasca_md.model_location._settings_file", return_value=self.base / "user/model.txt"))
        self.enterContext(patch("nasca_md.model_location.MODELS", self.base / "models"))
        (self.base / "models").mkdir()
        (self.base / "models/local.gguf").write_bytes(b"GGUF test")
        self.app = App(self.root)
        self.panel = self.app.folder_panel
        self.viewer = self.app.viewer

    def wait_idle(self):
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            self.root.update()
            if not self.panel.busy and not self.app.open_panel.busy and not self.viewer.jobs:
                break
            time.sleep(0.01)
        self.assertFalse(self.errors)
        self.assertFalse(self.panel.busy)
        self.assertFalse(self.app.open_panel.busy)
        self.assertFalse(self.viewer.jobs)

    def visit(self, folder):
        self.app.modes.select(self.panel)
        self.panel.load_folder(folder)
        self.wait_idle()
        self.app.modes.select(self.viewer)
        self.wait_idle()
        self.assertEqual(self.viewer.output, folder / "output")

    def test_running_documents_tab_probe_selection_save_and_refresh(self):
        panel = self.app.open_panel
        first = OpenDocument("검토.docx", "one", False, False)
        second = OpenDocument("발표.pptx", "two", True, True)
        listing = self.enterContext(patch("nasca_md.open_gui.list_open_documents", return_value=([first, second], [])))
        self.wait_idle()
        listing.assert_not_called()
        self.assertEqual(self.app.modes.tab(panel, "text"), "열린 문서")
        self.app.modes.select(panel)
        self.wait_idle()
        listing.assert_called_once()
        self.assertIn("미저장", panel.tree.set("0", "name"))
        self.assertIn("읽기 전용", panel.tree.set("1", "size"))
        self.assertFalse(panel.selected)
        self.assertFalse(panel.history_btn.winfo_manager())
        panel.tree.focus("0")
        panel._space()
        self.assertEqual(panel.selected, {first})
        self.assertTrue(panel.convert_btn.instate(["disabled"]))
        with patch("nasca_md.open_gui.filedialog.askdirectory", return_value=str(self.base)):
            panel.browse_btn.invoke()
        self.assertEqual(self.viewer.output, self.base / "output")
        probe = Report("probe", ok=True, counts={"characters": 82})
        with patch("nasca_md.open_gui.analyze", return_value=Result(probe)) as check:
            panel.probe_btn.invoke()
            self.assertEqual(self.app.modes.tab(self.viewer, "state"), "disabled")
            self.wait_idle()
        check.assert_called_once_with(first, mode="probe")
        self.assertFalse(self.viewer.output.exists())
        self.assertEqual(panel.tree.set("0", "stage"), "조회 성공")
        self.assertIn("82자", panel.tree.set("0", "detail"))
        panel.llm_check.invoke()
        panel.confirm.invoke()
        result = Result(Report("convert", ok=True), "# 열린 검토 문서\n")
        with patch("nasca_md.batch.analyze", return_value=result) as read:
            panel.convert_btn.invoke()
            self.wait_idle()
        read.assert_called_once()
        self.assertEqual(read.call_args.args[0], first)
        self.assertFalse(panel.approved.get())
        path = self.base / "output/raw/검토.md"
        self.assertEqual(list(self.viewer.output.rglob("*.md")), [path])
        self.assertFalse(panel.history.records)
        panel.on_view(panel._target(first))
        self.wait_idle()
        self.assertTrue(self.app._viewing())
        self.assertEqual(self.viewer.path, path)
        self.assertIn("열린 검토 문서", self.viewer.source)
        self.app.modes.select(panel)
        self.wait_idle()
        self.assertEqual(panel.selected, {first})
        panel.confirm.invoke()
        listing.return_value = ([], ["보호된 보기"])
        self.app._refresh_list()
        self.wait_idle()
        self.assertFalse(panel.selected or panel.outcomes or panel.docs or panel.approved.get())
        self.assertIn("보호된 보기", panel.status.get())
        self.assertTrue(panel.probe_btn.instate(["disabled"]))

    def test_open_document_overwrite_clears_stale_link_in_folder_tab(self):
        folder = self.panel
        opened = self.app.open_panel
        (self.base / "기준.docx").touch()
        folder.load_folder(self.base)
        self.wait_idle()
        folder.llm_check.invoke()
        folder.all_btn.invoke()
        folder.confirm.invoke()
        with patch("nasca_md.batch.analyze", return_value=Result(Report("convert", ok=True), "first\n")):
            folder.convert_btn.invoke()
            self.wait_idle()
        local = folder.docs[0]
        path = folder._target(local)
        self.assertEqual(path.read_text("utf-8"), "first\n")
        folder.on_view(path)
        self.wait_idle()
        self.assertEqual(self.viewer.path, path)
        source = OpenDocument("기준.pptx", "key", False, True)
        with patch("nasca_md.open_gui.list_open_documents", return_value=([source], [])):
            self.app._open(opened)
            self.wait_idle()
        with patch("nasca_md.open_gui.filedialog.askdirectory", return_value=str(self.base)):
            opened.browse_btn.invoke()
        opened.llm_check.invoke()
        opened.all_btn.invoke()
        opened.confirm.invoke()
        with (
            patch(self.dialog_wait, side_effect=lambda dialog: dialog.overwrite.invoke()) as question,
            patch("nasca_md.batch.analyze", return_value=Result(Report("convert", ok=True), "second\n")),
        ):
            opened.convert_btn.invoke()
            self.wait_idle()
        question.assert_called_once()
        self.assertEqual(path.read_text("utf-8"), "second\n")
        self.assertEqual(opened._target(source), path)
        self.assertIsNone(folder._target(local))
        self.assertFalse(folder.history.records)
        self.assertFalse(self.viewer.source)

    def test_follow_output_search_and_change_input_without_writing(self):
        view = self.viewer
        first = self.base / "프로젝트"
        a = first / "output/본사/영업/기준.md"
        b = first / "output/지사/영업/기준.md"
        for path in (a, b):
            path.parent.mkdir(parents=True)
        source = "# 온도\n\nR&amp;D · 2~8℃\n\n| 항목 | 기준 |\n| --- | --- |\n| 온도 | 확인 |"
        a.write_bytes(source.encode())
        b.write_bytes(b"# B")
        self.visit(first)
        self.assertEqual(set(view.paths.values()), {a, b})
        self.assertIsNone(view.path)
        view.tree.selection_set(view.nodes[a])
        self.wait_idle()
        self.assertEqual(view.path, a)
        self.assertEqual(view.title.get(), str(a.relative_to(view.output)))
        self.assertEqual(str(view.text["state"]), "disabled")
        self.assertIn("R&D · 2~8℃", view.text.get("1.0", "end"))
        view.query.set("온도")
        view.next_btn.invoke()
        start = view.text.tag_ranges("match")
        self.assertTrue(start)
        view.next_btn.invoke()
        self.assertNotEqual(start, view.text.tag_ranges("match"))
        view.prev_btn.invoke()
        self.assertEqual(start, view.text.tag_ranges("match"))
        view.plus.invoke()
        self.assertEqual(view.text.size, 12)
        view.raw_btn.invoke()
        self.assertEqual(view.text.get("1.0", "end-1c"), source)
        view.view_btn.invoke()
        view.tree.selection_set(view.nodes[b])
        self.wait_idle()
        self.assertEqual(view.path, b)
        self.assertEqual(view.text.get("1.0", "end").strip(), "B")
        self.assertEqual(a.read_bytes(), source.encode())
        second = self.base / "다른 폴더"
        second.mkdir()
        self.visit(second)
        self.assertFalse(view.paths)
        self.assertFalse(view.source)
        self.assertIsNone(view.path)
        self.assertFalse((second / "output").exists())

    def test_first_run_without_gguf_can_convert_raw_then_remember_a_model(self):
        from nasca_md.folder_gui import FolderPanel

        (self.base / "models/local.gguf").unlink()
        first = FolderPanel(self.root, self.app.info, lambda busy: None)
        self.assertFalse(first.use_llm.get())
        self.assertEqual(first.model.get(), "")
        self.assertIn("원문만", first.llm_note.cget("text"))
        with patch("nasca_md.folder_gui.filedialog.askopenfilename", return_value=""):
            first.llm_check.invoke()
        self.assertFalse(first.use_llm.get())
        model = self.base / "한 번만.gguf"
        model.write_bytes(b"GGUF test")
        with patch("nasca_md.folder_gui.filedialog.askopenfilename", return_value=str(model)):
            first.pick_btn.invoke()
        self.assertTrue(first.use_llm.get())
        first.destroy()
        again = FolderPanel(self.root, self.app.info, lambda busy: None)
        self.assertTrue(again.use_llm.get())
        self.assertEqual(again.model.get(), model.name)
        self.assertEqual(tuple(again.models.cget("values")), (model.name,))
        again.destroy()

    def test_select_gguf_once_without_copying_it_or_starting_inference(self):
        from nasca_md.model_location import default_model, model_path

        panel = self.panel
        chosen = self.base / "한글 경로" / "새 모델.gguf"
        chosen.parent.mkdir()
        chosen.write_bytes(b"GGUF test")
        panel.approved.set(True)
        with patch("nasca_md.folder_gui.filedialog.askopenfilename", return_value=str(chosen)), \
             patch("nasca_md.folder_gui.probe_model") as probe:
            panel.pick_btn.invoke()
            probe.assert_not_called()
        self.assertEqual(panel.model.get(), chosen.name)
        self.assertEqual(model_path(default_model()), chosen)
        self.assertTrue(panel.use_llm.get())
        self.assertFalse(panel.approved.get())
        self.assertEqual(list(self.base.rglob(chosen.name)), [chosen])
        with patch("nasca_md.folder_gui.filedialog.askopenfilename", return_value=""):
            panel.pick_btn.invoke()
        self.assertEqual(panel.model.get(), chosen.name)
        self.assertEqual(model_path(default_model()), chosen)
        panel.busy = True
        panel.refresh()
        self.assertIn("disabled", panel.pick_btn.state())

    def test_folder_model_selection_raw_retry_from_viewer_and_history(self):
        panel, view = self.panel, self.viewer
        self.assertTrue(panel.use_llm.get())
        self.assertIn("disabled", view.organize_btn.state())
        original = self.base / "문서" / "관리.docx"
        original.parent.mkdir()
        original.touch()
        panel.load_folder(self.base)
        self.wait_idle()
        panel.all_btn.invoke()
        panel.confirm.invoke()
        with (
            patch("nasca_md.folder_gui.installed_models", return_value=["test.gguf"]),
            patch("nasca_md.folder_gui.probe_model") as probe,
        ):
            panel.check_btn.invoke()
            self.wait_idle()
        probe.assert_called_once_with("test.gguf", panel.stop)
        self.assertIn("시험 문장 정리 성공", panel.status.get())
        self.assertEqual(panel.model.get(), "test.gguf")
        self.assertFalse(panel.approved.get())
        with (
            patch("nasca_md.folder_gui.installed_models", return_value=["other.gguf", "test.gguf"]),
            patch("nasca_md.folder_gui.probe_model", side_effect=Stop("LLM_LOAD", "CPU 확인")) as probe,
        ):
            panel.check_btn.invoke()
            self.wait_idle()
        probe.assert_called_once_with("test.gguf", panel.stop)
        self.assertIn("LLM_LOAD", panel.status.get())
        self.assertEqual(tuple(panel.models.cget("values")), ("other.gguf", "test.gguf"))
        panel.confirm.invoke()
        source = "입고 안내\n\n품번 X-101을 확인합니다.\n"
        report = Report("convert", stage="render")
        report.succeed("ok")
        with (
            patch("nasca_md.batch.analyze", return_value=Result(report, source)) as read,
            patch("nasca_md.local_llm.LocalModel.check", side_effect=Stop("LLM_MODEL", "모델 없음")),
        ):
            panel.convert_btn.invoke()
            self.wait_idle()
        read.assert_called_once()
        raw = self.base / "output/raw/문서/관리.md"
        target = self.base / "output/문서/관리.md"
        self.assertEqual(panel.tree.set("0", "stage"), "정리 실패")
        self.assertEqual(panel._target(panel.docs[0]), raw)
        self.assertFalse(target.exists())
        self.app.open_result(raw)
        self.wait_idle()
        self.assertEqual(view.path, raw)
        with (
            patch("nasca_md.gui.messagebox.askyesno", return_value=False),
            patch("nasca_md.local_llm.LocalModel.check") as check,
        ):
            view.organize_btn.invoke()
            check.assert_not_called()
        with (
            patch("nasca_md.gui.messagebox.askyesno", return_value=True),
            patch("nasca_md.local_llm.LocalModel.check"),
            patch("nasca_md.local_llm.LocalModel.classify", return_value={"1": "제목", "2": "본문"}),
            patch("nasca_md.batch.analyze", side_effect=AssertionError("Office was re-opened")),
        ):
            view.organize_btn.invoke()
            self.assertEqual(self.app.modes.tab(0, "state"), "disabled")
            self.wait_idle()
        self.assertEqual(self.app.modes.tab(0, "state"), "normal")
        self.assertEqual(view.path, target)
        self.assertEqual(set(view.paths.values()), {raw, target})
        self.assertEqual(view.source, "# " + source)
        self.assertEqual(raw.read_bytes(), source.encode())
        self.assertEqual(panel.history.records[panel.docs[0]].target, target)
        self.assertTrue(panel._unchanged(panel.docs[0]))
        self.assertEqual(panel.tree.set("0", "stage"), "정리 완료")

    def test_single_preview_saves_both_versions(self):
        app = self.app
        app.modes.select(1)
        path = self.base / "시험.docx"
        path.touch()
        app.select(path)
        app.confirm.invoke()
        report = Report("preview", stage="render")
        report.succeed("ok")
        source = "관리 지침\n\n허용 수량은 20대입니다.\n"
        app.result = Result(report, source)
        app.refresh()
        with (
            patch("nasca_md.gui.messagebox.askyesno", return_value=True),
            patch("nasca_md.local_llm.LocalModel.check"),
            patch("nasca_md.local_llm.LocalModel.classify", return_value={"1": "제목", "2": "본문"}),
        ):
            app.pair_btn.invoke()
            self.assertTrue(app.busy)
            deadline = time.monotonic() + 6
            while app.busy and time.monotonic() < deadline:
                self.root.update()
                time.sleep(0.01)
        self.assertFalse(app.busy)
        self.assertFalse(self.errors)
        self.assertTrue(app.report.ok)
        self.assertEqual(app.saved_path, self.base / "output/시험.md")
        self.assertEqual(app.saved_path.read_bytes(), ("# " + source).encode())
        self.assertEqual((self.base / "output/raw/시험.md").read_bytes(), source.encode())

    def test_folder_conflict_cancel_skip_rename_and_overwrite(self):
        panel = self.panel
        doc = self.base / "보고서.docx"
        doc.write_bytes(b"source")
        raw = self.base / "output/raw/보고서.md"
        raw.parent.mkdir(parents=True)
        raw.write_bytes(b"first")
        panel.use_llm.set(False)
        panel.load_folder(self.base)
        self.wait_idle()
        panel.all_btn.invoke()
        panel.confirm.invoke()
        read = self.enterContext(patch("nasca_md.batch.analyze", return_value=Result(Report("convert", ok=True), "새 문서")))
        with patch(self.dialog_wait, side_effect=lambda d: d.cancel()):
            panel.convert_btn.invoke()
        self.assertFalse(panel.busy)
        with patch(self.dialog_wait, side_effect=lambda d: d.skip.invoke()):
            panel.convert_btn.invoke()
            self.wait_idle()
        self.assertEqual(panel.tree.set("0", "stage"), "건너뜀")
        read.assert_not_called()
        self.assertEqual(raw.read_bytes(), b"first")
        panel.confirm.invoke()
        with patch(self.dialog_wait, side_effect=lambda d: d.rename_button.invoke()) as dialog:
            panel.convert_btn.invoke()
            self.wait_idle()
        dialog.assert_called_once()
        other = raw.with_name("보고서 (2).md")
        self.assertEqual(other.read_text("utf-8"), "새 문서")
        self.assertEqual(panel.history.records[panel.docs[0]].raw, other)
        panel.confirm.invoke()
        read.return_value = Result(Report("convert", ok=True), "다음 버전")
        with patch(self.dialog_wait, side_effect=lambda d: d.overwrite.invoke()) as dialog:
            panel.convert_btn.invoke()
            self.wait_idle()
        dialog.assert_called_once()
        self.assertEqual(raw.read_bytes(), b"first")
        self.assertEqual(other.read_text("utf-8"), "다음 버전")
        self.assertEqual(doc.read_bytes(), b"source")
        self.assertEqual(set(raw.parent.iterdir()), {raw, other})

    def test_multiple_conflicts_share_decision_and_never_erase_another_pending_output(self):
        panel = self.panel
        for name in ("A.docx", "A.pptx", "B.doc", "C.ppt"):
            (self.base / name).touch()
        output = self.base / "output/raw"
        output.mkdir(parents=True)
        for name in ("A.md", "B.md", "B (2).md"):
            (output / name).write_bytes(b"preserved")
        panel.use_llm.set(False)
        panel.load_folder(self.base)
        self.wait_idle()
        panel.all_btn.invoke()
        panel.confirm.invoke()

        def rename_all(dialog):
            dialog.apply_all.invoke()
            dialog.rename_button.invoke()

        def analyze(path, **kwargs):
            return Result(Report("convert", ok=True), path.name)

        with patch(self.dialog_wait, side_effect=rename_all) as ask, patch("nasca_md.batch.analyze", analyze):
            panel.convert_btn.invoke()
            self.wait_idle()
        ask.assert_called_once()
        self.assertEqual({p.name: p.read_text("utf-8") for p in output.iterdir()}, {
            "A.md": "preserved", "A (2).md": "A.docx", "A (3).md": "A.pptx",
            "B.md": "preserved", "B (2).md": "preserved", "B (3).md": "B.doc", "C.md": "C.ppt",
        })
        self.assertEqual(len(panel.history.records), 4)

    def test_overwriting_from_different_source_reassigns_history_and_viewer_link(self):
        panel = self.panel
        for name in ("사내.docx", "사내.pptx"):
            (self.base / name).touch()
        panel.use_llm.set(False)
        panel.load_folder(self.base)
        self.wait_idle()
        word, slides = panel.docs
        with patch(self.dialog_wait, side_effect=lambda d: d.overwrite.invoke()) as dialog, \
             patch("nasca_md.batch.analyze", side_effect=lambda p, **kw: Result(Report("convert", ok=True), p.name)):
            for doc in (word, slides):
                panel.select([doc])
                panel.confirm.invoke()
                panel.convert_btn.invoke()
                self.wait_idle()
        dialog.assert_called_once()
        self.assertIsNone(panel._target(word))
        self.assertEqual(panel.tree.set("0", "stage"), "대기")
        self.assertEqual(panel._target(slides).read_text("utf-8"), slides.path.name)
        panel.new_btn.invoke()
        self.assertEqual(panel.selected, {word})

    def test_cancel_later_conflict_discards_all_earlier_overwrite_choices(self):
        panel = self.panel
        output = self.base / "output/raw"
        output.mkdir(parents=True)
        for name in ("A", "B"):
            (self.base / f"{name}.docx").touch()
            (output / f"{name}.md").write_bytes(b"original")
        panel.use_llm.set(False)
        panel.load_folder(self.base)
        self.wait_idle()
        panel.all_btn.invoke()
        panel.confirm.invoke()
        with patch(self.dialog_wait, side_effect=lambda d: d.overwrite.invoke() if d.apply_all else d.cancel()) as ask, \
             patch("nasca_md.batch.analyze") as read:
            panel.convert_btn.invoke()
            self.wait_idle()
        self.assertEqual(ask.call_count, 2)
        read.assert_not_called()
        self.assertTrue(panel.approved.get())
        self.assertEqual([file.read_bytes() for file in output.iterdir()], [b"original", b"original"])

    def test_pair_custom_name_and_reuse_from_history(self):
        panel = self.panel
        (self.base / "기획.pptx").touch()
        output = self.base / "output"
        raw = output / "raw"
        raw.mkdir(parents=True)
        (output / "기획.md").write_bytes(b"existing")
        (raw / "기획 (2).md").write_bytes(b"other")
        panel.load_folder(self.base)
        self.wait_idle()
        panel.all_btn.invoke()
        panel.confirm.invoke()
        name = "Custom-Secret.v2"

        def rename(dialog):
            self.assertEqual(dialog.entry.get(), "기획 (3).md")
            for invalid in ["../other", r"sub\file", "NUL", "test:tag", "", "기획", "기획 (2).md"]:
                dialog.entry.delete(0, "end")
                dialog.entry.insert(0, invalid)
                dialog.rename_button.invoke()
                self.assertTrue(dialog.error.cget("text"))
            dialog.entry.delete(0, "end")
            dialog.entry.insert(0, name)
            dialog.rename_button.invoke()

        result = Result(Report("convert", ok=True), "계획서\n")
        read = self.enterContext(patch("nasca_md.batch.analyze", return_value=result))
        with patch(self.dialog_wait, side_effect=rename), \
             patch("nasca_md.local_llm.LocalModel.check", side_effect=Stop("LLM_MODEL", "모델 없음")):
            panel.convert_btn.invoke()
            self.wait_idle()
        custom = raw / (name + ".md")
        self.assertEqual(custom.read_text("utf-8"), result.markdown)
        self.assertEqual(panel.history.records[panel.docs[0]].raw, custom)
        panel.reload_btn.invoke()
        self.wait_idle()
        panel.new_btn.invoke()
        panel.confirm.invoke()
        with patch(self.dialog_wait, side_effect=AssertionError("no conflict on retry")), \
             patch("nasca_md.local_llm.LocalModel.check"), \
             patch("nasca_md.local_llm.LocalModel.classify", return_value={"1": "제목"}):
            panel.convert_btn.invoke()
            self.wait_idle()
        read.assert_called_once()
        self.assertEqual(panel.history.records[panel.docs[0]].target, output / custom.name)
        self.assertEqual((output / custom.name).read_text("utf-8"), "# 계획서\n")
        self.assertEqual((output / "기획.md").read_bytes(), b"existing")
        self.assertEqual((raw / "기획 (2).md").read_bytes(), b"other")
        self.assertNotIn(name.encode().lower(), next((self.base / "history").glob("*.sqlite3")).read_bytes().lower())

    def test_direct_save_overwrite_and_cancel(self):
        app = self.app
        doc = self.base / "test.docx"
        doc.touch()
        app.select(doc)
        app.confirm.invoke()
        app.result = Result(Report("preview", ok=True), "new")
        app.refresh()
        output = self.base / "test.md"
        output.write_bytes(b"old")
        with patch("nasca_md.gui.filedialog.asksaveasfilename", return_value=str(output)):
            with patch(self.dialog_wait, side_effect=lambda d: d.cancel()):
                app.save_btn.invoke()
            self.assertEqual(output.read_bytes(), b"old")
            with patch(self.dialog_wait, side_effect=lambda d: d.overwrite.invoke()):
                app.save_btn.invoke()
        self.assertEqual(output.read_bytes(), b"new")
        self.assertEqual(app.saved_path, output)

    def test_cancel_viewer_llm_while_classifying(self):
        view = self.viewer
        doc = self.base / "기존.md"
        doc.write_bytes("원본 한 줄".encode())
        self.app.open_result(doc, linked=False)
        self.wait_idle()
        started, resume = Event(), Event()

        def classify(rows, _):
            started.set()
            resume.wait(4)
            return dict.fromkeys(rows, "제목")

        with (
            patch("nasca_md.gui.messagebox.askyesno", return_value=True),
            patch("nasca_md.local_llm.LocalModel.check"),
            patch("nasca_md.local_llm.LocalModel.classify", side_effect=classify),
        ):
            view.organize_btn.invoke()
            self.assertTrue(started.wait(2))
            view.organize_btn.invoke()
            resume.set()
            self.wait_idle()
        self.assertEqual(view.path, doc)
        self.assertIn("CANCELLED", view.status.get())
        self.assertEqual(list(self.base.rglob("*.md")), [doc])
        self.assertNotIn("disabled", view.open_btn.state())

    def test_refresh_after_external_changes_and_invalid_file(self):
        view = self.viewer
        self.visit(self.base)
        view.output.mkdir()
        path = view.output / "현황.MD"
        path.write_bytes(b"\xff")
        view.refresh_btn.invoke()
        self.wait_idle()
        view.tree.selection_set(view.nodes[path])
        self.wait_idle()
        self.assertIn("UTF-8", view.status.get())
        self.assertIsNone(view.path)
        path.write_bytes(b"### Fixed")
        view.tree.selection_set(view.nodes[path])
        self.wait_idle()
        self.assertEqual(view.path, path)
        path.write_bytes(b"# Updated")
        view.refresh_btn.invoke()
        self.wait_idle()
        self.assertEqual(view.text.get("1.0", "end").strip(), "Updated")
        self.app.modes.select(self.panel)
        self.root.update()
        path.unlink()
        self.app.modes.select(view)
        self.wait_idle()
        self.assertFalse(view.source)
        self.assertFalse(view.paths)

    def test_slow_previous_document_cannot_replace_new_selection(self):
        view = self.viewer
        started, release, done = Event(), Event(), Event()
        first = self.base / "first.md"
        second = self.base / "second.md"

        def delayed(path, root):
            if path == first:
                started.set()
                release.wait(5)
                done.set()
                return "previous"
            return "latest"

        with patch("nasca_md.viewer.read_source", side_effect=delayed):
            try:
                view.open_file(first)
                self.assertTrue(started.wait(2))
                view.open_file(second)
                self.wait_idle()
            finally:
                release.set()
            self.assertTrue(done.wait(2))
            self.wait_idle()
        self.assertEqual(view.path, second)
        self.assertEqual(view.source, "latest")
        view.close_btn.invoke()
        self.assertFalse(view.source)
        self.assertEqual(view.text.get("1.0", "end-1c"), "")

    def test_chunked_list_respects_collapsed_folders_and_cancels_on_input_change(self):
        view = self.viewer
        view.attach(self.base / "output")
        group = view.output / "설계"
        files = [group / f"문서{i:04d}.md" for i in range(500)]
        view._show_tree((files, 0), "")
        self.assertIn("tree", view.jobs)
        self.wait_idle()
        self.assertEqual(set(view.paths.values()), set(files))
        view.tree.item(view.nodes[group], open=False)
        view._show_tree((files[:-1], 0), "")
        self.wait_idle()
        self.assertFalse(view.tree.item(view.nodes[group], "open"))
        view._show_tree((files, 0), "")
        view.attach(self.base / "다른 폴더/output")
        view.refresh()
        self.wait_idle()
        self.assertFalse(view.paths)
        self.assertFalse(view.nodes)

    def test_filter_paths_expand_and_toggle_navigation(self):
        view = self.viewer
        files = []
        for name in ("본사", "지사"):
            path = self.base / "output" / name / "교육" / "준비.md"
            path.parent.mkdir(parents=True)
            path.write_text(f"# {name}", encoding="utf-8")
            files.append(path)
        self.visit(self.base)
        view.expand_btn.invoke()
        self.assertTrue(view.tree.item(view.nodes[files[0].parent], "open"))
        view.collapse_btn.invoke()
        self.assertFalse(view.tree.item(view.nodes[files[1].parent.parent], "open"))
        view.filter_text.set("본사/교육")
        self.wait_idle()
        self.assertEqual(list(view.paths.values()), [files[0]])
        self.assertTrue(view.tree.item(view.nodes[files[0].parent], "open"))
        view.tree.selection_set(view.nodes[files[0]])
        self.wait_idle()
        view.filter_text.set("없음")
        self.wait_idle()
        self.assertFalse(view.paths)
        self.assertEqual(view.path, files[0])
        self.assertIn("본사", view.source)
        view.clear_filter.invoke()
        self.wait_idle()
        self.assertEqual(view.tree.selection(), (view.nodes[files[0]],))
        self.assertEqual(set(view.paths.values()), set(files))
        for hidden in (True, False):
            view.nav_btn.invoke()
            self.root.update()
            self.assertEqual(self.root.tk.getboolean(view.split.panecget(view.left, "hide")), hidden)
            self.assertEqual(view.path, files[0])

    def test_document_views_use_the_same_font_for_korean_latin_and_numbers(self):
        from nasca_md.theme import FONT

        def check(widget, size=11, tag=None):
            override = widget.tag_cget(tag, "font") if tag else ""
            spec = override or widget.cget("font")
            call = self.root.tk.call
            self.assertEqual(call("font", "actual", spec, "-size"), size)
            for char in "한A1℃|":
                with self.subTest(widget=widget, tag=tag, char=char, size=size):
                    self.assertEqual(
                        call("font", "actual", spec, "-family", "--", char),
                        call("font", "actual", (FONT, size), "-family", "--", char),
                    )

        view = self.viewer
        path = self.base / "점검.md"
        source = "# 출고 A1\n\n보관 온도 2~8℃\n\n`코드 A1`\n\n```\n수량 | 12\n```\n"
        path.write_bytes(source.encode())
        self.app.modes.select(view)
        view.open_file(path)
        self.wait_idle()
        for widget in (self.app.raw, self.app.md, view.text):
            check(widget)
        for tag in ("mono", "pre"):
            self.assertTrue(view.text.tag_ranges(tag))
            check(view.text, tag=tag)
        view.raw_btn.invoke()
        self.assertIn("raw", view.text.tag_names("1.0"))
        check(view.text, tag="raw")
        view.plus.invoke()
        check(view.text, 12, "raw")
        self.assertEqual(view.text.get("1.0", "end-1c"), source)
        view.html_btn.invoke()
        self.wait_idle()
        check(view.text, 12, "raw")
        view.reset_zoom.invoke()
        view.view_btn.invoke()
        check(view.text)
        self.assertEqual(path.read_bytes(), source.encode())

    def test_html_tab_code_copy_and_verified_save(self):
        view = self.viewer
        path = self.base / "output/결과.md"
        path.parent.mkdir()
        original = "# 품질 점검\n\n- [x] 완료\n\n~~보류~~ · R&D\n"
        path.write_bytes(original.encode())
        self.visit(self.base)
        self.assertIn("disabled", view.html_btn.state())
        self.assertIn("disabled", view.save_btn.state())
        view.tree.selection_set(view.nodes[path])
        self.wait_idle()
        self.assertFalse(view.html)
        self.assertIn("☑", view.text.get("1.0", "end"))
        self.assertTrue(view.text.tag_ranges("strike"))
        view.html_btn.invoke()
        self.wait_idle()
        code = view.text.get("1.0", "end-1c")
        self.assertEqual(view.mode.get(), "html")
        self.assertEqual(code, view.html)
        self.assertTrue(code.startswith("<!doctype html>"))
        self.assertIn("<del>보류</del>", code)
        self.assertIn("R&amp;D", code)
        self.assertEqual(str(view.text["state"]), "disabled")
        self.assertTrue(view.text.tag_ranges("html_tag"))
        view.query.set("markdown-body")
        view.next_btn.invoke()
        self.assertTrue(view.text.tag_ranges("match"))
        view.plus.invoke()
        self.assertEqual(view.text.get("1.0", "end-1c"), code)
        view.reset_zoom.invoke()
        self.assertEqual(view.ratio.get(), "100%")
        with patch.object(view, "clipboard_clear") as clear, patch.object(view, "clipboard_append") as append:
            view.copy_btn.invoke()
            clear.assert_called_once()
            append.assert_called_once_with(code)
        self.assertEqual(list(path.parent.iterdir()), [path])
        target = path.with_suffix(".html")
        with patch("nasca_md.viewer.filedialog.asksaveasfilename", return_value=str(target)) as ask:
            view.save_btn.invoke()
            self.assertEqual(ask.call_args.kwargs["initialdir"], str(target.parent))
            self.assertEqual(ask.call_args.kwargs["initialfile"], target.name)
            self.assertEqual(target.read_bytes(), code.encode("utf-8"))
            view.save_btn.invoke()
            self.assertEqual(ask.call_args.kwargs["initialfile"], "결과 (2).html")
            self.assertIn("다른 이름", view.status.get())
        view.raw_btn.invoke()
        self.assertEqual(view.text.get("1.0", "end-1c"), original)
        view.view_btn.invoke()
        self.assertNotIn("<del>", view.text.get("1.0", "end-1c"))
        self.assertEqual(path.read_bytes(), original.encode())
        view.close_btn.invoke()
        self.assertFalse(view.html)
        self.assertIn("disabled", view.copy_btn.state())
        view.refresh_btn.invoke()
        self.wait_idle()
        self.assertEqual(list(view.paths.values()), [path])

    def test_direct_export_from_reading_and_cancelled_dialog(self):
        view = self.viewer
        self.visit(self.base)
        src = self.base / "외부 문서.md"
        src.write_bytes("# 승인 상태\n\n현재 **대기** 중".encode())
        view.open_file(src)
        self.wait_idle()
        exported = src.with_suffix(".html")
        with patch("nasca_md.viewer.filedialog.asksaveasfilename", side_effect=["", str(exported)]):
            view.save_btn.invoke()
            self.assertFalse(exported.exists())
            self.assertFalse(view.html)
            self.app._save_html()
            self.wait_idle()
        self.assertEqual(view.mode.get(), "read")
        self.assertEqual(exported.read_bytes(), view.html.encode())
        self.assertIn("<strong>대기</strong>", view.html)
        self.assertFalse(view.paths)

    def test_slow_html_cannot_replace_or_copy_a_new_selection(self):
        view = self.viewer
        first, second = self.base / "A.md", self.base / "B.md"
        first.write_bytes(b"# A")
        second.write_bytes(b"# B")
        view.open_file(first)
        self.wait_idle()
        started, release, done = Event(), Event(), Event()

        def delayed(blocks, title):
            started.set()
            release.wait(5)
            done.set()
            return "previous"

        with (
            patch("nasca_md.viewer.render_html", side_effect=delayed),
            patch.object(view, "clipboard_clear") as clear,
            patch.object(view, "clipboard_append") as append,
        ):
            try:
                view.copy_btn.invoke()
                self.assertTrue(started.wait(2))
                self.assertIn("disabled", view.save_btn.state())
                view.open_file(second)
                self.wait_idle()
            finally:
                release.set()
            self.assertTrue(done.wait(2))
            self.wait_idle()
            clear.assert_not_called()
            append.assert_not_called()
        self.assertEqual(view.source, "# B")
        self.assertFalse(view.html)
        view.html_btn.invoke()
        self.wait_idle()
        self.assertIn("<title>B</title>", view.html)
        self.assertNotIn("previous", view.html)

    def test_dense_inline_markup_remains_complete_in_all_three_modes(self):
        view = self.viewer
        src = self.base / "긴 문단.md"
        source = "R&amp;D A_01 **수치** 2~8℃\n" * 500
        src.write_bytes(source.encode())
        view.open_file(src)
        self.wait_idle()
        expected = "R&D A_01 수치 2~8℃ " * 500
        self.assertEqual(view.text.get("1.0", "end-1c").split(), expected.split())
        view.html_btn.invoke()
        self.wait_idle()
        self.assertEqual(view.html.count("<strong>수치</strong>"), 500)
        self.assertNotIn("<br>", view.html)
        view.raw_btn.invoke()
        self.assertEqual(view.text.get("1.0", "end-1c"), source)
