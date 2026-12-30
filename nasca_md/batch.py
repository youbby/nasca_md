"""Selected files and open documents, serial Office jobs and verified Markdown outputs."""

from __future__ import annotations

import stat
from collections.abc import Callable, Iterator, Mapping, Sequence
from contextlib import nullcontext
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from threading import Event

from . import files
from .history import (
    HISTORY_WARNING,
    Previous,
    begin_tracking,
    load_history,
    release_output,
    remember,
)
from .local_llm import LocalModel
from .md_jobs import SavePlan, markdown_digest, organize_saved, save_raw
from .md_view import read_source
from .model import FOLDER_FORMATS, Document, OpenDocument, Report, Source, Stop
from .model_location import default_model
from .service import TIMEOUT, analyze


@dataclass(frozen=True)
class Options:
    approved: bool = False
    layout_ocr: bool = False
    language: str = "ko"
    timeout: int = TIMEOUT
    reconvert: frozenset[Source] = frozenset()
    model: str | None = field(default_factory=default_model)


@dataclass
class Outcome:
    document: Source
    report: Report
    target: Path | None = None
    raw: Path | None = None

    @property
    def skipped(self) -> bool:
        return self.report.code == "SKIPPED"

    @classmethod
    def skip(cls, doc: Source, target: Path | None = None) -> Outcome:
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


@dataclass(frozen=True)
class _Pending:
    """Only file metadata and a digest cross the boundary between the two passes."""

    document: Source
    report: Report
    raw: Path
    number: int
    digest: bytes
    final: files.WriteTarget | None


def _prepare_raw(
    doc: Source, folder: Path, options: Options, previous: Previous | None, progress: Callable[[str], None],
    plan: SavePlan | None,
) -> _Pending | Outcome:
    relative = doc.path if isinstance(doc, OpenDocument) else _input_path(doc, folder)
    output = folder / "output"
    final = plan.final if plan else None
    if previous and previous.unchanged and doc not in options.reconvert:
        if previous.complete(options.model is not None):
            return Outcome.skip(doc, previous.target)
        # An unfinished earlier job needs no Office session.
        raw = previous.raw
        if raw is None:
            raise Stop("CHANGED", "변환 원문을 다시 확인하고 목록을 새로고침하세요.")
        progress("원문 재사용")
        report = Report("convert", format=doc.path.suffix[1:].lower(), stage="verify")
        try:
            digest = markdown_digest(read_source(raw, output))
        except (OSError, ValueError, Stop) as exc:
            report.fail(exc)
            return Outcome(doc, report, raw, raw)
        report.succeed("저장된 변환 원문을 다시 확인했습니다.")
        return _Pending(doc, report, raw, previous.number, digest, final)

    if plan and not plan.raw:
        raise Stop("CHANGED", "재사용할 원문의 이력이 변경됐습니다. 목록을 새로고침하세요.")
    raw = files.output_path(output, relative, raw=True)
    files.ensure_parent(output, raw)
    if isinstance(doc, Document):
        begin_tracking(folder)
    use_ocr = options.layout_ocr and FOLDER_FORMATS[doc.path.suffix.lower()] == "PowerPoint"
    progress("변환 중")
    result = analyze(
        doc if isinstance(doc, OpenDocument) else doc.path,
        mode="convert", approved=options.approved, timeout=options.timeout,
        layout_output=raw.parent if use_ocr else None, language=options.language,
    )
    if not result.report.ok:
        return Outcome(doc, result.report)
    progress("원문 저장 중")
    if isinstance(doc, Document):
        _input_path(doc, folder)
    report, raw, number = save_raw(result, output, relative, plan.raw if plan else None)
    if not report.ok:
        return Outcome(doc, report, raw)
    recorded = remember(folder, doc, number, raw=raw) if isinstance(doc, Document) else release_output(folder, raw)
    if not recorded:
        report.warn(HISTORY_WARNING)
    report.message = "변환 원문을 output\\raw에 저장하고 확인했습니다."
    if options.model is None:
        return Outcome(doc, report, raw, raw)
    return _Pending(doc, report, raw, number, markdown_digest(result.markdown), final)


