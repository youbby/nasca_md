"""Desktop UI and local diagnostics, conversion and Markdown organization commands."""

from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from .diagnostics import doctor, environment_text, summary
from .files import check_output, ensure_parent
from .local_llm import LocalModel, probe_model
from .md_jobs import organize_saved, save_single
from .model import Report, Stop
from .model_location import default_model, installed_models, select_model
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
    models = commands.add_parser("models", help="오프라인 생성 모델 확인")
    choice = models.add_mutually_exclusive_group()
    choice.add_argument("--select", type=Path, metavar="GGUF", help="Qwen3 GGUF 파일 위치를 이 계정에 기억")
    choice.add_argument("--test", metavar="GGUF", nargs="?", const="", help="Qwen3로 내장 시험 문장 정리")
    clean = commands.add_parser("organize", help="기존 Markdown 파일을 로컬 모델로 정리")
    clean.add_argument("input", type=Path, help="output/raw 안의 변환 원문 또는 승인된 .md 파일")
    clean.add_argument("--model", help="로컬 모델 파일명 (생략하면 저장된 선택 사용)")
    clean.add_argument("--approved", action="store_true", help="로컬 모델 처리와 저장이 승인된 경우 지정")
    clean.add_argument("--timeout", type=int, default=180, help="구간별 응답 제한 시간(초)")
    clean.add_argument("--report", type=Path, help="진단 결과를 새 .json 파일로 저장")
    clean.add_argument("--json", action="store_true", help="진단 결과만 JSON으로 출력")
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
            storage = cmd.add_mutually_exclusive_group()
            storage.add_argument("-o", "--output", type=Path, help="LLM 없이 직접 저장할 새 .md 파일")
            storage.add_argument("--raw-only", action="store_true", help="output/raw에 변환 원문만 저장")
            storage.add_argument("--model", help="로컬 모델 파일명 (생략하면 저장된 선택 사용)")
            cmd.add_argument(
                "--approved", action="store_true", help="본문 추출, 선택한 로컬 처리 및 저장이 승인된 경우 지정"
            )
            cmd.add_argument("--formulas", action="store_true", help="Excel 수식도 표시")
            cmd.add_argument(
                "--layout-ocr", action="store_true",
                help="PPT 배치에 Windows OCR 사용 (출력 폴더에 슬라이드 임시 PNG 생성 및 삭제 허용)",
            )
    return p


def run(args: argparse.Namespace) -> Report:
    layout_output = None
    try:
        if not 1 <= args.timeout <= 3600:
            raise Stop("TIMEOUT_RANGE", "시간 제한은 1~3600초로 설정하세요.")
        if args.command == "organize":
            if not args.approved:
                raise Stop("APPROVAL_REQUIRED", "정리와 저장이 허용된 문서에만 --approved를 지정하세요.")
            with LocalModel(args.model or default_model(), timeout=args.timeout) as client:
                report, _, _ = organize_saved(args.input, client)
                return report
        if args.command == "convert":
            if not args.approved:
                raise Stop("APPROVAL_REQUIRED", "본문 추출과 저장이 허용된 문서에만 --approved를 지정하세요.")
            if args.output:
                check_output(args.output, ".md")
            if args.layout_ocr:
                if args.output:
                    layout_output = args.output.parent
                elif args.input.is_file() and args.input.suffix.lower() in (".ppt", ".pptx"):
                    output = args.input.absolute().parent / "output"
                    layout_output = output / "raw"
                    ensure_parent(output, layout_output / args.input.name)
                else:
                    raise Stop("INVALID_LAYOUT", "슬라이드 배치 OCR은 승인된 PPT, PPTX 파일에만 사용할 수 있습니다.")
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
        layout_output=layout_output,
    )
    if args.command == "convert" and result.report.ok:
        if args.output:
            return save_markdown(result, args.output)
        model = None if args.raw_only else args.model or default_model()
        return save_single(result, args.input, model)[0]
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
    if args.command == "models":
        try:
            if args.select:
                select_model(args.select)
                print(f"모델 위치를 기억했습니다.    {args.select.name}")
            elif args.test is not None:
                probe_model(args.test or default_model())
                print("로컬 모델의 시험 문장 정리와 응답 검증을 완료했습니다.")
            else:
                print("\n".join(installed_models()))
            return 0
        except Stop as exc:
            print(f"{exc.code}  ·  {exc}", file=sys.stderr)
            return 1
        except OSError:
            print("모델 파일과 Python 실행 권한을 확인하세요.", file=sys.stderr)
            return 1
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
