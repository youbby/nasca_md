"""Running Office sessions are always owned by the user."""

import json
import subprocess
import sys
import unittest
from dataclasses import asdict
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import Mock, patch

from nasca_md import open_office, service, worker
from nasca_md.model import OpenDocument, Stop


class ComError(Exception):
    def __init__(self, number):
        self.hresult = number
        super().__init__("private Office location")


def collection(*items):
    return SimpleNamespace(Count=len(items), Item=lambda index: items[index - 1], Open=Mock())


def document(name="검토.docx", *, window=10, saved=True, read_only=False, folder="cloud"):
    return SimpleNamespace(
        Name=name, FullName=f"https://{folder}/{name}?secret-token", Saved=saved, ReadOnly=read_only,
        Windows=collection(SimpleNamespace(Hwnd=window, Visible=True)),
        Permission=SimpleNamespace(Enabled=False), Close=Mock(), Save=Mock(), Activate=Mock(),
    )


def application(engine, *docs):
    app = SimpleNamespace(
        Name=f"Microsoft {engine}", Visible=True, Version="16.0", ProtectedViewWindows=collection(),
        AutomationSecurity=2, Quit=Mock(), Documents=collection(), Presentations=collection(),
    )
    setattr(app, "Documents" if engine == "Word" else "Presentations", collection(*docs))
    return app


