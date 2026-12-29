import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, PropertyMock, patch

from nasca_md.markdown import Builder
from nasca_md.model import Report, Stop
from nasca_md.office import _check_document, _session
from nasca_md.readers import _sheet_rows, _visible_areas, _word_grid, read_word


class VendorError(Exception):
    def __init__(self, number):
        self.hresult = 0x80020009
        self.excepinfo = (0, None, "sensitive vendor message", None, 0, number)
        super().__init__("private")


class OfficeTests(unittest.TestCase):
    def setUp(self):
        self.doc = Mock(ReadOnly=True, Permission=SimpleNamespace(Enabled=False))
        self.app = Mock(Visible=False, AutomationSecurity=2, Version="16.0")
        self.app.ProtectedViewWindows.Count = 0
        self.app.Documents.Count = 0
        self.app.Documents.Open.return_value = self.doc
        self.dispatch = Mock(return_value=self.app)
        self.report = Report("probe", stage="start")
        self.out = Builder(self.report, False)

    def execute(self):
        _session(Path("test.docx"), self.out, False, self.dispatch)

    def test_merged_word_columns_keep_right_hand_cells_aligned(self):
        rows = {
            1: {1: (200, "merged"), 2: (100, "C"), 3: (100, "D")},
            2: {2: (100, "c"), 3: (100, "d")},
            3: {1: (100, "1"), 2: (100.05, "2"), 3: (100, "3"), 4: (100, "4")},
        }
        self.assertEqual(
            _word_grid(rows), [["merged", "", "C", "D"], ["", "", "c", "d"], ["1", "2", "3", "4"]]
        )

    def test_inconsistent_word_columns_still_use_all_boundaries(self):
        rows = {
            1: {1: (200, "a"), 2: (100, "b")},
            2: {1: (100, "c"), 2: (200, "d")},
        }
        self.assertEqual(_word_grid(rows), [["a", "", "b"], ["c", "d", ""]])

    def test_read_only_and_close(self):
        def check_open(**kwargs):
            self.assertTrue(kwargs["ReadOnly"])
            self.assertFalse(kwargs["Visible"])
            self.assertFalse(kwargs["AddToRecentFiles"])
            self.assertEqual(self.app.AutomationSecurity, 3)
            return self.doc

        self.app.Documents.Open.side_effect = check_open
        with patch("nasca_md.office.read_word", side_effect=lambda doc, out: out.text("read")):
            self.execute()
        self.assertEqual(self.app.AutomationSecurity, 2)
        self.doc.Close.assert_called_once_with(False)
        self.app.Quit.assert_called_once()
        self.assertEqual(self.report.office_irm, "not_enabled")

    def test_honors_busy_office(self):
        self.app.Visible = True
        with self.assertRaises(Stop) as raised:
            self.execute()
        self.assertEqual(raised.exception.code, "BUSY")
        self.app.Documents.Open.assert_not_called()
        self.app.Quit.assert_not_called()
        self.assertEqual(self.app.AutomationSecurity, 2)

    def test_normal_security_restored_on_failure(self):
        self.app.Documents.Open.side_effect = PermissionError
        with self.assertRaises(PermissionError):
            self.execute()
        self.assertEqual(self.app.AutomationSecurity, 2)
        self.assertEqual(self.report.stage, "open")
        self.app.Quit.assert_called_once()
        self.doc.Close.assert_not_called()

    def test_unexpected_write_access(self):
        self.doc.ReadOnly = False
        with patch("nasca_md.office.read_word") as reader, self.assertRaises(Stop) as raised:
            self.execute()
        self.assertEqual(raised.exception.code, "NOT_READ_ONLY")
        reader.assert_not_called()
        self.doc.Close.assert_called_once_with(False)

    def test_restricted_irm(self):
        self.doc.Permission.Enabled = True
        with patch("nasca_md.office.read_word") as reader, self.assertRaises(Stop) as raised:
            self.execute()
        self.assertEqual(raised.exception.code, "IRM_RESTRICTED")
        reader.assert_not_called()
        self.doc.Close.assert_called_once_with(False)

    def test_explicit_irm_denial_is_not_unavailable(self):
        type(self.doc).Permission = PropertyMock(side_effect=VendorError(0x80070005))
        with patch("nasca_md.office.read_word") as reader, self.assertRaises(VendorError) as raised:
            self.execute()
        reader.assert_not_called()
        self.report.fail(raised.exception)
        self.assertEqual(self.report.stage, "check")
        self.assertEqual(self.report.code, "ACCESS_DENIED")
        self.assertIn("0x80070005", self.report.hresult)
        self.assertNotIn("sensitive", str(self.report))

    def test_irm_provider_unavailable_is_not_an_authorization(self):
        type(self.doc).Permission = PropertyMock(side_effect=VendorError(0x80004005))
        _check_document(self.doc, self.app, self.report)
        self.assertEqual(self.report.office_irm, "unavailable")
        self.assertTrue(self.report.warnings)

    def test_protected_view(self):
        self.app.ProtectedViewWindows.Count = 1
        with self.assertRaises(Stop) as raised:
            _check_document(self.doc, self.app, self.report)
        self.assertEqual(raised.exception.code, "PROTECTED_VIEW")

    def test_error_on_empty_content(self):
        with patch("nasca_md.office.read_word"), self.assertRaises(Stop) as raised:
            self.execute()
        self.assertEqual(raised.exception.code, "NO_TEXT")
        self.assertEqual(self.report.stage, "read")
        self.doc.Close.assert_called_once_with(False)
        self.app.Quit.assert_called_once()

    def test_failure_during_read_still_cleans_up(self):
        with (
            patch("nasca_md.office.read_word", side_effect=PermissionError),
            self.assertRaises(PermissionError),
        ):
            self.execute()
        self.assertEqual(self.report.stage, "read")
        self.doc.Close.assert_called_once_with(False)
        self.app.Quit.assert_called_once()

    def test_never_quits_other_documents(self):
        def user_opened_document(doc, out):
            self.app.Documents.Count = 2
            out.text("read")

        with patch("nasca_md.office.read_word", side_effect=user_opened_document):
            self.execute()
        self.doc.Close.assert_called_once_with(False)
        self.app.Quit.assert_not_called()
        self.assertTrue(self.report.warnings)

    def test_revisions_are_not_exported(self):
        self.doc.Revisions.Count = 1
        with self.assertRaises(Stop) as raised:
            read_word(self.doc, self.out)
        self.assertEqual(raised.exception.code, "REVISIONS")

    def test_localized_document_title_and_heading(self):
        title = Mock(OutlineLevel=10)
        title.Style.NameLocal = "제목"
        title.Range.Text, title.Range.Start = "표지 제목\r", 0
        heading = Mock(OutlineLevel=1)
        heading.Range.Text, heading.Range.Start = "첫 장\r", 6
        self.doc.Styles.return_value.NameLocal = "제목"
        self.doc.Revisions.Count = 0
        self.doc.InlineShapes.Count = self.doc.Shapes.Count = 0
        self.doc.Tables = []
        paragraphs = Mock(Count=2)
        paragraphs.__iter__ = Mock(return_value=iter([title, heading]))
        self.doc.Paragraphs = paragraphs
        out = Builder(self.report, True)
        read_word(self.doc, out)
        self.assertEqual(out.render()[0], "# 표지 제목\n\n## 첫 장\n")


