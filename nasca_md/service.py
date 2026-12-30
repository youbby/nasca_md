"""Shared GUI and CLI worker isolation, result handling and diagnostics."""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from dataclasses import asdict
from pathlib import Path
from uuid import uuid4

from .files import WriteTarget, check_output, matches_utf8, write_new
from .model import OpenDocument, Report, Result, Stop

ROOT = Path(__file__).resolve().parents[1]
TIMEOUT = 120


@contextmanager
def _layout_workspace(output: Path | None):
    """The parent owns the scratch directory, including on worker timeout."""
    if output is None:
        yield None, None
        return
    try:
        scratch = tempfile.TemporaryDirectory(prefix=".slide-", dir=output.absolute())
    except OSError as exc:
        # The final Markdown path can be usable even if a deeper PNG path is not.
        yield None, exc
        return
    try:
        yield scratch.name, None
    finally:
        try:
            scratch.cleanup()
        except OSError:
            raise Stop("OCR_CLEANUP", "임시 OCR 폴더를 삭제할 수 없습니다. 저장 위치를 확인하세요.") from None


def _request_worker(request: dict, timeout: int) -> dict:
    # Pass paths and document text through pipes, never process arguments.
    proc = subprocess.run(
        [sys.executable, str(ROOT / "run.py"), "--worker"],
        cwd=ROOT,
        check=False,
        input=json.dumps(request).encode("utf-8"),
        capture_output=True,
        timeout=timeout,
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    if proc.returncode:
        raise Stop("WORKER", "작업 프로세스가 종료되었습니다. Python 및 Office 환경을 확인하세요.")
    return json.loads(proc.stdout)


def list_open_documents(timeout: int = 20) -> tuple[list[OpenDocument], list[str]]:
    try:
        payload = _request_worker({"mode": "list_open"}, timeout)
        return [OpenDocument(**doc) for doc in payload["documents"]], payload["warnings"]
    except subprocess.TimeoutExpired:
        raise Stop("TIMEOUT", "Office 응답이 지연됩니다. 알림 창을 확인한 뒤 새로고침하세요.") from None
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError):
        raise Stop("WORKER", "열린 문서를 확인하지 못했습니다. Python과 Office 환경을 확인하세요.") from None


def analyze(
    path: Path | OpenDocument,
    *,
    mode: str = "probe",
    approved: bool = False,
    formulas: bool = False,
    language: str = "ko",
    timeout: int = TIMEOUT,
    layout_output: Path | None = None,
) -> Result:
    request = {
        "path": asdict(path) if isinstance(path, OpenDocument) else str(path.absolute()),
        "mode": mode,
        "approved": approved,
        "formulas": formulas,
        "language": language,
    }
    report = Report(mode, stage="start")
    try:
        suffix = (path.path if isinstance(path, OpenDocument) else path).suffix.lower()
        if layout_output is not None and (
            mode != "convert" or not approved or suffix not in {".ppt", ".pptx"}
        ):
            raise Stop("INVALID_LAYOUT", "슬라이드 배치 OCR은 승인된 PPT, PPTX 변환에만 사용할 수 있습니다.")
        with _layout_workspace(layout_output) as (tmp, scratch_error):
            request["layout_dir"] = tmp
            payload = _request_worker(request, timeout)
        result = Result(Report(**payload["report"]), payload["markdown"], payload["plain"])
        if scratch_error is not None:
            result.report.skip_layout_ocr("임시 폴더 준비", scratch_error)
        if mode == "probe" or not result.report.ok:
            return Result(result.report)
        return result
    except subprocess.TimeoutExpired:
        report.stage = "worker"
        report.fail(
            Stop("TIMEOUT", "제한 시간을 넘겼습니다. 남은 Office 창과 로그인 또는 권한 안내를 확인하세요.")
        )
    except (OSError, ValueError, KeyError, TypeError, subprocess.SubprocessError, Stop) as exc:
        report.fail(exc)
    return Result(report)


@contextmanager
def _write_markdown(target: Path | WriteTarget, text: str):
    """Verify replacements alongside the destination before publishing them."""
    if isinstance(target, Path):
        target = WriteTarget(target)
    if target.version is None:
        write_new(target.path, text, ".md")
        yield target.path
        return
    check_output(target.path, ".md", allow_existing=True)
    target.check()
    staged = target.path.with_name(f".{uuid4().hex}.md")
    write_new(staged, text, ".md")
    try:
        yield staged
        target.check()
        staged.replace(target.path)
    except Exception:
        try:
            staged.unlink(missing_ok=True)
        except OSError:
            raise Stop("PARTIAL", "덮어쓰기를 중단했습니다. 저장 폴더의 임시 MD 파일을 확인하세요.") from None
        raise


def save_markdown(result: Result, target: Path | WriteTarget) -> Report:
    report = Report(**result.report.public())
    if not report.ok:
        return report
    report.mode = "convert"
    report.stage = "write"
    try:
        if not result.markdown or result.report.mode not in ("preview", "convert"):
            raise Stop("NO_PREVIEW", "승인된 미리보기 또는 변환 결과만 저장할 수 있습니다.")
        with _write_markdown(target, result.markdown) as path:
            report.advance("verify")
            if not matches_utf8(path, result.markdown):
                raise Stop("MISMATCH", "다시 읽은 파일이 생성한 Markdown과 일치하지 않습니다.")
        report.succeed("UTF-8 저장 후 다시 읽어 Markdown 내용이 일치함을 확인했습니다.")
    except (OSError, ValueError, Stop) as exc:
        report.fail(exc)
        if isinstance(target, WriteTarget) and target.version is not None:
            report.warn("기존 파일을 교체하지 않았습니다. 저장 위치와 파일 상태를 확인하세요.")
        elif report.stage == "verify":
            report.warn(
                "쓰기는 완료됐습니다. 생성한 파일은 그대로 두었습니다. 저장 위치와 사내 정책을 확인하세요."
            )
    return report


def report_json(report: Report) -> str:
    return json.dumps(report.public(), ensure_ascii=False, indent=2) + "\n"


def save_report(report: Report, path: Path) -> None:
    write_new(path, report_json(report), ".json")
