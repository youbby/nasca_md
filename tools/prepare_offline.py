"""Prepare a Windows CPU folder from local wheels and one Qwen3 GGUF. Never fetch files."""

from __future__ import annotations

import argparse
import hashlib
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from nasca_md import ABI
from nasca_md.files import is_link
from nasca_md.local_llm import DEFAULT_MODEL, MODELS
from setup_offline import install_wheels

GUIDE = """Office 문서 변환과 Qwen3 정리

1. 이 폴더 전체를 승인된 새 위치로 복사하세요. 압축본을 받았다면 먼저 모두 풀어 주세요.
2. Windows용 CPython {python} 64비트와 Tk로 run.py를 실행하세요. 가상환경, pip, Ollama가 필요 없습니다.
3. 환경 정보에서 {abi}, pywin32와 Word·PowerPoint 등록을 확인하세요.
4. 로컬 LLM 정리와 PPT 배치 OCR 보조를 끈 뒤 허용된 일반 시험 문서 한 개를 선택해 변환하세요.
   입력 폴더 안의 output\\raw에 생긴 원문을 MD 뷰어에서 확인하세요.
5. 로컬 LLM 정리를 켠 뒤 모델 확인을 누르세요. 내장 시험 문장 정리에 성공하면 같은 문서를 선택하세요.
   원문과 이력이 유효하면 Office를 다시 열지 않고 output에 정리본을 저장합니다.
6. 필요한 경우에만 PPT 배치 OCR 보조를 시험하세요. Windows OCR 언어와 임시 PNG 저장 권한이 필요합니다.

시험이 끝나면 로컬 LLM 정리를 켜고 선택 문서 변환을 한 번 누르세요.
모든 원문 변환과 OCR이 끝난 뒤 Qwen3가 정리할 원문을 하나씩 읽습니다.
중지한 뒤에는 새로고침과 신규·변경만 선택으로 이어서 처리할 수 있습니다.

포함한 모델은 {model}입니다. CPU로 실행하며 별도 서버를 열지 않습니다.
모델 확인에 실패하면 로컬 LLM 정리를 끄고 먼저 원문만 저장하세요.
명령줄을 쓸 수 있으면 이 폴더에서 다음 명령으로 문서 없이 확인할 수 있습니다.

python run.py doctor
python run.py models --test

설치 순서와 오류별 조치는 README.md에 있습니다.
"""


def _copy(source: Path, target: Path) -> None:
    if not source.is_file() or is_link(source):
        raise ValueError(f"일반 파일을 확인하세요. {source.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)


def _digest(path: Path) -> str:
    with path.open("rb") as file:
        return hashlib.file_digest(file, "sha256").hexdigest()


def _copy_model(model: Path, directory: Path) -> None:
    if model.suffix.lower() != ".gguf" or not model.is_file() or is_link(model):
        raise ValueError("승인된 Qwen3 GGUF 모델 파일 한 개를 --model로 지정하세요.")
    with model.open("rb") as source:
        if source.read(4) != b"GGUF":
            raise ValueError("모델 파일이 GGUF 형식이 아닙니다. 다운로드가 완료됐는지 확인하세요.")
    digest = _digest(model)
    target = directory / model.name
    _copy(model, target)
    if _digest(target) != digest:
        raise ValueError("복사한 모델의 SHA256이 일치하지 않습니다.")
    (directory / "SHA256.txt").write_text(f"{digest}  {model.name}\n", encoding="utf-8")
    license_file = model.with_suffix(".LICENSE.txt")
    if license_file.is_file():
        _copy(license_file, directory / license_file.name)


def prepare(destination: Path, model: Path) -> None:
    if destination.exists() or is_link(destination):
        raise ValueError("이미 있는 폴더입니다. 새 --dest 경로를 지정하세요.")
    if not model.is_file():
        raise ValueError("models 폴더의 Qwen3 GGUF 파일을 확인하거나 --model로 경로를 지정하세요.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".nasca-") as staging:
        app = Path(staging) / "nasca_md"
        for script in ("run.py", "read_md.py", "requirements.txt", "README.md"):
            _copy(ROOT / script, app / script)
        guide = GUIDE.format(python=f"3.{sys.version_info.minor}", abi=ABI, model=model.name)
        (app / "사용안내.txt").write_text(guide, encoding="utf-8-sig")
        for module in (ROOT / "nasca_md").glob("*.py"):
            _copy(module, app / "nasca_md" / module.name)
        print(f"Office·OCR·Qwen3 패키지 준비 중    {ABI}", flush=True)
        vendor = Path(staging) / "dependencies"
        install_wheels(vendor)
        # Windows pip launchers embed the preparation computer's Python path.
        shutil.copytree(
            vendor, app / "vendor" / ABI, ignore=shutil.ignore_patterns(
                "bin", "Scripts", "test", "tests", "Demos", "demos", "HTML", "*.chm", "*.exe",
                "*.lib", "*.h", "*.pdb", "__pycache__", "*.pyc",
            ),
        )
        print(f"Qwen3 파일 복사와 SHA256 검사 중    {model.name}", flush=True)
        _copy_model(model, app / "models")
        print("복사본만 사용해 Office·OCR 모듈과 Qwen3 시험 문장 확인 중", flush=True)
        subprocess.run(
            [sys.executable, "-B", "-S", "-c",
             "import nasca_md, tkinter, pythoncom, win32com.client, winrt.windows.media.ocr"],
            cwd=app, check=True, timeout=30,
        )
        subprocess.run(
            [sys.executable, "-B", "-S", str(app / "run.py"), "models", "--test", model.name],
            cwd=app, check=True, timeout=380,
        )
        app.rename(destination)


def main() -> int:
    parser = argparse.ArgumentParser(description="사내 PC로 복사할 오프라인 실행 폴더 준비")
    parser.add_argument("--dest", type=Path, default=ROOT / "dist/nasca_md", help="새로 만들 폴더")
    parser.add_argument("--model", type=Path, default=MODELS / DEFAULT_MODEL, help="Qwen3 GGUF 파일 경로")
    args = parser.parse_args()
    try:
        prepare(args.dest.absolute(), args.model.absolute())
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print(f"준비 실패    {exc}", file=sys.stderr)
        return 1
    print(f"준비 완료    {args.dest.absolute()}\n폴더 전체를 옮긴 뒤 run.py를 실행하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
