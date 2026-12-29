"""Copy a Windows CPU installation and one already installed model. Never fetch anything."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import sysconfig
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
GUIDE = """Office 문서 변환과 로컬 LLM 정리

Windows용 Python 3.14 64비트와 Tk, Word·PowerPoint가 필요합니다.
이 폴더 전체를 승인된 위치에 복사한 뒤 run.py를 실행하세요.
가상환경이나 온라인 설치가 필요 없습니다. 포함한 CPU 모델은 {model}입니다.

1. 모델 확인을 누르고 입력 폴더와 문서를 선택합니다.
2. 승인된 문서만 추출·정리·저장 확인란을 체크한 후 변환을 누릅니다.
3. 입력 폴더 안의 output\\raw에는 변환 원문, output에는 정리본이 생깁니다.
4. MD 뷰어에서 표와 수치, 읽기 순서를 원문과 대조하세요.

모델 실행이 차단되면 로컬 LLM 정리를 해제하고 원문만 저장하세요.
원문이 있으면 같은 문서를 다시 선택해 정리 단계부터 이어갈 수 있습니다.
PPT의 선택적 OCR은 Windows 언어 팩과 임시 PNG 파일 생성 권한이 필요합니다.

PowerShell을 쓸 수 있으면 문서 없이 다음 명령으로 점검할 수 있습니다.
python run.py doctor
python run.py models --test {model}
"""


def _copy(source: Path, target: Path, digest: str = "") -> None:
    if not source.is_file() or source.is_symlink():
        raise ValueError(f"일반 파일을 확인하세요. {source.name}")
    target.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, target)
    if digest:
        with target.open("rb") as saved:
            if hashlib.file_digest(saved, "sha256").hexdigest() != digest:
                raise ValueError("복사한 모델 파일의 해시가 일치하지 않습니다.")


def _copy_model(models: Path, name: str, destination: Path) -> None:
    if not re.fullmatch(r"[a-zA-Z0-9][\w.-]*:[a-zA-Z0-9][\w.-]*", name) or "cloud" in name.casefold():
        raise ValueError("로컬 모델의 이름과 태그를 지정하세요. 예) qwen3:4b")
    model, tag = name.split(":")
    manifest = Path("manifests/registry.ollama.ai/library") / model / tag
    meta = json.loads((models / manifest).read_bytes())
    if not any(layer.get("mediaType") == "application/vnd.ollama.image.model" for layer in meta["layers"]):
        raise ValueError("설치된 모델 가중치를 찾을 수 없습니다.")
    for layer in [meta["config"], *meta["layers"]]:
        digest = layer["digest"]
        if not re.fullmatch(r"sha256:[0-9a-f]{64}", digest):
            raise ValueError("모델 구성 파일의 해시 형식을 확인하세요.")
        blob = Path("blobs") / digest.replace(":", "-")
        if (models / blob).stat().st_size != layer["size"]:
            raise ValueError("로컬 모델 파일의 크기가 일치하지 않습니다.")
        if not (destination / blob).exists():
            _copy(models / blob, destination / blob, digest[7:])
    _copy(models / manifest, destination / manifest)
    v2 = Path("manifests-v2/ollama.com/library") / model / tag
    if (models / v2).is_file():
        _copy(models / v2, destination / v2)


def _copy_runtime(exe: Path, target: Path) -> None:
    _copy(exe, target / "ollama.exe")
    lib = Path("lib/ollama")
    for file in (exe.parent / lib).iterdir():
        if file.is_file() and (file.suffix == ".dll" or file.name == "llama-server.exe" or "LICENSE" in file.name):
            _copy(file, target / lib / file.name)
    if not list((target / lib).glob("ggml-cpu-*.dll")):
        raise ValueError("Ollama CPU 라이브러리를 확인하세요.")


def prepare(destination: Path, exe: Path, models: Path, name: str) -> None:
    if sysconfig.get_config_var("SOABI") != "cp314-win_amd64":
        raise ValueError("이 PC의 준비용 wheelhouse에는 Windows용 CPython 3.14 x64가 필요합니다.")
    if destination.exists() or destination.is_symlink():
        raise ValueError("이미 있는 폴더입니다. 새 --dest 경로를 지정하세요.")
    destination.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=destination.parent, prefix=".nasca-") as staging:
        app = Path(staging) / "nasca_md"
        for script in ("run.py", "read_md.py", "requirements.txt"):
            _copy(ROOT / script, app / script)
        (app / "사용안내.txt").write_text(GUIDE.format(model=name), encoding="utf-8-sig")
        for module in (ROOT / "nasca_md").glob("*.py"):
            _copy(module, app / "nasca_md" / module.name)
        print("Office·OCR 패키지 준비 중", flush=True)
        vendor = Path(staging) / "dependencies"
        subprocess.run([
            sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
            "--no-index", "--only-binary=:all:", "--require-hashes", "--no-compile", "--no-cache-dir",
            "--find-links", str(ROOT / "wheelhouse"), "--target", str(vendor),
            "-r", str(ROOT / "requirements.txt"),
        ], check=True)
        # pip's Windows launchers embed the preparation PC's absolute Python path.
        # Only the importable libraries, their metadata and notices are needed here.
        shutil.copytree(
            vendor, app / "vendor/cp314-win_amd64",
            ignore=shutil.ignore_patterns("bin", "test", "tests", "Demos", "demos", "HTML", "*.chm", "*.exe"),
        )
        print(f"로컬 CPU 실행 파일과 모델 {name} 복사 및 검증 중", flush=True)
        _copy_runtime(exe, app / "llm")
        _copy_model(models, name, app / "llm/models")
        (app / "llm/model.txt").write_text(name + "\n", encoding="utf-8")
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
        result = subprocess.run(
            [sys.executable, "-S", str(app / "run.py"), "models"],
            cwd=app, capture_output=True, env=env, check=True, timeout=45,
        )
        if name.encode() not in result.stdout.splitlines():
            raise ValueError("복사한 로컬 모델을 실행 환경에서 확인할 수 없습니다.")
        app.rename(destination)


def main() -> int:
    parser = argparse.ArgumentParser(description="사내 PC로 복사할 오프라인 실행 폴더 준비")
    parser.add_argument("--dest", type=Path, default=ROOT / "dist/nasca_md", help="새로 만들 폴더")
    parser.add_argument("--model", default="qwen3:4b", help="로컬에 설치된 모델 한 개")
    parser.add_argument("--ollama", type=Path, default=shutil.which("ollama.exe"), help="로컬 ollama.exe 경로")
    parser.add_argument(
        "--models", type=Path, default=Path(os.environ.get("OLLAMA_MODELS") or Path.home() / ".ollama/models"),
        help="로컬 모델 저장 폴더",
    )
    args = parser.parse_args()
    if not args.ollama:
        parser.error("Ollama를 찾을 수 없습니다. --ollama로 승인된 ollama.exe 경로를 지정하세요.")
    try:
        prepare(args.dest.absolute(), args.ollama, args.models, args.model)
    except (ValueError, OSError, KeyError, subprocess.SubprocessError) as exc:
        print(f"준비 실패    {exc}", file=sys.stderr)
        return 1
    print(f"준비 완료    {args.dest.absolute()}\n폴더 전체를 옮긴 뒤 run.py를 실행하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
