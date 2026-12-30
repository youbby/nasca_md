"""Non-sensitive environment and per-operation diagnostics."""

from __future__ import annotations

import importlib.metadata
import platform
import sys
import sysconfig

from .model import OFFICE, STAGES, Report

COUNTS = {
    "characters": "본문 글자",
    "headings": "제목",
    "paragraphs": "문단",
    "tables": "표",
    "nested_tables": "표 안의 표",
    "cells": "표 칸",
    "sheets": "시트",
    "formulas": "수식",
    "slides": "슬라이드",
    "split_slides": "좌우 분할",
    "layout_ocr": "배치 OCR",
    "layout_fallback": "배치 OCR 중단",
    "ocr_splits": "OCR 확인 분할",
    "llm_chunks": "LLM 처리 구간",
    "llm_changes": "구조 정리",
    "page_numbers_removed": "제거한 페이지 번호",
    "repeats_removed": "제거한 반복 표기",
    "shapes": "도형",
    "lines": "인식 줄",
    "hidden_cells": "제외한 숨김 셀",
    "hidden_sheets": "제외한 시트",
    "hidden_slides": "제외한 슬라이드",
    "other_shapes": "기타 도형",
}


def _registered(name: str) -> bool:
    if sys.platform != "win32":
        return False
    import winreg

    try:
        with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, name + r".Application\CLSID") as key:
            return bool(winreg.QueryValue(key, None))
    except OSError:
        return False


def doctor() -> dict:
    try:
        import pythoncom  # noqa: F401
        import win32com.client  # noqa: F401

        version = importlib.metadata.version("pywin32")
    except (ImportError, OSError, importlib.metadata.PackageNotFoundError):
        version = None
    try:
        from .ocr import languages

        available = languages()
    except (ImportError, OSError, RuntimeError):
        available = []
    try:
        llama = importlib.metadata.version("cyllama")
    except importlib.metadata.PackageNotFoundError:
        llama = None
    return {
        "os": platform.system(),
        "python": platform.python_version(),
        "abi": sysconfig.get_config_var("SOABI") or (
            f"cp{sys.version_info.major}{sys.version_info.minor}-{sysconfig.get_platform().replace('-', '_')}"
        ),
        "cyllama": llama,
        "pywin32": version,
        "registered": {name: _registered(name) for name in dict.fromkeys(OFFICE.values())},
        "ocr_languages": available,
    }


def environment_text(info: dict) -> str:
    rows = [
        f"{info['os']}   ·   Python {info['python']} ({info['abi']})   ·   pywin32 {info['pywin32'] or '확인 불가'}",
        "    ".join(f"{name} {'등록됨' if ok else '미확인'}" for name, ok in info["registered"].items()),
        "Windows OCR 언어   " + (", ".join(info["ocr_languages"]) or "미설치 또는 확인 불가"),
        f"cyllama   {info['cyllama'] or '확인 불가'}   ·   Qwen3 실행은 ‘모델 확인’에서 시험하세요.",
    ]
    if not info["pywin32"]:
        rows.append("Office 변환에는 run.py를 실행하는 Python에 requirements.txt의 pywin32가 필요합니다.")
    if not info["ocr_languages"]:
        rows.append("OCR에는 Python 3.11 이상, requirements.txt의 winrt 패키지와 Windows OCR 언어 팩이 필요합니다.")
    if not info["cyllama"]:
        rows.append("로컬 정리에는 requirements.txt의 cyllama와 Qwen3 GGUF 파일이 필요합니다.")
    rows.append("설치 정보만 확인했습니다. 문서를 열거나 변환 권한을 확인하지 않습니다.")
    return "\n".join(rows)


def summary(report: Report) -> str:
    state = "성공" if report.ok else f"중단 · {report.code}"
    if report.code == "SKIPPED":
        state = "건너뜀"
    header = " · ".join(filter(None, (report.engine, report.version, state)))
    rows = [header, report.message]
    if report.counts:
        rows += ["", "    ".join(f"{COUNTS[k]} {report.counts[k]:,}" for k in COUNTS if k in report.counts)]
    if report.completed:
        rows += ["", "완료    " + " → ".join(STAGES[k] for k in report.completed)]
    if not report.ok:
        rows.append("중단    " + STAGES[report.stage])
    if report.hresult:
        rows.append("오류 코드    " + " / ".join(report.hresult))
    for warning in report.warnings:
        rows.extend(("", "참고    " + warning))
    return "\n".join(rows)
