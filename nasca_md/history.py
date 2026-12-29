"""Local, per-user folder history. No source contents or names are persisted."""

from __future__ import annotations

import hashlib
import os
import re
import sqlite3
import stat
from collections.abc import Sequence
from contextlib import closing
from dataclasses import dataclass, field
from pathlib import Path

from . import files
from .model import Document, Stop

HISTORY_WARNING = "변환 이력을 저장하지 못했습니다. 저장한 Markdown은 그대로 유지됩니다."


@dataclass(frozen=True)
class Previous:
    target: Path
    state: str
    size: int | None = None
    modified: int | None = None
    raw: Path | None = None
    number: int = 1

    @property
    def unchanged(self) -> bool:
        return self.state in ("current", "existing", "raw")

    def complete(self, organize: bool) -> bool:
        return self.unchanged and not (organize and self.state == "raw")


@dataclass
class History:
    records: dict[Document, Previous] = field(default_factory=dict)
    total: int = 0
    warning: str = ""


def _key(path: Path) -> bytes:
    return hashlib.sha256(os.fsencode(os.path.normcase(str(path)))).digest()


def _history_dir() -> Path:
    home = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state"
    return Path(home) / "nasca_md" / "history"


def _database(folder: Path) -> Path:
    return _history_dir() / (_key(folder.absolute()).hex() + ".sqlite3")


def _usable(folder: Path, path: Path) -> bool:
    try:
        if files.crosses_link(folder, path.parent):
            return False
        info = path.lstat()
        return stat.S_ISREG(info.st_mode) and info.st_size > 0
    except OSError:
        return False


def _legacy(folder: Path, docs: Sequence[Document]):
    """Recognize pre-history outputs by name and time only, never as verified conversions."""
    groups = {}
    for doc in docs:
        relative = doc.path.relative_to(folder)
        groups.setdefault(relative.parent, []).append(doc)
    for parent, group in groups.items():
        if parent.parts and parent.parts[0].casefold() == "raw":
            continue  # output/raw contains source Markdown, never inferred final results.
        directory = folder / "output" / parent
        matches = {}
        try:
            if files.crosses_link(folder, directory):
                continue
            for file in directory.iterdir():
                if file.suffix.lower() != ".md" or not _usable(folder, file):
                    continue
                modified = file.stat().st_mtime_ns
                stem = file.stem.casefold()
                candidates = [(stem, 1)]
                match = re.fullmatch(r"(.+) \(([1-9][0-9]{0,8})\)", stem)
                if match and int(match[2]) >= 2:
                    candidates.append((match[1], int(match[2])))
                for name, number in candidates:
                    matches[name] = max(matches.get(name, (-1, 0)), (modified, number))
        except OSError:
            continue
        for doc in group:
            if found := matches.get(doc.path.stem.casefold()):
                modified, number = found
                yield doc, number, modified >= doc.modified


def _store(folder: Path, entries, *, initial=False) -> None:
    database = _database(folder)
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS results (source BLOB PRIMARY KEY, size INTEGER, "
            "modified INTEGER, number INTEGER, inferred INTEGER, organized INTEGER)"
        )
        if not _has_organized(db):
            db.execute("ALTER TABLE results ADD COLUMN organized INTEGER")
        command = "INSERT OR IGNORE" if initial else "INSERT OR REPLACE"
        db.executemany(command + " INTO results VALUES (?, ?, ?, ?, ?, ?)", entries)


def _has_organized(db):
    return any(row[1] == "organized" for row in db.execute("PRAGMA table_info(results)"))


def _row(folder, doc, number, inferred=False, same=True, organized=None):
    # NULL is the pre-LLM layout, 0 is a verified raw file, positive values name a verified final file.
    return (_key(doc.path.relative_to(folder)), doc.size if same else -1, doc.modified, number, int(inferred), organized)


def begin_tracking(folder: Path) -> None:
    # A failed read-back can leave an unverified Markdown file. It must not be
    # mistaken for a legacy result on the next scan, even on the first job.
    try:
        if not _database(folder).exists():
            _store(folder, [])
    except (OSError, sqlite3.Error):
        pass  # remember() will report a write failure without discarding a verified Markdown.


def remember(folder: Path, doc: Document, number: int, organized: int = 0) -> bool:
    """Called only after the output has passed the read-back check."""
    try:
        _store(folder, [_row(folder, doc, number, organized=organized)])
    except (OSError, sqlite3.Error):
        return False
    return True


def load_history(folder: Path, docs: Sequence[Document], *, discover: bool = True) -> History:
    database = _database(folder)
    try:
        if not database.exists():
            if not discover or not (folder / "output").is_dir():
                return History()
            rows = [_row(folder, d, n, True, same) for d, n, same in _legacy(folder, docs)]
            if not rows:
                return History()
            _store(folder, rows, initial=True)
        with closing(sqlite3.connect(database, timeout=2)) as db:
            column = "organized" if _has_organized(db) else "NULL"
            saved = {key: values for key, *values in db.execute(
                f"SELECT source, size, modified, number, inferred, {column} FROM results"
            )}
        view = History(total=len(saved))
        for doc in docs:
            if not doc.path.is_relative_to(folder) or ".." in doc.path.parts:
                continue
            relative = doc.path.relative_to(folder)
            row = saved.get(_key(relative))
            if row is None:
                continue
            size, modified, number, inferred, organized = row
            output = folder / "output"
            raw = None
            if organized is None:
                target = files.numbered_path(output / relative.with_suffix(".md"), number)
            else:
                raw = files.output_path(output, relative, raw=True, number=number)
                target = files.output_path(output, relative, number=organized) if organized else raw
            if not _usable(folder, raw or target):
                state = "missing"
            elif (size, modified) != (doc.size, doc.modified):
                state = "changed"
            elif raw and (not organized or not _usable(folder, target)):
                target, state = raw, "raw"
            else:
                state = "existing" if inferred else "current"
            view.records[doc] = Previous(
                target, state, None if inferred else size, None if inferred else modified, raw, number,
            )
        return view
    except (OSError, sqlite3.Error):
        return History(warning="로컬 이력을 읽을 수 없습니다. 기존 결과를 확인한 뒤 변환하세요.")


def clear_history(folder: Path, docs: Sequence[Document] | None = None) -> int:
    """Keep the empty database so intentionally forgotten Markdown isn't imported again."""
    database = _database(folder)
    try:
        if not database.exists():
            return 0
        with closing(sqlite3.connect(database, timeout=2)) as db, db:
            if docs is None:
                db.execute("DELETE FROM results")
            else:
                db.executemany(
                    "DELETE FROM results WHERE source = ?",
                    [(_key(doc.path.relative_to(folder)),) for doc in docs],
                )
            return db.total_changes
    except (OSError, sqlite3.Error):
        raise Stop("HISTORY_CLEAR", "이력을 지울 수 없습니다. 로컬 이력 폴더의 접근 권한을 확인하세요.") from None
