"""Read documents that the user already opened. Never create or own an Office session."""

from __future__ import annotations

from hashlib import sha256
from pathlib import Path

from .markdown import Builder
from .model import FOLDER_FORMATS, OpenDocument, Stop, error_numbers
from .office import COLLECTION, _check_document, _read_content

# MK_E_UNAVAILABLE, REGDB_E_CLASSNOTREG, CO_E_CLASSSTRING
_NOT_RUNNING = {0x800401E3, 0x80040154, 0x800401F3}
_CHANGED = "문서가 닫혔거나 이름 또는 저장 상태가 바뀌었습니다. 새로고침 후 다시 선택하세요."


def _key(engine, full_name, window=""):
    return sha256(f"{engine}\0{window}\0{full_name}".encode()).hexdigest()


def _reference(doc, engine: str) -> OpenDocument | None:
    name = str(doc.Name)
    if FOLDER_FORMATS.get(Path(name).suffix.lower()) != engine or name.startswith("~$"):
        return None
    windows = doc.Windows
    if not windows.Count:
        return None
    window = ""
    if engine == "Word":
        # Application.Visible can reflect a different window, even in the same instance.
        for index in range(1, windows.Count + 1):
            candidate = windows.Item(index)
            if candidate.Visible:
                window = candidate.Hwnd
                break
        else:
            return None
    # A cloud FullName can contain credentials. Only a comparison key leaves this worker.
    full_name = doc.FullName
    if not full_name:
        return None
    return OpenDocument(name, _key(engine, full_name, window), bool(doc.ReadOnly), bool(doc.Saved))


def _other_apps(engine, first, known: set[str]):
    """GetActiveObject can expose just one process. Inspect running file monikers only."""
    import pythoncom
    from win32com.client import Dispatch

    seen = [first]
    extensions = tuple(ext for ext, program in FOLDER_FORMATS.items() if program == engine)
    rot = pythoncom.GetRunningObjectTable()
    context = pythoncom.CreateBindCtx(0)
    for moniker in rot.EnumRunning():
        try:
            if moniker.IsSystemMoniker() != pythoncom.MKSYS_FILEMONIKER:
                continue
            location = moniker.GetDisplayName(context, None)
            if not location.lower().endswith(extensions):
                continue
            # Avoid enumerating all presentations again for each file registered by PowerPoint.
            if engine == "PowerPoint" and _key(engine, location) in known:
                continue
            # ROT.GetObject only returns a registered instance. Never bind or open by name.
            obj = rot.GetObject(moniker).QueryInterface(pythoncom.IID_IDispatch)
            app = Dispatch(obj).Application
            if app.Name == f"Microsoft {engine}" and app not in seen:
                seen.append(app)
                yield app
        except (pythoncom.com_error, AttributeError, TypeError, OSError):
            continue  # A moniker can disappear or belong to a different application.


def _applications(engine: str, warnings: list[str], known: set[str]):
    import pythoncom
    from win32com.client import GetActiveObject

    try:
        app = GetActiveObject(engine + ".Application")
    except (pythoncom.com_error, OSError) as exc:
        if not _NOT_RUNNING.intersection(error_numbers(exc)):
            warnings.append(f"{engine}에 연결하지 못했습니다. Office 로그인과 알림 창을 확인하세요.")
            return
        app = None
    if app is not None:
        yield app
    try:
        yield from _other_apps(engine, app, known)
    except (pythoncom.com_error, OSError):
        warnings.append(f"다른 {engine} 창의 문서 목록을 확인하지 못했습니다.")


def _app_documents(app, engine: str, warnings: list[str]):
    import pythoncom

    try:
        if engine == "PowerPoint" and not app.Visible:
            return
        if app.ProtectedViewWindows.Count:
            warnings.append(f"{engine}에 보호된 보기 창이 있어 해당 앱은 제외했습니다.")
            return
        collection = getattr(app, COLLECTION[engine])
        count = collection.Count
    except (pythoncom.com_error, AttributeError, TypeError, OSError):
        warnings.append(f"{engine} 문서 목록을 확인할 수 없습니다. Office 알림 창과 권한을 확인하세요.")
        return
    for index in range(1, count + 1):
        try:
            doc = collection.Item(index)
            ref = _reference(doc, engine)
        except (pythoncom.com_error, AttributeError, TypeError, ValueError, OSError):
            warning = f"{engine}에서 상태를 확인할 수 없는 문서를 제외했습니다."
            if warning not in warnings:
                warnings.append(warning)
            continue
        if ref:
            yield ref, doc, app


def _documents(engine: str, warnings: list[str]):
    # PowerPoint can return distinct COM proxies for the same running presentation.
    seen = set()
    for app in _applications(engine, warnings, seen):
        for ref, doc, owner in _app_documents(app, engine, warnings):
            if ref.key not in seen:
                seen.add(ref.key)
                yield ref, doc, owner


def list_open_documents() -> tuple[list[OpenDocument], list[str]]:
    import pythoncom

    pythoncom.CoInitialize()
    try:
        warnings = []
        docs = [
            ref for engine in ("Word", "PowerPoint")
            for ref, _, _ in _documents(engine, warnings)
        ]
        return sorted(docs, key=lambda d: d.name.casefold()), warnings
    finally:
        pythoncom.CoUninitialize()


def _read_selected(source, builder, layout_dir, language):
    report = builder.report
    engine = FOLDER_FORMATS[source.path.suffix.lower()]
    warnings = []
    for ref, doc, app in _documents(engine, warnings):
        if ref != source:
            continue
        report.version = str(app.Version)
        report.advance("check")
        _check_document(doc, app, report, user_opened=True)
        if not source.saved:
            report.warn("Office에서 아직 저장하지 않은 변경 사항이 포함될 수 있습니다.")
        _read_content(doc, builder, engine, layout_dir=layout_dir, language=language)
        if _reference(doc, engine) != source:
            raise Stop("CHANGED", _CHANGED)
        return
    if warnings:
        raise Stop("OFFICE_UNAVAILABLE", warnings[0])
    raise Stop("CHANGED", _CHANGED)


def read_open_document(source: OpenDocument, builder: Builder, *, layout_dir=None, language="ko") -> None:
    import pythoncom

    builder.report.advance("connect")
    pythoncom.CoInitialize()
    try:
        _read_selected(source, builder, layout_dir, language)
    finally:
        pythoncom.CoUninitialize()
