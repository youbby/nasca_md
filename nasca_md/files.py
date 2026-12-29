"""Local file discovery, collision-free output names and UTF-8 persistence."""

from __future__ import annotations

import os
from collections.abc import Callable, Iterator
from pathlib import Path
from threading import Event

from .model import Stop

_CHUNK_CHARS = 64 * 1024


def is_link(path: Path) -> bool:
    if path.is_symlink():
        return True
    if hasattr(path, "is_junction"):
        return path.is_junction()
    return os.name == "nt" and path.exists() and getattr(path.lstat(), "st_reparse_tag", 0) == 0xA0000003


def crosses_link(root: Path, directory: Path) -> bool:
    """Check directories below the selected root, stopping at the first link."""
    current = root
    for name in directory.relative_to(root).parts:
        current /= name
        if is_link(current):
            return True
    return False


def walk_files(
    root: Path,
    *,
    skip_directory: Callable[[Path], bool],
    stop: Event | None = None,
    on_skip: Callable[[], None] | None = None,
) -> Iterator[Path]:
    """Walk regular files only. Callers decide which subdirectories to omit."""
    pending = [root]
    while pending:
        if stop and stop.is_set():
            raise Stop("CANCELLED", "폴더 검색을 중지했습니다.")
        current = pending.pop()
        try:
            if current != root and (skip_directory(current) or is_link(current)):
                continue
            with os.scandir(current) as entries:
                for entry in entries:
                    if stop and stop.is_set():
                        raise Stop("CANCELLED", "폴더 검색을 중지했습니다.")
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            pending.append(Path(entry.path))
                        elif not entry.name.startswith("~$") and entry.is_file(follow_symlinks=False):
                            yield Path(entry.path)
                    except OSError:
                        if on_skip:
                            on_skip()
        except OSError:
            if current == root:
                raise
            if on_skip:
                on_skip()


def numbered_path(path: Path, number: int) -> Path:
    return path if number == 1 else path.with_name(f"{path.stem} ({number}){path.suffix}")


def output_path(output: Path, relative: Path, *, raw: bool = False, number: int = 1) -> Path:
    """Keep the raw namespace separate even for an input directory named 'raw'."""
    if relative.anchor or ".." in relative.parts or not relative.name:
        raise Stop("OUTSIDE", "입력 폴더 안의 파일을 선택하세요.")
    path = relative.with_suffix(".md")
    if raw:
        output /= "raw"
    elif len(path.parts) > 1 and path.parts[0].lstrip("_").casefold() == "raw":
        path = Path("_" + path.parts[0], *path.parts[1:])
    return numbered_path(output / path, number)


def ensure_parent(output: Path, target: Path) -> None:
    """Create only real directories between the output root and the selected destination."""
    relative = target.parent.relative_to(output)
    if ".." in relative.parts:
        raise Stop("OUTSIDE", "지정한 출력 폴더 안에 저장하세요.")
    current = output.parent
    for name in (output.name, *relative.parts):
        current /= name
        if is_link(current):
            raise Stop("OUTPUT_LINK", "출력 폴더가 연결된 경로입니다. 일반 폴더를 사용하세요.")
        if current.exists() and not current.is_dir():
            raise Stop("OUTPUT_DIR", "출력 폴더 위치에 같은 이름의 파일이 있습니다.")
        current.mkdir(exist_ok=True)


def available_output(path: Path, start: int = 1) -> tuple[Path, int]:
    """Suggest a free name. Only the exclusive open in write_new reserves it."""
    number = start
    candidate = numbered_path(path, number)
    while candidate.exists() or candidate.is_symlink():
        number += 1
        candidate = numbered_path(path, number)
    return candidate, number


def check_output(path: Path, suffix: str) -> None:
    is_reserved = getattr(os.path, "isreserved", lambda _: False)
    if path.suffix.lower() != suffix or ":" in path.name or is_reserved(path):
        raise Stop("OUTPUT_TYPE", f"{suffix} 확장자의 일반 파일명을 지정하세요.")
    if not path.parent.is_dir():
        raise Stop("OUTPUT_DIR", "저장할 폴더가 없습니다. 기존 폴더를 선택하세요.")
    if path.exists() or path.is_symlink():
        raise FileExistsError


def _utf8_chunks(text: str) -> Iterator[bytes]:
    """Bound the memory used by both writing and verifying large documents."""
    for offset in range(0, len(text), _CHUNK_CHARS):
        yield text[offset:offset + _CHUNK_CHARS].encode("utf-8")


def write_new(path: Path, text: str, suffix: str) -> None:
    check_output(path, suffix)
    # No temporary plaintext copy, no overwrite even if another writer won the race.
    handle = path.open("xb")
    try:
        with handle:
            for chunk in _utf8_chunks(text):
                if handle.write(chunk) != len(chunk):
                    raise OSError("short write")
            handle.flush()
            os.fsync(handle.fileno())
    except Exception:
        try:
            path.unlink()
        except OSError:
            raise Stop(
                "PARTIAL", "저장하지 못했습니다. 대상 경로에 불완전한 파일이 남아 있는지 확인하세요."
            ) from None
        raise


def matches_utf8(path: Path, text: str) -> bool:
    """Verify the exact bytes, including trailing data, without another full copy."""
    with path.open("rb") as stream:
        for expected in _utf8_chunks(text):
            if stream.read(len(expected)) != expected:
                return False
        return not stream.read(1)
