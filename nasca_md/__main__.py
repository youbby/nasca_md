"""Usage: python run.py [gui | doctor | probe FILE | convert FILE -o OUT --approved]."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .diagnostics import doctor, environment_text, summary
from .files import check_output
from .model import Report, Stop
from .service import (
    TIMEOUT,
    analyze,
    report_json,
    save_markdown,
    save_report,
)


def parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description="승인된 Office 문서와 이미지의 Markdown 변환 가능성 점검")
    commands = p.add_subparsers(dest="command")
    commands.add_parser("gui", help="폴더 변환, 개별 파일 점검, MD 뷰어 탭 열기")
    env = commands.add_parser("doctor", help="설치 정보 확인")
    env.add_argument("--json", action="store_true", help="JSON으로 출력")
    for name, description in (
        ("probe", "본문 조회 점검, 내용 저장 없음"),
        ("convert", "승인된 파일을 Markdown으로 변환"),
    ):
        cmd = commands.add_parser(name, help=description)
        cmd.add_argument("input", type=Path, help="허용된 DOC, DOCX, PPT, PPTX, XLSX, PNG, JPG 파일 1개")
        cmd.add_argument("--json", action="store_true", help="진단 결과만 JSON으로 출력")
        cmd.add_argument("--report", type=Path, help="진단 결과를 새 .json 파일로 저장")
        cmd.add_argument("--timeout", type=int, default=TIMEOUT, help="대기 제한 시간(초)")
        cmd.add_argument("--lang", default="ko", help="Windows OCR 언어(기본 ko)")
        if name == "convert":
            cmd.add_argument("-o", "--output", type=Path, required=True, help="새 .md 파일")
            cmd.add_argument(
                "--approved", action="store_true", help="본문 추출 및 Markdown 저장이 승인된 경우 지정"
            )
            cmd.add_argument("--formulas", action="store_true", help="Excel 수식도 표시")
            cmd.add_argument(
                "--layout-ocr", action="store_true",
                help="PPT 배치에 Windows OCR 사용 (출력 폴더에 슬라이드 임시 PNG 생성 및 삭제 허용)",
            )
    return p


def run(args: argparse.Namespace) -> Report:
    try:
        if not 1 <= args.timeout <= 3600:
            raise Stop("TIMEOUT_RANGE", "시간 제한은 1~3600초로 설정하세요.")
        if args.command == "convert":
            if not args.approved:
                raise Stop("APPROVAL_REQUIRED", "본문 추출과 저장이 허용된 문서에만 --approved를 지정하세요.")
            check_output(args.output, ".md")
    except (OSError, ValueError, Stop) as exc:
        report = Report(args.command)
        report.fail(exc)
        return report
    result = analyze(
        args.input,
        mode=args.command,
        approved=getattr(args, "approved", False),
        formulas=getattr(args, "formulas", False),
        language=args.lang,
        timeout=args.timeout,
        layout_output=args.output.parent if getattr(args, "layout_ocr", False) else None,
    )
    if args.command == "convert" and result.report.ok:
        return save_markdown(result, args.output)
    return result.report


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    if args.command in (None, "gui"):
        try:
            from .gui import launch
        except ImportError as exc:
            if exc.name not in {"tkinter", "_tkinter"}:
                raise
            print("화면을 열려면 Tk(tkinter)가 포함된 Python이 필요합니다.", file=sys.stderr)
            return 1

        launch()
        return 0
    if args.command == "doctor":
        info = doctor()
        print(json.dumps(info, indent=2) if args.json else environment_text(info))
        return 0 if info["pywin32"] and any(info["registered"].values()) else 1
    report = run(args)
    print(report_json(report).rstrip() if args.json else summary(report))
    if args.report:
        try:
            save_report(report, args.report)
        except (OSError, Stop, ValueError):
            print("진단 JSON을 저장하지 못했습니다. 새 .json 경로와 권한을 확인하세요.", file=sys.stderr)
            return 3
    return 0 if report.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