class OpenOfficeTests(unittest.TestCase):
    def setUp(self):
        self.word = document()
        self.ppt = document("일정.PPT", read_only=True)
        self.apps = {
            "Word.Application": application("Word", self.word),
            "PowerPoint.Application": application("PowerPoint", self.ppt),
        }
        self.rot = Mock()
        self.rot.EnumRunning.return_value = []
        self.com = SimpleNamespace(
            CoInitialize=Mock(), CoUninitialize=Mock(), com_error=ComError, CreateBindCtx=Mock(),
            MKSYS_FILEMONIKER=2, IID_IDispatch=object(), GetRunningObjectTable=Mock(return_value=self.rot),
        )
        self.client = SimpleNamespace(
            GetActiveObject=Mock(side_effect=self.apps.__getitem__), Dispatch=Mock(side_effect=lambda obj: obj),
            DispatchEx=Mock(),
        )
        self.enterContext(patch.dict(sys.modules, {"pythoncom": self.com, "win32com.client": self.client}))
        self.word_reader = self.enterContext(patch("nasca_md.office.read_word", side_effect=self.read))
        self.ppt_reader = self.enterContext(patch("nasca_md.office.read_powerpoint", side_effect=self.read))

    @staticmethod
    def read(doc, builder, *_):
        builder.text("테스트 본문")

    def tearDown(self):
        self.assertEqual(self.com.CoInitialize.call_count, self.com.CoUninitialize.call_count)
        self.client.DispatchEx.assert_not_called()
        for app in self.apps.values():
            app.Quit.assert_not_called()
            self.assertEqual(app.AutomationSecurity, 2)
            app.Documents.Open.assert_not_called()
            app.Presentations.Open.assert_not_called()
        for doc in (self.word, self.ppt):
            doc.Activate.assert_not_called()
            doc.Close.assert_not_called()
            doc.Save.assert_not_called()

    def test_list_metadata_without_cloud_location_or_body(self):
        word = self.apps["Word.Application"]
        hidden = document("숨김.docx")
        hidden.Windows.Item(1).Visible = False
        word.Documents = collection(
            self.word, document("문서1"), document("~$잠금.docx"), document("제외.docm"), hidden,
        )
        docs, warnings = open_office.list_open_documents()
        self.assertFalse(warnings)
        self.assertEqual([d.name for d in docs], ["검토.docx", "일정.PPT"])
        self.assertFalse(docs[0].read_only)
        self.assertTrue(docs[1].read_only)
        self.assertNotIn("secret-token", json.dumps([asdict(doc) for doc in docs]))
        self.assertNotIn("cloud", repr(docs))
        self.word_reader.assert_not_called()
        self.ppt_reader.assert_not_called()

    def test_extra_word_process_uses_registered_objects_once_and_keeps_selection(self):
        primary = self.apps["Word.Application"]
        other = document(window=11, folder="second")
        second = application("Word", other)
        monikers = [Mock() for _ in range(3)]
        self.rot.EnumRunning.return_value = monikers
        for moniker, app in zip(monikers, (primary, second, second)):
            moniker.IsSystemMoniker.return_value = 2
            moniker.GetDisplayName.return_value = "reference.docx"
            moniker.QueryInterface.return_value = SimpleNamespace(Application=app)
        self.rot.GetObject.side_effect = lambda moniker: moniker
        docs, _ = open_office.list_open_documents()
        self.assertEqual(len(docs), 3)
        self.assertNotEqual(docs[0], docs[1])
        result = worker.process(docs[1], "convert", True, False, "ko")
        self.assertTrue(result.report.ok)
        self.assertIs(self.word_reader.call_args.args[0], other)
        self.ppt_reader.assert_not_called()
        other.Close.assert_not_called()
        second.Quit.assert_not_called()
        for moniker in monikers:
            moniker.BindToObject.assert_not_called()

    def test_selection_survives_reordering_and_includes_current_unsaved_text(self):
        self.word.Saved = False
        app = self.apps["Word.Application"]
        other = document("추가.docx", window=23)
        app.Documents = collection(self.word, other)
        ref = open_office.list_open_documents()[0][0]
        app.Documents = collection(other, self.word)
        app.ActiveDocument = other
        result = worker.process(ref, "convert", True, False, "ko")
        self.assertTrue(result.report.ok)
        self.assertEqual(result.markdown, "테스트 본문\n")
        self.assertIn("저장하지 않은", result.report.warnings[0])
        self.assertIs(self.word_reader.call_args.args[0], self.word)
        self.assertIs(app.ActiveDocument, other)
        self.assertFalse(self.word.Saved)
        self.assertNotIn("secret-token", service.report_json(result.report))

    def test_registered_presentation_without_an_active_application(self):
        self.client.GetActiveObject.side_effect = ComError(0x800401E3)
        moniker = Mock()
        moniker.IsSystemMoniker.return_value = 2
        moniker.GetDisplayName.return_value = "presentation.PPT"
        self.rot.EnumRunning.return_value = [moniker]
        self.rot.GetObject.return_value.QueryInterface.return_value = SimpleNamespace(
            Application=self.apps["PowerPoint.Application"],
        )
        docs, warnings = open_office.list_open_documents()
        self.assertEqual([d.name for d in docs], ["일정.PPT"])
        self.assertFalse(warnings)
        self.assertTrue(worker.process(docs[0], "probe", False, False, "ko").report.ok)
        moniker.BindToObject.assert_not_called()

    def test_presentation_reported_by_multiple_proxies_appears_only_once(self):
        self.ppt.FullName = r"D:\기준\일정.PPT"
        namesake = document("일정.PPT", folder="other", read_only=True)
        registered = application("PowerPoint", self.ppt, namesake)
        direct, alias = Mock(), Mock()
        direct.IsSystemMoniker.return_value = alias.IsSystemMoniker.return_value = 2
        direct.GetDisplayName.return_value = self.ppt.FullName
        alias.GetDisplayName.return_value = "alias.ppt"
        self.rot.EnumRunning.return_value = [direct, alias]
        self.rot.GetObject.return_value.QueryInterface.return_value = SimpleNamespace(Application=registered)
        docs, warnings = open_office.list_open_documents()
        self.assertFalse(warnings)
        self.assertEqual([doc.name for doc in docs], ["검토.docx", "일정.PPT", "일정.PPT"])
        self.assertNotEqual(docs[1].key, docs[2].key)
        self.rot.GetObject.assert_called_once_with(alias)

    def test_closed_or_replaced_window_never_reads_another_document(self):
        ref = open_office.list_open_documents()[0][0]
        for docs in (
            collection(), collection(document(window=12)), collection(document(folder="replacement")),
            collection(document(saved=False)), collection(document(read_only=True)),
        ):
            self.apps["Word.Application"].Documents = docs
            result = worker.process(ref, "convert", True, False, "ko")
            self.assertEqual(result.report.code, "CHANGED")
            self.assertFalse(result.markdown)
        self.word_reader.assert_not_called()

    def test_probe_retains_no_content_and_conversion_requires_approval(self):
        ref = open_office.list_open_documents()[0][1]
        denied = worker.process(ref, "convert", False, False, "ko")
        self.assertEqual(denied.report.code, "APPROVAL_REQUIRED")
        self.ppt_reader.assert_not_called()
        result = worker.process(ref, "probe", False, False, "ko")
        self.assertTrue(result.report.ok)
        self.assertGreater(result.report.counts["characters"], 0)
        self.assertEqual((result.markdown, result.plain), ("", ""))
        self.assertIs(self.ppt_reader.call_args.args[0], self.ppt)
        self.assertIsNone(self.ppt_reader.call_args.args[2])

    def test_changed_during_read_discards_text(self):
        ref = open_office.list_open_documents()[0][0]

        def edit(doc, builder):
            builder.text("partial")
            doc.Saved = False

        self.word_reader.side_effect = edit
        result = worker.process(ref, "convert", True, False, "ko")
        self.assertEqual(result.report.code, "CHANGED")
        self.assertFalse(result.markdown)

    def test_protected_view_and_irm_are_respected(self):
        word = self.apps["Word.Application"]
        ref = open_office.list_open_documents()[0][0]
        word.ProtectedViewWindows = collection(object())
        docs, warnings = open_office.list_open_documents()
        self.assertEqual([d.name for d in docs], ["일정.PPT"])
        self.assertIn("보호된 보기", warnings[0])
        self.assertFalse(worker.process(ref, "convert", True, False, "ko").report.ok)
        word.ProtectedViewWindows = collection()
        self.word.Permission.Enabled = True
        self.assertEqual(worker.process(ref, "convert", True, False, "ko").report.code, "IRM_RESTRICTED")
        self.word_reader.assert_not_called()

    def test_no_running_apps_and_connection_failure(self):
        self.client.GetActiveObject.side_effect = ComError(0x800401E3)
        self.assertEqual(open_office.list_open_documents(), ([], []))
        self.client.GetActiveObject.side_effect = [ComError(0x80070005), self.apps["PowerPoint.Application"]]
        docs, warnings = open_office.list_open_documents()
        self.assertEqual(len(docs), 1)
        self.assertIn("Word", warnings[0])
        self.assertNotIn("private", warnings[0])

    def test_list_and_read_worker_messages_keep_locations_out_of_pipes_and_argv(self):
        def call(argv, **options):
            self.assertEqual(argv[-1], "--worker")
            self.assertNotIn("검토", str(argv))
            input_data = options["input"]
            output = BytesIO()
            with (
                patch("sys.stdin", SimpleNamespace(buffer=BytesIO(input_data), isatty=lambda: False)),
                patch("sys.stdout", SimpleNamespace(buffer=output, isatty=lambda: False)),
            ):
                worker.main()
            self.assertNotIn(b"secret-token", input_data + output.getvalue())
            return SimpleNamespace(returncode=0, stdout=output.getvalue())

        with patch("subprocess.run", side_effect=call):
            sources, _ = service.list_open_documents()
            read = service.analyze(sources[0], mode="convert", approved=True)
            self.assertTrue(read.report.ok)
            self.assertIn("본문", read.markdown)
        with patch("subprocess.run", side_effect=subprocess.TimeoutExpired("worker", 1)):
            with self.assertRaises(Stop) as exc:
                service.list_open_documents()
            self.assertEqual(exc.exception.code, "TIMEOUT")
            self.assertEqual(service.analyze(sources[0]).report.code, "TIMEOUT")

    def test_unsafe_names_and_unsupported_types(self):
        for name in ("../검토.docx", r"..\검토.docx", "A.docx?secret", "C:검토.docx", "표.xlsx", "x.html", "~$x.ppt"):
            with self.subTest(name=name), self.assertRaises(ValueError):
                OpenDocument(name, "key", False, True)
