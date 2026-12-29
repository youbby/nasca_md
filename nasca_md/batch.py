"""Explicit folder selections, serial Office jobs and non-overwriting outputs."""

from __future__ import annotations

import stat
from collections.abc import Callable, Iterator, Sequence
from contextlib import nullcontext
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from . import files
from .history import HISTORY_WARNING, Previous, begin_tracking, load_history, remember
from .local_llm import DEFAULT_MODEL, LocalModel
from .md_jobs import organize_saved, save_raw
from .model import FOLDER_FORMATS, Document, Report, Stop
from .service import TIMEOUT, analyze


@dataclass(frozen=True)
class Options:
    approved: bool = False
    layout_ocr: bool = False
    language: str = "ko"
    timeout: int = TIMEOUT
    reconvert: frozenset[Document] = frozenset()
    model: str | None = DEFAULT_MODEL


@dataclass
class Outcome:
    document: Document
    report: Report
    target: Path | None = None
    raw: Path | None = None

    @property
    def skipped(self) -> bool:
        return self.report.code == "SKIPPED"

    @classmethod
    def skip(cls, doc: Document, target: Path) -> Outcome:
        report = Report("convert", format=doc.path.suffix[1:].lower(), ok=True, code="SKIPPED")
        report.message = "선택한 문서를 다시 열거나 변환하지 않았습니다."
        return cls(doc, report, target)


def _document(path: Path) -> Document | None:
    if (
        path.suffix.lower() not in FOLDER_FORMATS or path.name.startswith("~$")
        or ":" in path.name
    ):
        return None
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode):
        return None
    return Document(path, info.st_size, info.st_mtime_ns, info.st_ino)


def scan_folder(
    folder: Path, *, stop: Event | None = None, on_skip: Callable[[], None] | None = None,
) -> list[Document]:
    """Read source metadata only. The top-level output folder belongs to the viewer."""
    folder = folder.absolute()
    docs = []

    def is_output(path: Path) -> bool:
        return path.parent == folder and path.name.casefold() == "output"

    for path in files.walk_files(folder, skip_directory=is_output, stop=stop, on_skip=on_skip):
        try:
            if (doc := _document(path)) is not None:
                docs.append(doc)
        except OSError:
            if on_skip:
                on_skip()
    return sorted(docs, key=lambda doc: (str(doc.path).casefold(), str(doc.path)))


def _input_path(doc: Document, folder: Path) -> Path:
    if not doc.path.is_relative_to(folder):
        raise Stop("OUTSIDE", "입력 폴더 밖의 문서는 처리할 수 없습니다.")
    relative = doc.path.relative_to(folder)
    if not relative.parts or ".." in relative.parts or relative.parts[0].casefold() == "output":
        raise Stop("OUTSIDE", "입력 폴더의 원본 파일을 선택하세요.")
    if files.crosses_link(folder, doc.path.parent):
        raise Stop("CHANGED", "입력 폴더 경로가 변경되었습니다. 새로고침하세요.")
    try:
        current = _document(doc.path)
    except FileNotFoundError:
        current = None
    if current != doc:
        raise Stop("CHANGED", "목록을 불러온 후 파일이 변경되었거나 사라졌습니다. 새로고침하세요.")
    return relative


def _convert(
    doc: Document, folder: Path, options: Options, progress: Callable[[str], None],
    previous: Previous | None, model: LocalModel | None,
) -> Outcome:
    relative = _input_path(doc, folder)
    output = folder / "output"
    if previous and previous.unchanged and doc not in options.reconvert:
        if previous.complete(model is not None):
            return Outcome.skip(doc, previous.target)
        # A verified raw file already exists. Never re-open Office just to retry the LLM.
        raw, number = previous.raw, previous.number
        report = Report("convert", format=doc.path.suffix[1:].lower(), ok=True)
        expected = None
        progress("원문 재사용")
    else:
        raw = files.output_path(output, relative, raw=True)
        files.ensure_parent(output, raw)
        begin_tracking(folder)
        use_ocr = options.layout_ocr and FOLDER_FORMATS[doc.path.suffix.lower()] == "PowerPoint"
        progress("변환 중")
        result = analyze(
            doc.path, mode="convert", approved=options.approved, timeout=options.timeout,
            layout_output=raw.parent if use_ocr else None, language=options.language,
        )
        if not result.report.ok:
            return Outcome(doc, result.report)
        progress("원문 저장 중")
        _input_path(doc, folder)
        report, raw, number = save_raw(result, output, relative)
        if not report.ok:
            return Outcome(doc, report, raw)
        if not remember(folder, doc, number):
            report.warn(HISTORY_WARNING)
        if model is None:
            report.message = "변환 원문을 output\\raw에 저장하고 확인했습니다."
            return Outcome(doc, report, raw, raw)
        expected = result.markdown

    report, target, final_number = organize_saved(
        raw, model, report=report, output=output, target=files.output_path(output, relative), number=number,
        progress=progress, recheck=lambda: _input_path(doc, folder), expected=expected,
    )
    if report.ok:
        if not remember(folder, doc, number, final_number):
            report.warn(HISTORY_WARNING)
    else:
        report.warn("변환 원문은 유지했습니다. 같은 문서를 선택하면 정리를 다시 시도할 수 있습니다.")
    return Outcome(doc, report, target or raw, raw)


def convert_selected(
    folder: Path,
    selected: Sequence[Document],
    options: Options,
    *,
    stop: Event | None = None,
    on_progress: Callable[[Document, str], None] | None = None,
) -> Iterator[Outcome]:
    """Never re-scan for more files. Each event contains only status, not conversion text."""
    if not options.approved:
        raise Stop("APPROVAL_REQUIRED", "선택한 문서의 추출 및 저장 허용 여부를 확인하세요.")
    if not 1 <= options.timeout <= 3600:
        raise Stop("TIMEOUT_RANGE", "시간 제한은 1~3600초로 설정하세요.")
    folder = folder.absolute()
    chosen = tuple(selected)
    # Consult verified history again at the start of a job. A result may have
    # been saved by another job since the selection was displayed.
    prior = load_history(folder, chosen, discover=False)
    with LocalModel(options.model, stop) if options.model is not None else nullcontext() as model:
        yield from _run(chosen, folder, options, prior.records, model, stop, on_progress)


def _run(chosen, folder, options, previous, model, stop, on_progress):
    seen = set()
    for doc in chosen:
        if stop is not None and stop.is_set():
            return
        if doc.path in seen:
            continue
        seen.add(doc.path)

        def progress(status, current=doc):
            if on_progress:
                on_progress(current, status)

        try:
            outcome = _convert(doc, folder, options, progress, previous.get(doc), model)
        except Exception as exc:  # noqa: BLE001 - isolate a failed document and hide native messages
            report = Report("convert")
            report.fail(exc)
            outcome = Outcome(doc, report)
        yield outcome
