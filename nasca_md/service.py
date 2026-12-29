"""Shared GUI/CLI process isolation and exclusive, explicit output handling."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .model import Report, Result, Stop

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


def analyze(
    path: Path,
    *,
    mode: str = "probe",
    approved: bool = False,
    formulas: bool = False,
    language: str = "ko",
    timeout: int = TIMEOUT,
    layout_output: Path | None = None,
) -> Result:
    request = {
        "path": str(path.absolute()),
        "mode": mode,
        "approved": approved,
        "formulas": formulas,
        "language": language,
    }
    # Pass paths and document text through pipes, never process arguments.
    report = Report(mode, stage="start")
    try:
        if layout_output is not None and (
            mode != "convert" or not approved or path.suffix.lower() not in {".ppt", ".pptx"}
        ):
            raise Stop("INVALID_LAYOUT", "슬라이드 배치 OCR은 승인된 PPT, PPTX 변환에만 사용할 수 있습니다.")
        with _layout_workspace(layout_output) as (tmp, scratch_error):
            request["layout_dir"] = tmp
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
        payload = json.loads(proc.stdout)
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


def check_output(path: Path, suffix: str) -> None:
    is_reserved = getattr(os.path, "isreserved", lambda _: False)
    if path.suffix.lower() != suffix or ":" in path.name or is_reserved(path):
        raise Stop("OUTPUT_TYPE", f"{suffix} 확장자의 일반 파일명을 지정하세요.")
    if not path.parent.is_dir():
        raise Stop("OUTPUT_DIR", "저장할 폴더가 없습니다. 기존 폴더를 선택하세요.")
    if path.exists() or path.is_symlink():
        raise FileExistsError


def write_new(path: Path, text: str, suffix: str) -> None:
    check_output(path, suffix)
    data = text.encode("utf-8")
    # No temporary plaintext copy, no overwrite even if another writer won the race.
    handle = path.open("xb")
    try:
        with handle:
            if handle.write(data) != len(data):
                raise OSError("short write")
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            raise Stop(
                "PARTIAL", "저장하지 못했습니다. 대상 경로에 불완전한 파일이 남아 있는지 확인하세요."
            ) from None
        raise


def save_markdown(result: Result, target: Path) -> Report:
    report = Report(**result.report.public())
    if not report.ok:
        return report
    report.mode = "convert"
    report.stage = "write"
    try:
        if not result.markdown or result.report.mode not in ("preview", "convert"):
            raise Stop("NO_PREVIEW", "승인된 미리보기 또는 변환 결과만 저장할 수 있습니다.")
        write_new(target, result.markdown, ".md")
        report.advance("verify")
        expected = result.markdown.encode("utf-8")
        with target.open("rb") as handle:
            if handle.read(len(expected) + 1) != expected:
                raise Stop("MISMATCH", "다시 읽은 파일이 생성한 Markdown과 일치하지 않습니다.")
        report.succeed("UTF-8 저장 후 다시 읽어 Markdown 내용이 일치함을 확인했습니다.")
    except (OSError, ValueError, Stop) as exc:
        report.fail(exc)
        if report.stage == "verify":
            report.warn(
                "쓰기는 완료됐습니다. 생성한 파일은 그대로 두었습니다. 저장 위치와 사내 정책을 확인하세요."
            )
    return report


def report_json(report: Report) -> str:
    return json.dumps(report.public(), ensure_ascii=False, indent=2) + "\n"


def save_report(report: Report, path: Path) -> None:
    write_new(path, report_json(report), ".json")
