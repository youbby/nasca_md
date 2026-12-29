"""Explicit folder selections, serial Office jobs and non-overwriting outputs."""

from __future__ import annotations

import itertools
import os
import stat
from collections.abc import Callable, Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from .history import (
    HISTORY_WARNING,
    Previous,
    begin_tracking,
    load_history,
    output_name,
    remember,
)
from .history import is_link as _link
from .model import FOLDER_FORMATS, Report, Result, Stop
from .service import TIMEOUT, analyze, save_markdown


@dataclass(frozen=True)
class Document:
    path: Path
    size: int
    modified: int
    identity: int


@dataclass(frozen=True)
class Options:
    approved: bool = False
    layout_ocr: bool = False
    language: str = "ko"
    timeout: int = TIMEOUT
    reconvert: frozenset[Document] = frozenset()


@dataclass
class Outcome:
    document: Document
    report: Report
    target: Path | None = None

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
    """Iterative walk. Read metadata only, never follow directory links or our output tree."""
    folder = folder.absolute()
    pending = [folder]
    docs = []
    while pending:
        if stop is not None and stop.is_set():
            raise Stop("CANCELLED", "폴더 검색을 중지했습니다.")
        current = pending.pop()
        try:
            with os.scandir(current) as entries:
                for entry in entries:
                    if stop is not None and stop.is_set():
                        raise Stop("CANCELLED", "폴더 검색을 중지했습니다.")
                    if current == folder and entry.name.casefold() == "output":
                        continue
                    path = Path(entry.path)
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            if not _link(path):
                                pending.append(path)
                        elif (doc := _document(path)) is not None:
                            docs.append(doc)
                    except OSError:
                        if on_skip:
                            on_skip()
        except OSError:
            if current == folder:
                raise
            if on_skip:
                on_skip()
    return sorted(docs, key=lambda doc: (str(doc.path).casefold(), str(doc.path)))


def _directory(parent: Path, name: str) -> Path:
    folder = parent / name
    if _link(folder):
        raise Stop("OUTPUT_LINK", "출력 폴더가 연결된 경로입니다. 일반 폴더를 사용하세요.")
    if folder.exists() and not folder.is_dir():
        raise Stop("OUTPUT_DIR", "출력 폴더 위치에 같은 이름의 파일이 있습니다.")
    folder.mkdir(exist_ok=True)
    return folder


def _destination(folder: Path, relative: Path) -> Path:
    output = _directory(folder, "output")
    for name in relative.parent.parts:
        output = _directory(output, name)
    return output


def _input_path(doc: Document, folder: Path) -> Path:
    if not doc.path.is_relative_to(folder):
        raise Stop("OUTSIDE", "입력 폴더 밖의 문서는 처리할 수 없습니다.")
    relative = doc.path.relative_to(folder)
    if not relative.parts or ".." in relative.parts or relative.parts[0].casefold() == "output":
        raise Stop("OUTSIDE", "입력 폴더의 원본 파일을 선택하세요.")
    source = folder
    for name in relative.parent.parts:
        source = source / name
        if _link(source):
            raise Stop("CHANGED", "입력 폴더 경로가 변경되었습니다. 새로고침하세요.")
    try:
        current = _document(doc.path)
    except FileNotFoundError:
        current = None
    if current != doc:
        raise Stop("CHANGED", "목록을 불러온 후 파일이 변경되었거나 사라졌습니다. 새로고침하세요.")
    return relative


def _save_unique(result: Result, folder: Path, stem: str) -> tuple[Report, Path | None, int]:
    for number in itertools.count(1):
        target = folder / output_name(stem, number)
        if target.exists() or target.is_symlink():
            continue
        report = save_markdown(result, target)
        if report.stage == "write" and report.code == "EXISTS":
            continue  # another writer created the name just before exclusive open
        return report, target if report.ok or report.stage == "verify" else None, number


def _convert(
    doc: Document, folder: Path, options: Options, progress: Callable[[str], None], previous: Previous | None,
) -> Outcome:
    relative = _input_path(doc, folder)
    if previous and previous.unchanged and doc not in options.reconvert:
        return Outcome.skip(doc, previous.target)
    output = _destination(folder, relative)
    begin_tracking(folder)
    use_ocr = options.layout_ocr and FOLDER_FORMATS[doc.path.suffix.lower()] == "PowerPoint"
    progress("변환 중")
    result = analyze(
        doc.path, mode="convert", approved=options.approved, timeout=options.timeout,
        layout_output=output if use_ocr else None, language=options.language,
    )
    if not result.report.ok:
        return Outcome(doc, result.report)
    progress("저장 확인 중")
    # Ensure the selected snapshot still matches after a long Office job.
    _input_path(doc, folder)
    report, target, number = _save_unique(result, _destination(folder, relative), doc.path.stem)
    if report.ok and not remember(folder, doc, number):
        report.warn(HISTORY_WARNING)
    return Outcome(doc, report, target)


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
    seen = set()
    chosen = tuple(selected)
    # Consult verified history again at the start of a job. A result may have
    # been saved by another job since the selection was displayed.
    prior = load_history(folder, list(chosen), discover=False)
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
            outcome = _convert(doc, folder, options, progress, prior.records.get(doc))
        except Exception as exc:  # noqa: BLE001 - isolate a failed document and hide native messages
            report = Report("convert")
            report.fail(exc)
            outcome = Outcome(doc, report)
        yield outcome
