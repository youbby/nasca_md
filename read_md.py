"""Read one approved Markdown file from the downstream Python environment.

Import read_markdown() to get a string, or run this script to check readability
without printing document contents or paths. Requires only the standard library.
"""

from __future__ import annotations

import argparse
import json
import platform
from pathlib import Path


def read_markdown(path: str | Path) -> str:
    """Return the saved UTF-8 Markdown as text, preserving original newlines."""
    source = Path(path)
    if source.suffix.lower() != ".md" or ":" in source.name:
        raise ValueError("NOT_MARKDOWN")
    with source.open("r", encoding="utf-8", errors="strict", newline="") as stream:
        text = stream.read()
    if not text.strip():
        raise ValueError("EMPTY")
    if "\x00" in text:
        raise ValueError("NUL_IN_TEXT")
    return text


def check_markdown(path: str | Path) -> dict:
    """Return a content-free diagnostic. This does not determine DRM status."""
    result = {"ok": False, "python": platform.python_version()}
    try:
        text = read_markdown(path)
    except FileNotFoundError:
        result["code"] = "NOT_FOUND"
    except PermissionError:
        result["code"] = "ACCESS_DENIED"
    except UnicodeDecodeError:
        result["code"] = "INVALID_UTF8"
    except ValueError as exc:
        code = str(exc)
        result["code"] = code if code in {"EMPTY", "NUL_IN_TEXT", "NOT_MARKDOWN"} else "INVALID_PATH"
    except OSError:
        result["code"] = "READ_FAILED"
    else:
        result.update(ok=True, code="OK", characters=len(text), lines=len(text.splitlines()))
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Read a saved .md file in this Python environment.")
    parser.add_argument("path", type=Path, help="An approved UTF-8 Markdown file")
    result = check_markdown(parser.parse_args(argv).path)
    print(json.dumps(result))
    return 0 if result["ok"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
