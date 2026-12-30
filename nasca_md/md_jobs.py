"""Verified raw and organized Markdown files for folder jobs and standalone retries."""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path
from threading import Event

from . import files
from .local_llm import LocalModel
from .md_view import read_source
from .model import Report, Result, Stop
from .organize import check_stop, organize
from .service import save_markdown


def markdown_digest(text: str) -> bytes:
    return hashlib.sha256(text.encode("utf-8")).digest()


@dataclass(frozen=True)
class SavePlan:
    """Only the outputs selected for writing. An empty plan skips this document."""

    raw: files.WriteTarget | None = None
    final: files.WriteTarget | None = None

    @property
    def paths(self) -> tuple[Path, ...]:
        return tuple(item.path for item in (self.raw, self.final) if item)


def _save_choice(result: Result, base: Path, choice: files.WriteTarget) -> tuple[Report, Path | None, int]:
    if choice.path.parent != base.parent:
        raise Stop("OUTSIDE", "파일 이름만 변경할 수 있습니다. 저장 폴더를 다시 확인하세요.")
    report = save_markdown(result, choice)
    # Keep the old sequence number for standard names. Custom names are located by path hash.
    original, number = files.split_number(choice.path)
    created = report.ok or (choice.version is None and report.stage == "verify")
    return report, choice.path if created else None, number if original == base else 1


def save_raw(
    result: Result, output: Path, relative: Path, choice: files.WriteTarget | None = None,
) -> tuple[Report, Path | None, int]:
    """Pick one sequence number free in both trees. The raw file is created first."""
    raw = files.output_path(output, relative, raw=True)
    final = files.output_path(output, relative)
    files.ensure_parent(output, raw)
    if choice:
        return _save_choice(result, raw, choice)
    number = 1
    while True:
        target, number = files.available_output(raw, number)
        if not files.crosses_link(output, final.parent):
            _, free = files.available_output(final, number)
            if free != number:
                number = free
                continue
        report = save_markdown(result, target)
        if report.stage == "write" and report.code == "EXISTS":
            number += 1
            continue
        return report, target if report.ok or report.stage == "verify" else None, number


def destination(source: Path) -> tuple[Path, Path]:
    """Keep subfolders under output/raw. Standalone MD files use a sibling output folder."""
    source = source.absolute()
    for folder in source.parents:
        if folder.name.casefold() == "raw" and folder.parent.name.casefold() == "output":
            return folder.parent, files.output_path(folder.parent, source.relative_to(folder))
    for folder in source.parents:
        if folder.name.casefold() == "output":
            return folder, files.output_path(folder, source.relative_to(folder))
    output = source.parent / "output"
    return output, output / source.name


def save_single(
    result: Result, source: Path, model: str | None, stop: Event | None = None,
    *, plan: SavePlan | None = None,
) -> tuple[Report, Path | None]:
    """Store a single preview or CLI conversion without creating folder history."""
    output = source.absolute().parent / "output"
    relative = Path(source.name)
    try:
        report, raw, number = save_raw(result, output, relative, plan.raw if plan else None)
        if not report.ok:
            return report, None
        if model is None:
            report.message = "변환 원문을 output\\raw에 저장하고 확인했습니다."
            return report, raw
        with LocalModel(model, stop) as client:
            saved, final, _ = organize_saved(
                raw, client, report=report, output=output, target=files.output_path(output, relative),
                number=number, expected_digest=markdown_digest(result.markdown), choice=plan.final if plan else None,
            )
        if not saved.ok:
            saved.warn("변환 원문은 output\\raw에 남아 있습니다. MD 뷰어에서 정리를 다시 시도하세요.")
        return saved, final if saved.ok else raw
    except (OSError, ValueError, Stop) as exc:
        report = Report("convert", stage="write")
        report.fail(exc)
        return report, None


def organize_saved(
    source: Path,
    model: LocalModel,
    *,
    report: Report | None = None,
    output: Path | None = None,
    target: Path | None = None,
    choice: files.WriteTarget | None = None,
    number: int = 1,
    progress: Callable[[str], None] | None = None,
    recheck: Callable[[], None] | None = None,
    expected_digest: bytes | None = None,
) -> tuple[Report, Path | None, int]:
    """Read the approved source again and publish only a complete validated document."""
    report = Report(**report.public()) if report else Report("convert", format="md", ok=True)
    report.stage = "organize"
    source = source.absolute()
    try:
        check_stop(model.stop)
        if recheck:
            recheck()
        if output is None or target is None:
            output, target = destination(source)
        root = output if source.is_relative_to(output) else source.parent
        text = read_source(source, root)
        if expected_digest is not None and markdown_digest(text) != expected_digest:
            raise Stop("CHANGED", "정리 대기 중 Markdown이 변경됐습니다. 원문을 다시 확인하세요.")
        if progress:
            progress("모델 확인 중")
        model.check()
        result = organize(text, model.classify, stop=model.stop, progress=progress)
        report.count("llm_chunks", result.chunks)
        report.count("llm_changes", result.changes)
        if result.pages_removed:
            report.count("page_numbers_removed", result.pages_removed)
        if result.repeats_removed:
            report.count("repeats_removed", result.repeats_removed)
        check_stop(model.stop)
        if recheck:
            recheck()
        if read_source(source, root) != text:
            raise Stop("CHANGED", "정리 중 변환 원문이 변경됐습니다. 정리본을 저장하지 않았습니다.")
        report.advance("write")
        if progress:
            progress("정리본 저장 중")
        files.ensure_parent(output, target)
        converted = Result(report, result.markdown)
        if choice:
            if choice.path == source:
                raise Stop("OUTPUT_TYPE", "정리할 원문과 다른 파일명을 선택하세요.")
            check_stop(model.stop)
            saved, path, number = _save_choice(converted, target, choice)
        else:
            while True:
                path, number = files.available_output(target, number)
                check_stop(model.stop)
                saved = save_markdown(converted, path)
                if saved.stage != "write" or saved.code != "EXISTS":
                    break
                number += 1
        if saved.ok:
            if result.pages_removed or result.repeats_removed:
                saved.message = "페이지 번호와 반복 표기를 정리하고 저장된 내용을 확인했습니다."
            elif not result.chunks:
                saved.message = "바꿀 일반 본문이 없어 기존 표와 문서 구조를 그대로 저장했습니다."
            elif not result.changes:
                saved.message = "로컬 LLM이 문서 구조를 확인했습니다. 기존 구조를 유지했습니다."
            else:
                saved.message = "로컬 LLM으로 문서 구조를 정리하고 저장된 내용을 확인했습니다."
        return saved, path if saved.ok or saved.stage == "verify" else None, number
    except UnicodeDecodeError:
        report.fail(Stop("INVALID_UTF8", "UTF-8로 저장된 Markdown 파일을 선택하세요."))
    except (ValueError, OSError, Stop) as exc:
        report.fail(exc)
    return report, None, 0
