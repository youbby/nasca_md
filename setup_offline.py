"""Prepare project-local dependencies from approved Windows wheels. Never called by run.py."""

import subprocess
import sys
import tempfile
from pathlib import Path

from nasca_md import ABI, VENDOR

ROOT = Path(__file__).resolve().parent


def install_wheels(target: Path) -> None:
    if target.exists() or target.is_symlink():
        raise ValueError("패키지를 준비할 새 폴더를 지정하세요.")
    if sys.implementation.name != "cpython" or ABI not in {f"cp3{n}-win_amd64" for n in range(11, 15)}:
        raise ValueError("Windows용 CPython 3.11~3.14 x64에서 같은 버전의 패키지를 준비하세요.")
    wheels = ROOT / "wheelhouse"
    if not wheels.is_dir():
        raise ValueError("wheelhouse 폴더가 없습니다. README의 오프라인 준비 순서를 확인하세요.")
    subprocess.run(
        [
            sys.executable, "-m", "pip", "--isolated", "--disable-pip-version-check", "install",
            "--no-index", "--only-binary=:all:", "--require-hashes", "--no-compile", "--no-cache-dir", "--upgrade",
            # This fresh target has no dependency relationship with global site-packages.
            "--no-warn-conflicts", "--find-links", str(wheels), "--target", str(target),
            "-r", str(ROOT / "requirements.txt"),
        ],
        cwd=ROOT, check=True,
    )


def main() -> int:
    try:
        if VENDOR.exists() or VENDOR.is_symlink():
            raise ValueError("이미 vendor 폴더가 있습니다. run.py로 점검하거나 새 소스 폴더에서 설치하세요.")
        VENDOR.parent.mkdir(exist_ok=True)
        with tempfile.TemporaryDirectory(dir=VENDOR.parent) as tmp:
            target = Path(tmp) / ABI
            install_wheels(target)
            target.rename(VENDOR)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        print(f"설치 실패    {exc}", file=sys.stderr)
        return 1
    print("프로젝트 폴더에 패키지를 준비했습니다. run.py를 실행하세요.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
