"""Local, per-user folder history. No source contents or names are persisted."""

from __future__ import annotations

import hashlib
import os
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
                if _usable(folder, folder / "output" / "raw" / parent / file.name):
                    continue  # A current raw/final pair is not a pre-history conversion.
                modified = file.stat().st_mtime_ns
                candidates = [(file.stem.casefold(), 1)]
                original, sequence = files.split_number(file)
                if sequence > 1:
                    candidates.append((original.stem.casefold(), sequence))
                for name, number in candidates:
                    matches[name] = max(matches.get(name, (-1, 0)), (modified, number))
        except OSError:
            continue
        for doc in group:
            if found := matches.get(doc.path.stem.casefold()):
                modified, number = found
                yield doc, number, modified >= doc.modified


def _store(folder: Path, entries, *, initial=False, replaced: bytes | None = None) -> None:
    database = _database(folder)
    database.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(database, timeout=2)) as db, db:
        db.execute(
            "CREATE TABLE IF NOT EXISTS results (source BLOB PRIMARY KEY, size INTEGER, "
            "modified INTEGER, number INTEGER, inferred INTEGER, organized INTEGER, raw_key BLOB, final_key BLOB)"
        )
        columns = {row[1] for row in db.execute("PRAGMA table_info(results)")}
        for name, kind in (("organized", "INTEGER"), ("raw_key", "BLOB"), ("final_key", "BLOB")):
            if name not in columns:
                db.execute(f"ALTER TABLE results ADD COLUMN {name} {kind}")
        db.execute("CREATE INDEX IF NOT EXISTS raw_paths ON results(raw_key)")
        db.execute("CREATE INDEX IF NOT EXISTS final_paths ON results(final_key)")
        if replaced:
            # An open document took this name. Its source must never become a folder record.
            db.execute(
                "DELETE FROM results WHERE raw_key=? OR (final_key=? AND organized IS NULL)", (replaced, replaced)
            )
            db.execute("UPDATE results SET organized=0, final_key=NULL WHERE final_key=?", (replaced,))
        if not initial:
            # A verified replacement cannot still represent a different Office document.
            for source, *_, raw_key, final_key in entries:
                db.execute("DELETE FROM results WHERE raw_key=? AND source<>?", (raw_key, source))
                if final_key:
                    db.execute("DELETE FROM results WHERE final_key=? AND organized IS NULL", (final_key,))
                    db.execute(
                        "UPDATE results SET organized=0, final_key=NULL WHERE final_key=? AND source<>?",
                        (final_key, source),
                    )
        command = "INSERT OR IGNORE" if initial else "INSERT OR REPLACE"
        db.executemany(command + " INTO results VALUES (?, ?, ?, ?, ?, ?, ?, ?)", entries)


def _row(folder, doc, number, inferred=False, same=True, organized=None, raw=None, target=None):
    # NULL is the pre-LLM layout, 0 is a verified raw file, positive values name a verified final file.
    relative = doc.path.relative_to(folder)
    if inferred:
        target = files.numbered_path(folder / "output" / relative.with_suffix(".md"), number)
    return (
        _key(relative), doc.size if same else -1, doc.modified, number, int(inferred), organized,
        _key(raw.relative_to(folder)) if raw else None, _key(target.relative_to(folder)) if target else None,
    )


def begin_tracking(folder: Path) -> None:
    # A failed read-back can leave an unverified Markdown file. It must not be
    # mistaken for a legacy result on the next scan, even on the first job.
    try:
        if not _database(folder).exists():
            _store(folder, [])
    except (OSError, sqlite3.Error):
        pass  # remember() will report a write failure without discarding a verified Markdown.


def release_output(folder: Path, path: Path) -> bool:
    """Disconnect an output from its previous local owner after a verified write."""
    try:
        if _database(folder).exists():
            _store(folder, [], replaced=_key(path.relative_to(folder)))
    except (OSError, sqlite3.Error):
        return False
    return True


def remember(
    folder: Path, doc: Document, number: int, organized: int = 0, *, raw: Path | None = None, target: Path | None = None,
) -> bool:
    """Called only after the output has passed the read-back check."""
    try:
        relative = doc.path.relative_to(folder)
        raw = raw or files.output_path(folder / "output", relative, raw=True, number=number)
        if organized and not target:
            target = files.output_path(folder / "output", relative, number=organized)
        _store(folder, [_row(folder, doc, number, organized=organized, raw=raw, target=target)])
    except (OSError, sqlite3.Error):
        return False
    return True


def load_history(folder: Path, docs: Sequence[Document], *, discover: bool = True) -> History:
    database = _database(folder)
    directories = {}

    def locate(default: Path, key: bytes | None) -> Path | None:
        """Scan only directories with custom names, once each, without persisting those names."""
        standard = _key(default.relative_to(folder))
        if key is None:
            return None if standard in claimed else default
        if key == standard:
            return default
        directory = default.parent
        if directory not in directories:
            directories[directory] = {}
            try:
                if not files.crosses_link(folder, directory):
                    directories[directory] = {
                        _key(p.relative_to(folder)): p for p in directory.iterdir() if p.suffix.lower() == ".md"
                    }
            except OSError:
                pass
        return directories[directory].get(key)

    try:
        if not database.exists():
            if not discover or not (folder / "output").is_dir():
                return History()
            rows = [_row(folder, d, n, True, same) for d, n, same in _legacy(folder, docs)]
            if not rows:
                return History()
            _store(folder, rows, initial=True)
        with closing(sqlite3.connect(database, timeout=2)) as db:
            columns = {row[1] for row in db.execute("PRAGMA table_info(results)")}
            extra = ", ".join(name if name in columns else "NULL" for name in ("organized", "raw_key", "final_key"))
            saved = {key: values for key, *values in db.execute(
                f"SELECT source, size, modified, number, inferred, {extra} FROM results"
            )}
        # Older rows did not record destination hashes. Do not reuse their old
        # path once another document has explicitly taken ownership of it.
        claimed = {key for values in saved.values() for key in values[-2:] if key}
        view = History(total=len(saved))
        for doc in docs:
            if not doc.path.is_relative_to(folder) or ".." in doc.path.parts:
                continue
            relative = doc.path.relative_to(folder)
            row = saved.get(_key(relative))
            if row is None:
                continue
            size, modified, number, inferred, organized, raw_key, final_key = row
            output = folder / "output"
            raw = None
            if organized is None:
                default = files.numbered_path(output / relative.with_suffix(".md"), number)
                target = locate(default, final_key)
            else:
                default = files.output_path(output, relative, raw=True, number=number)
                raw = locate(default, raw_key)
                target = locate(files.output_path(output, relative, number=organized), final_key) if organized else raw
                target = target or raw
            primary = target if organized is None else raw
            if not primary or not _usable(folder, primary):
                state = "missing"
            elif (size, modified) != (doc.size, doc.modified):
                state = "changed"
            elif raw and (raw == target or not _usable(folder, target)):
                target, state = raw, "raw"
            else:
                state = "existing" if inferred else "current"
            view.records[doc] = Previous(
                target or default, state, None if inferred else size, None if inferred else modified, raw, number,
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