class ExcelTests(unittest.TestCase):
    def test_single_cell_does_not_expand(self):
        used = Mock()
        used.EntireRow.Hidden = False
        used.EntireColumn.Hidden = False
        self.assertEqual(list(_visible_areas(used, 1)), [used])
        used.EntireColumn.Hidden = True
        self.assertEqual(list(_visible_areas(used, 1)), [])
        used.SpecialCells.assert_not_called()

    def test_protected_formula_and_formatted_value(self):
        cell = Mock(Text="0012", HasFormula=True)
        type(cell).Formula = PropertyMock(side_effect=AssertionError("must not be read"))
        used = Mock(Row=1, Column=1, Cells=[cell])
        used.EntireRow.Hidden = used.EntireColumn.Hidden = False
        used.Rows.Count = used.Columns.Count = 1
        sheet = Mock(UsedRange=used, ProtectContents=True)
        out = Builder(Report("preview"), True)
        self.assertEqual(_sheet_rows(sheet, out, True), [["0012"]])
        self.assertTrue(out.report.warnings)

    def test_sparse_visible_areas_keep_order(self):
        area1 = Mock(Row=4, Column=5, Cells=[Mock(Text="a"), Mock(Text="b")])
        area2 = Mock(Row=4, Column=7, Cells=[Mock(Text="c"), Mock(Text="d")])
        area1.Columns.Count = area2.Columns.Count = 1
        sheet = Mock()
        sheet.UsedRange.Rows.Count = 2
        sheet.UsedRange.Columns.Count = 3
        sheet.UsedRange.SpecialCells.return_value.Areas = [area2, area1]
        out = Builder(Report("probe"), False)
        self.assertEqual(_sheet_rows(sheet, out, False), [["a", "c"], ["b", "d"]])
        self.assertEqual(out.report.counts["hidden_cells"], 2)
