"""Qwen3 GGUF on CPU in a private Python child. No network, model pulls or servers."""

from __future__ import annotations

import json
import queue
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

from .model import Stop
from .model_location import MODEL_HINT, model_path
from .organize import ROLES, SYSTEM, check_stop, organize

ROOT = Path(__file__).resolve().parents[1]
_ERRORS = {
    "LLM_MODEL": MODEL_HINT,
    "LLM_DEPENDENCY": "cyllama를 불러오지 못했습니다. run.py를 실행하는 Python에 requirements.txt를 설치하세요.",
    "LLM_LOAD": "모델을 불러올 수 없습니다. Qwen3 GGUF 파일, CPU 호환성과 여유 메모리를 확인하세요.",
    "LLM_WORKER": "모델 작업을 실행하지 못했습니다. Python 하위 프로세스 및 DLL 실행 권한과 CPU를 확인하세요.",
    "LLM_TIMEOUT": "로컬 모델 응답 시간이 초과됐습니다. 여유 메모리와 모델 크기를 확인하세요.",
    "LLM_RESPONSE": "로컬 모델의 줄별 분류 결과를 확인할 수 없습니다. 정리본을 저장하지 않았습니다.",
}


def _error(code: str) -> Stop:
    return Stop(code, _ERRORS[code])


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("duplicate field")
    return result


def _load(name: str):
    path = model_path(name)
    try:
        from .qwen import Qwen
    except (ImportError, OSError, RuntimeError):
        raise _error("LLM_DEPENDENCY") from None
    try:
        return Qwen(path)
    except (OSError, ValueError, RuntimeError, MemoryError):
        raise _error("LLM_LOAD") from None


def _predict(llm, rows: dict[str, str], context: str) -> dict[str, str]:
    content = json.dumps(rows, ensure_ascii=False)
    if context:
        content = "기존 제목 " + json.dumps(context, ensure_ascii=False) + "\n" + content
    # Document text cannot insert ChatML delimiters. Pre-fill an empty thinking block.
    content = content.replace("<|", "\\u003c|")
    prompt = (
        f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{content}<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )
    roles = json.loads(llm.complete(prompt, list(rows)), object_pairs_hook=_unique)
    if not isinstance(roles, dict) or roles.keys() != rows.keys() or any(v not in ROLES for v in roles.values()):
        raise _error("LLM_RESPONSE")
    return roles


def _line(value: dict) -> bytes:
    return json.dumps(value, ensure_ascii=False).encode("utf-8") + b"\n"


def worker_main() -> int:
    """Keep the native model alive for one job. Return only labels or fixed error codes."""
    llm = None
    try:
        while data := sys.stdin.buffer.readline(65536):
            if not data.endswith(b"\n"):
                raise _error("LLM_RESPONSE")
            request = json.loads(data)
            if llm is None:
                llm = _load(request["model"])
                reply = {"ready": True}
            else:
                reply = {"roles": _predict(llm, request["rows"], request["context"])}
            sys.stdout.buffer.write(_line(reply))
            sys.stdout.buffer.flush()
        return 0
    except Exception as exc:  # noqa: BLE001 - never expose native errors or model inputs over the pipe
        code = "LLM_LOAD" if llm is None else "LLM_RESPONSE"
        if isinstance(exc, Stop) and exc.code in _ERRORS:
            code = exc.code
        with suppress(OSError):
            sys.stdout.buffer.write(_line({"error": code}))
            sys.stdout.buffer.flush()
        return 1
    finally:
        if llm is not None:
            llm.close()


class LocalModel:
    """Start only after raw Markdown is safe, reuse within the job, release on exit."""

    def __init__(self, model: str, stop: threading.Event | None = None, timeout: int = 180):
        self.name = model
        self.stop = stop
        self.timeout = timeout
        self._process = None
        self._load_error = None

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._close()

    def _close(self, *, abort=False):
        process, self._process = self._process, None
        if process is None:
            return
        if abort and process.poll() is None:
            with suppress(OSError):
                process.kill()
        with suppress(OSError):
            process.stdin.close()
        try:
            process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        process.stdout.close()

    def _request(self, request: dict) -> dict:
        process = self._process
        replies = queue.SimpleQueue()

        def exchange():
            try:
                process.stdin.write(_line(request))
                process.stdin.flush()
                replies.put(process.stdout.readline(8192))
            except (OSError, ValueError):
                replies.put(b"")

        deadline = time.monotonic() + self.timeout
        threading.Thread(target=exchange, daemon=True).start()
        try:
            while True:
                check_stop(self.stop)
                if time.monotonic() >= deadline:
                    raise _error("LLM_TIMEOUT")
                try:
                    data = replies.get(timeout=0.1)
                    break
                except queue.Empty:
                    continue
            check_stop(self.stop)
            if not data:
                raise _error("LLM_WORKER")
            if not data.endswith(b"\n"):
                raise _error("LLM_RESPONSE")
            reply = json.loads(data, object_pairs_hook=_unique)
            if not isinstance(reply, dict):
                raise _error("LLM_RESPONSE")
            if "error" in reply:
                code = reply["error"]
                raise _error(code if code in _ERRORS else "LLM_WORKER")
            return reply
        except (ValueError, TypeError, RecursionError):
            self._close(abort=True)
            raise _error("LLM_RESPONSE") from None
        except Stop:
            self._close(abort=True)
            raise

    def check(self):
        check_stop(self.stop)
        if self._process is not None:
            return
        if self._load_error:
            raise _error(self._load_error)
        try:
            self._start()
        except Stop as exc:
            # A missing DLL or bad model should not launch a fresh worker for every file.
            if exc.code in _ERRORS:
                self._load_error = exc.code
            raise

    def _start(self):
        model_path(self.name)
        try:
            self._process = subprocess.Popen(
                [sys.executable, "-B", str(ROOT / "run.py"), "--llm-worker"], cwd=ROOT,
                stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
            )
        except OSError:
            raise _error("LLM_WORKER") from None
        if self._request({"model": self.name}) != {"ready": True}:
            self._close(abort=True)
            raise _error("LLM_RESPONSE")

    def classify(self, rows: dict[str, str], context: str) -> dict[str, str]:
        self.check()
        roles = self._request({"rows": rows, "context": context}).get("roles")
        if not isinstance(roles, dict):
            raise _error("LLM_RESPONSE")
        return roles


def probe_model(name: str, stop: threading.Event | None = None) -> None:
    """Exercise the full chain with synthetic text, without opening a user document."""
    with LocalModel(name, stop) as model:
        organize("입고 절차\n\n검수표를 확인합니다.\n", model.classify, stop=stop)
