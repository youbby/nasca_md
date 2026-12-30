"""Keep the chosen GGUF in its original folder across code updates."""

from __future__ import annotations

import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from .files import is_link
from .model import Stop

MODELS = Path(__file__).resolve().parents[1] / "models"
PREFERRED = "Qwen3-4B-Q4_K_M.gguf"
MODEL_HINT = "‘모델 선택’에서 이 PC에 보관한 Qwen3 GGUF 파일을 지정하세요."


def _settings_file() -> Path:
    home = os.environ.get("LOCALAPPDATA") or Path.home() / ".local" / "state"
    return Path(home) / "nasca_md" / "qwen-model.txt"


def _local_path(path: Path) -> bool:
    return (
        path.is_absolute() and not str(path).startswith(("//", "\\\\"))
        and path.suffix.lower() == ".gguf" and ":" not in path.name
        and ".." not in path.parts
    )


def _saved() -> Path | None:
    try:
        settings = _settings_file()
        if not settings.is_file() or is_link(settings):
            return None
        path = Path(settings.read_text(encoding="utf-8").strip())
        return path if _local_path(path) else None
    except (OSError, ValueError):
        return None


def _valid(path: Path) -> bool:
    try:
        if not _local_path(path) or is_link(path.parent) or is_link(path) or not path.is_file():
            return False
        with path.open("rb") as stream:
            return stream.read(4) == b"GGUF"
    except (OSError, ValueError):
        return False


def select_model(path: Path) -> None:
    """Persist only a path. A failed selection must leave the old choice intact."""
    path = path.absolute()
    if not _valid(path):
        raise Stop("LLM_MODEL", MODEL_HINT)
    settings = _settings_file()
    try:
        settings.parent.mkdir(parents=True, exist_ok=True)
        pending = None
        try:
            with NamedTemporaryFile(mode="w", encoding="utf-8", dir=settings.parent, delete=False) as temp:
                pending = Path(temp.name)
                temp.write(str(path))
            pending.replace(settings)
        finally:
            if pending is not None:
                pending.unlink(missing_ok=True)
    except OSError:
        raise Stop("LLM_SETTINGS", "모델 위치를 기억하지 못했습니다. 사용자 설정 폴더의 쓰기 권한을 확인하세요.") from None


def _models() -> dict[str, Path]:
    selected = _saved()
    if selected:
        # Do not scan a user's arbitrary directory or silently pick a different file.
        return {selected.name: selected} if _valid(selected) else {}
    try:
        if not is_link(MODELS):
            paths = sorted(MODELS.iterdir(), key=lambda p: (p.name != PREFERRED, p.name))
            return {path.name: path for path in paths if _valid(path)}
    except OSError:
        pass
    return {}


def installed_models() -> list[str]:
    names = list(_models())
    if not names:
        raise Stop("LLM_MODEL", MODEL_HINT)
    return names


def default_model() -> str:
    return next(iter(_models()), PREFERRED)


def model_path(name: str) -> Path:
    path = _models().get(name)
    if not path:
        raise Stop("LLM_MODEL", MODEL_HINT)
    return path
