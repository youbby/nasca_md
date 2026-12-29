"""Run the desktop app with the current Python, or pass a CLI command."""

import sys
from pathlib import Path


def main(argv=None) -> int:
    # Some IDEs run a script with only the workspace on the import path.
    root = Path(__file__).resolve().parent
    if not (root / "nasca_md" / "__init__.py").is_file():
        raise SystemExit("run.py와 nasca_md 폴더를 같은 위치에 두고 실행하세요.")
    if str(root) not in sys.path:
        sys.path.insert(0, str(root))

    args = sys.argv[1:] if argv is None else argv
    if args == ["--llm-worker"]:
        from nasca_md.local_llm import worker_main

        return worker_main()
    if args == ["--worker"]:
        from nasca_md.worker import main as worker

        worker()
        return 0

    from nasca_md.__main__ import main as app

    return app(args)


if __name__ == "__main__":
    raise SystemExit(main())
