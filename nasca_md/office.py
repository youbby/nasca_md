"""Desktop Office automation in a dedicated, short-lived Python worker."""

from __future__ import annotations

from contextlib import contextmanager
from pathlib import Path

from .markdown import Builder
from .model import OFFICE, Report, Stop, error_numbers
from .powerpoint import read_powerpoint
from .readers import read_excel, read_word

COLLECTION = {"Word": "Documents", "Excel": "Workbooks", "PowerPoint": "Presentations"}


@contextmanager
def _disable_macros(app):
    previous = app.AutomationSecurity
    try:
        app.AutomationSecurity = 3  # msoAutomationSecurityForceDisable
        if app.AutomationSecurity != 3:
            raise Stop("SECURITY", "매크로 차단 설정을 확인할 수 없어 중단했습니다.")
        yield
    finally:
        app.AutomationSecurity = previous


def _open(collection, engine: str, path: Path):
    if engine == "Word":
        return collection.Open(
            FileName=str(path),
            ConfirmConversions=False,
            ReadOnly=True,
            AddToRecentFiles=False,
            Visible=False,
            NoEncodingDialog=True,
        )
    if engine == "Excel":
        return collection.Open(
            Filename=str(path),
            UpdateLinks=0,
            ReadOnly=True,
            IgnoreReadOnlyRecommended=True,
            Notify=False,
            AddToMru=False,
        )
    # Presentations.Open(FileName, ReadOnly, Untitled, WithWindow)
    return collection.Open(str(path), -1, 0, 0)


def _check_document(doc, app, report: Report, *, user_opened: bool = False) -> None:
    if app.ProtectedViewWindows.Count or doc is None:
        raise Stop(
            "PROTECTED_VIEW", "문서를 일반 읽기 전용으로 열 수 없습니다. 보호된 보기는 해제하지 않습니다."
        )
    if not user_opened and not doc.ReadOnly:
        raise Stop("NOT_READ_ONLY", "읽기 전용 상태가 아니므로 중단했습니다.")

    # This optional Office IRM provider is distinct from NASCA. Some installations
    # return E_FAIL retrieving the provider even for freshly created blank files.
    try:
        permission = doc.Permission
    except Exception as exc:
        numbers = set(error_numbers(exc))
        if 0x80004005 not in numbers or not numbers <= {0x80020009, 0x80004005}:
            raise
        report.office_irm = "unavailable"
        report.warn(
            "Office IRM 정보를 조회할 수 없습니다(0x80004005). 사내 허용 여부는 별도 확인이 필요합니다."
        )
    else:
        if permission.Enabled:
            report.office_irm = "restricted"
            raise Stop("IRM_RESTRICTED", "Office 권한 제한이 설정된 문서는 처리하지 않습니다.")
        report.office_irm = "not_enabled"


def _read_content(doc, builder: Builder, engine: str, formulas=False, layout_dir=None, language="ko"):
    report = builder.report
    report.advance("read")
    if engine == "Word":
        read_word(doc, builder)
    elif engine == "Excel":
        read_excel(doc, builder, formulas)
    else:
        read_powerpoint(doc, builder, layout_dir, language)
    if not report.counts.get("characters"):
        raise Stop(
            "NO_TEXT",
            "표시되는 본문이 없습니다. 빈 문서, 이미지 전용 문서 또는 접근 제한 여부를 확인하세요.",
        )


def _idle(app, collection) -> bool:
    return not app.Visible and not collection.Count and not app.ProtectedViewWindows.Count


def _session(path: Path, builder: Builder, formulas: bool, dispatch, layout_dir=None, language="ko") -> None:
    report = builder.report
    engine = OFFICE[path.suffix.lower()]
    report.advance("connect")
    app = dispatch(engine + ".Application")
    collection = getattr(app, COLLECTION[engine])
    # PowerPoint can share a running process even when using DispatchEx.
    if not _idle(app, collection):
        raise Stop(
            "BUSY", "다른 Office 창이나 문서가 열려 있습니다. 해당 앱의 작업을 마친 후 다시 시도하세요."
        )

    doc = None
    read_complete = False
    cleanup_error = None
    try:
        report.version = str(app.Version)
        report.advance("open")
        with _disable_macros(app):
            doc = _open(collection, engine, path)
        report.advance("check")
        _check_document(doc, app, report)
        _read_content(doc, builder, engine, formulas, layout_dir, language)
        read_complete = True
        report.advance("close")
    finally:
        if doc is not None:
            try:
                if engine == "PowerPoint":
                    doc.Close()
                else:
                    doc.Close(False)  # wdDoNotSaveChanges / SaveChanges=False
            except Exception as exc:  # noqa: BLE001 - still release an idle Office instance
                cleanup_error = exc
            doc = None
        try:
            if _idle(app, collection):
                app.Quit()
            else:
                report.warn("다른 창 또는 대화상자가 있어 Office 앱을 종료하지 않았습니다.")
        except Exception as exc:  # noqa: BLE001 - preserve the original COM failure
            cleanup_error = cleanup_error or exc
        if cleanup_error is not None:
            report.warn("Office 정리를 완료하지 못했습니다. 남은 창을 확인하세요.")
            if read_complete:
                raise cleanup_error


def read_office(path: Path, builder: Builder, formulas: bool, *, layout_dir=None, language="ko") -> None:
    import pythoncom
    from win32com.client import DispatchEx

    pythoncom.CoInitialize()
    try:
        _session(path, builder, formulas, DispatchEx, layout_dir, language)
    finally:
        pythoncom.CoUninitialize()
