"""Optional, explicit preparation from approved local wheels. Never called by run.py."""

import subprocess
import sys
import sysconfig
from pathlib import Path


def main() -> int:
    root = Path(__file__).resolve().parent
    abi = sysconfig.get_config_var("SOABI")
    if abi != "cp314-win_amd64":
        print(
            "이 오프라인 패키지는 Windows용 CPython 3.14 x64 전용입니다.",
            file=sys.stderr,
        )
        return 1
    wheels = root / "wheelhouse"
    if not wheels.is_dir():
        print(
            "wheelhouse 폴더가 없습니다. README의 패키지 준비 안내를 확인하세요.",
            file=sys.stderr,
        )
        return 1
    result = subprocess.run(
        [
            sys.executable,
            "-m",
            "pip",
            "--isolated",
            "--disable-pip-version-check",
            "install",
            "--no-index",
            "--only-binary=:all:",
            "--require-hashes",
            "--no-compile",
            "--find-links",
            str(wheels),
            "--target",
            str(root / "vendor" / abi),
            "-r",
            str(root / "requirements-offline.txt"),
        ],
        cwd=root,
        check=False,
    )
    if result.returncode == 0:
        print("프로젝트 폴더에 패키지를 준비했습니다. run.py를 실행하세요.")
    return result.returncode


if __name__ == "__main__":
    raise SystemExit(main())
