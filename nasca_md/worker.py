"""One request per process. Only a structured result goes through the private pipe."""

from __future__ import annotations

import json
import sys
from dataclasses import asdict
from pathlib import Path

from .markdown import Builder
from .model import IMAGES, OFFICE, Report, Result, Stop


def process(path: Path, mode: str, approved: bool, formulas: bool, language: str, layout_dir=None) -> Result:
    report = Report(mode)
    try:
        ext = path.suffix.lower()
        if ext not in OFFICE and ext not in IMAGES:
            raise Stop("UNSUPPORTED", "DOC, DOCX, PPT, PPTX, XLSX, PNG, JPG, JPEG만 지원합니다.")
        report.format = ext[1:]
        report.engine = OFFICE.get(ext, "Windows OCR")
        if mode not in {"probe", "preview", "convert"}:
            raise Stop("INVALID_MODE", "지원하지 않는 실행 방식입니다.")
        if mode != "probe" and not approved:
            raise Stop("APPROVAL_REQUIRED", "본문 추출과 Markdown 저장이 승인된 파일에만 변환을 사용하세요.")
        if formulas and (ext != ".xlsx" or mode == "probe"):
            raise Stop("INVALID_FORMULAS", "수식 포함은 XLSX 미리보기 또는 변환에서만 지원합니다.")
        if layout_dir is not None and (mode != "convert" or ext not in {".ppt", ".pptx"}):
            raise Stop("INVALID_LAYOUT", "슬라이드 배치 OCR은 승인된 PPT, PPTX 변환에만 사용할 수 있습니다.")
        if not path.is_file() or path.name.startswith("~$") or ":" in path.name:
            raise Stop("INPUT", "원본 파일을 찾을 수 없거나 사용할 수 없는 파일입니다.")
        if path.resolve(strict=True).suffix.lower() != ext:
            raise Stop("INPUT", "바로가기 대신 원본 파일을 선택하세요.")
        report.advance("start")
        out = Builder(report, retain=mode != "probe")
        if ext in OFFICE:
            from .office import read_office

            if layout_dir is None:
                read_office(path, out, formulas)
            else:
                read_office(path, out, formulas, layout_dir=Path(layout_dir), language=language)
        else:
            from .ocr import read_image

            read_image(path, out, language)
        if not report.counts.get("characters"):
            raise Stop("NO_TEXT", "이미지에서 문자를 찾을 수 없습니다. 해상도와 인식 언어를 확인하세요.")
        if mode == "probe":
            report.succeed("본문 조회에 성공했습니다. 미리보기와 Markdown 파일은 만들지 않았습니다.")
            return Result(report)
        report.advance("render")
        markdown, plain = out.render()
        report.succeed("Markdown을 생성했습니다. 아직 저장하지 않았습니다.")
        return Result(report, markdown, plain if mode == "preview" else "")
    except Exception as exc:  # noqa: BLE001 - never expose vendor error text or paths
        report.fail(exc)
        return Result(report)


def main() -> None:
    if not sys.stdin or not sys.stdout or sys.stdin.isatty() or sys.stdout.isatty():
        raise SystemExit("내부 작업 모듈입니다. run.py를 실행하세요.")
    request = json.loads(sys.stdin.buffer.read())
    request["path"] = Path(request["path"])
    result = process(**request)
    sys.stdout.buffer.write(json.dumps(asdict(result), ensure_ascii=False).encode("utf-8"))


if __name__ == "__main__":
    main()