def _finish(
    job: _Pending, folder: Path, model: LocalModel, progress: Callable[[str], None],
) -> Outcome:
    doc = job.document
    output = folder / "output"
    target = files.output_path(output, doc.relative_to(folder))
    recheck = partial(_input_path, doc, folder) if isinstance(doc, Document) else None
    report, target, final_number = organize_saved(
        job.raw, model, report=job.report, output=output, target=target, number=job.number,
        progress=progress, recheck=recheck, expected_digest=job.digest, choice=job.final,
    )
    if report.ok:
        recorded = (
            remember(folder, doc, job.number, final_number, raw=job.raw, target=target)
            if isinstance(doc, Document) else release_output(folder, target)
        )
        if not recorded:
            report.warn(HISTORY_WARNING)
    else:
        report.warn("변환 원문은 유지했습니다. MD 뷰어에서 원문을 열어 정리를 다시 시도할 수 있습니다.")
    return Outcome(doc, report, target or job.raw, job.raw)


def convert_selected(
    folder: Path,
    selected: Sequence[Source],
    options: Options,
    *,
    stop: Event | None = None,
    plans: Mapping[Source, SavePlan] | None = None,
    on_progress: Callable[[Source, str], None] | None = None,
    on_step: Callable[[str, int, int], None] | None = None,
) -> Iterator[Outcome]:
    """Finish every Office worker before creating a model. Emit one result per attempted file."""
    if not options.approved:
        raise Stop("APPROVAL_REQUIRED", "선택한 문서의 추출 및 저장 허용 여부를 확인하세요.")
    if not 1 <= options.timeout <= 3600:
        raise Stop("TIMEOUT_RANGE", "시간 제한은 1~3600초로 설정하세요.")
    folder = folder.absolute()
    unique = {}
    for doc in selected:
        unique.setdefault(doc.key if isinstance(doc, OpenDocument) else doc.path, doc)
    chosen = list(unique.values())
    local = [doc for doc in chosen if isinstance(doc, Document)]
    records = load_history(folder, local, discover=False).records if local else {}
    jobs: list[_Pending | Outcome] = []

    def stopped():
        return stop is not None and stop.is_set()

    def status(doc, message):
        if on_progress:
            on_progress(doc, message)

    # Pass 1. Save and verify each raw Markdown before starting the next Office worker.
    for index, doc in enumerate(chosen, 1):
        if stopped():
            break
        if on_step:
            on_step("1단계 원문 변환" if options.model else "원문 변환", index, len(chosen))
        try:
            item = _prepare_raw(
                doc, folder, options, records.get(doc), partial(status, doc), plans[doc] if plans else None,
            )
        except Exception as exc:  # noqa: BLE001 - isolate a failed document and hide native messages
            report = Report("convert")
            report.fail(exc)
            item = Outcome(doc, report)
        if isinstance(item, _Pending):
            status(doc, "정리 대기")
        elif options.model is None:
            yield item
            continue
        else:
            status(doc, "건너뜀" if item.skipped else "변환 실패")
        jobs.append(item)

    # Pass 2. No Office calls below this point, including retries and mixed selections.
    count = sum(isinstance(job, _Pending) for job in jobs)
    client = LocalModel(options.model, stop) if count and not stopped() else nullcontext()
    with client as model:
        position = 0
        for job in jobs:
            if isinstance(job, Outcome):
                yield job
                continue
            if model is None or stopped():
                job.report.message = "원문 확인을 마쳤습니다. 정리는 다음 실행에서 이어갈 수 있습니다."
                yield Outcome(job.document, job.report, job.raw, job.raw)
                continue
            position += 1
            if on_step:
                on_step("2단계 Qwen 정리", position, count)
            try:
                result = _finish(job, folder, model, partial(status, job.document))
            except Exception as exc:  # noqa: BLE001 - keep the verified raw file for retry
                report = Report(**job.report.public())
                report.stage = "organize"
                report.fail(exc)
                result = Outcome(job.document, report, job.raw, job.raw)
            yield result
