"""Document identity and content-free diagnostic records used throughout the app."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any

FOLDER_FORMATS = {".doc": "Word", ".docx": "Word", ".ppt": "PowerPoint", ".pptx": "PowerPoint"}
OFFICE = {**FOLDER_FORMATS, ".xlsx": "Excel"}
IMAGES = {".png", ".jpg", ".jpeg"}
STAGES = {
    "validate": "입력 확인",
    "start": "실행 환경",
    "connect": "Office COM 연결",
    "open": "파일 열기",
    "check": "읽기 전용 및 보호 상태",
    "read": "본문 조회",
    "close": "Office 정리",
    "ocr": "이미지 문자 인식",
    "render": "Markdown 생성",
    "write": "Markdown 저장",
    "verify": "저장 결과 확인",
    "organize": "로컬 LLM 정리",
    "worker": "작업 응답 대기",
}
HINTS = {
    "validate": "파일 경로와 형식을 확인하세요.",
    "start": "사용 중인 Python과 설치 패키지를 확인하세요.",
    "connect": "데스크톱 Office 설치와 로그인 상태를 확인하세요.",
    "open": "읽기 전용으로 열 수 없습니다. Office 알림, 파일 상태, 사내 권한을 확인하세요.",
    "check": "보호 상태 확인에 실패했습니다. 보안 담당자에게 확인하세요.",
    "read": "객체 조회에 실패했습니다. 접근 정책과 문서 구조를 확인하세요.",
    "close": "Office 정리를 완료하지 못했습니다. 남은 창을 확인하세요.",
    "ocr": "이미지 형식과 Windows OCR 언어 팩을 확인하세요.",
    "render": "Markdown을 생성할 수 없습니다.",
    "write": "저장 권한, 경로, 사내 반출 정책을 확인하세요.",
    "verify": "저장한 파일을 다시 읽어 확인하지 못했습니다.",
    "organize": "로컬 모델과 변환 원문의 상태를 확인하세요.",
    "worker": "작업 프로세스와 Office 창을 확인하세요.",
}


@dataclass(frozen=True)
class Document:
    path: Path
    size: int
    modified: int
    identity: int

    def relative_to(self, folder: Path) -> Path:
        return self.path.relative_to(folder)


@dataclass(frozen=True)
class OpenDocument:
    """An Office window reference. Never retain the source URL or local path."""

    name: str
    key: str = field(repr=False)
    read_only: bool
    saved: bool

    def __post_init__(self):
        if (
            self.path.suffix.lower() not in FOLDER_FORMATS or self.name.startswith("~$")
            or any(c in '/\\:*?"<>|' or ord(c) < 32 for c in self.name)
        ):
            raise ValueError("지원하지 않는 열린 문서입니다.")

    @property
    def path(self) -> Path:
        """Relative name for display and output planning only."""
        return Path(self.name)

    def relative_to(self, folder: Path) -> Path:
        return self.path


Source = Document | OpenDocument


class Stop(Exception):
    """Only constant, public messages belong here."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def error_numbers(exc: Exception) -> list[int]:
    numbers = [getattr(exc, "hresult", None), getattr(exc, "winerror", None)]
    info = getattr(exc, "excepinfo", None)
    if info and len(info) >= 6:
        numbers.append(info[5])
    return list(dict.fromkeys(x & 0xFFFFFFFF for x in numbers if isinstance(x, int) and x))


@dataclass
class Report:
    mode: str
    format: str = ""
    engine: str = ""
    version: str = ""
    office_irm: str = "not_checked"
    stage: str = "validate"
    completed: list[str] = field(default_factory=list)
    counts: dict[str, int] = field(default_factory=dict)
    warnings: list[str] = field(default_factory=list)
    ok: bool = False
    code: str = ""
    message: str = ""
    hresult: list[str] = field(default_factory=list)

    def advance(self, stage: str) -> None:
        self.completed.append(self.stage)
        self.stage = stage

    def count(self, key: str, amount: int = 1) -> int:
        self.counts[key] = self.counts.get(key, 0) + amount
        return self.counts[key]

    def warn(self, message: str) -> None:
        if message not in self.warnings:
            self.warnings.append(message)

    def skip_layout_ocr(self, step: str, exc: Exception) -> None:
        """An optional layout hint failed. Keep the ordinary Office text reader active."""
        codes = [f"0x{n:08X}" for n in error_numbers(exc)]
        if isinstance(exc, Stop):
            codes.append(exc.code)
        elif isinstance(exc, ImportError):
            codes.append("OCR_DEPENDENCY")
        elif isinstance(exc, PermissionError) and not codes:
            codes.append("ACCESS_DENIED")
        detail = " · ".join([step, *codes])
        self.count("layout_fallback")
        self.warn(f"PPT 배치 OCR 보조 중단 ({detail}). 이후 배치는 PowerPoint 좌표로 판별합니다.")

    def succeed(self, message: str) -> None:
        self.completed.append(self.stage)
        self.ok, self.code, self.message = True, "OK", message

    def fail(self, exc: Exception) -> None:
        self.ok = False
        self.hresult = [f"0x{n:08X}" for n in error_numbers(exc)]
        if isinstance(exc, Stop):
            self.code, self.message = exc.code, str(exc)
        elif isinstance(exc, FileExistsError):
            self.code = "EXISTS"
            self.message = "같은 이름의 파일이 있습니다. 새 파일명을 선택하세요."
        elif isinstance(exc, PermissionError) or "0x80070005" in self.hresult:
            self.code = "ACCESS_DENIED"
            self.message = "접근이 거부되었습니다. 파일 권한과 사내 정책을 확인하세요."
        elif isinstance(exc, ImportError):
            self.code = "MISSING_DEPENDENCY"
            dependency = "필요한 패키지"
            if self.engine in OFFICE.values():
                dependency = "requirements.txt의 pywin32"
            elif self.engine == "Windows OCR":
                dependency = "requirements.txt의 winrt 패키지"
            self.message = f"현재 Python에서 {dependency}를 불러올 수 없습니다. README의 설치 안내를 확인하세요."
        else:
            self.code, self.message = "FAILED", HINTS[self.stage]

    def public(self) -> dict[str, Any]:
        return asdict(self)


@dataclass
class Result:
    report: Report
    markdown: str = field(default="", repr=False)
    plain: str = field(default="", repr=False)
