"""Qwen3 GGUF on CPU in a private Python child. No network, model pulls or servers."""

from __future__ import annotations

import json
import os
import queue
import subprocess
import sys
import threading
import time
from contextlib import suppress
from pathlib import Path

from . import VENDOR
from .files import is_link
from .model import Stop
from .organize import ROLES, SYSTEM, check_stop, organize

ROOT = Path(__file__).resolve().parents[1]
MODELS = ROOT / "models"
_PREFERRED = "Qwen3-4B-Q4_K_M.gguf"
_ERRORS = {
    "LLM_MODEL": "run.py 옆 models 폴더에 승인된 Qwen3 GGUF 파일을 넣고 모델 확인을 누르세요.",
    "LLM_DEPENDENCY": "llama-cpp-python과 CPU 라이브러리를 불러올 수 없습니다. Python 버전과 패키지를 확인하세요.",
    "LLM_LOAD": "모델을 불러올 수 없습니다. Qwen3 GGUF 파일, CPU 호환성과 여유 메모리를 확인하세요.",
    "LLM_WORKER": "모델 작업을 실행하지 못했습니다. Python 하위 프로세스 및 DLL 실행 권한과 CPU를 확인하세요.",
    "LLM_TIMEOUT": "로컬 모델 응답 시간이 초과됐습니다. 여유 메모리와 모델 크기를 확인하세요.",
    "LLM_RESPONSE": "로컬 모델의 줄별 분류 결과를 확인할 수 없습니다. 정리본을 저장하지 않았습니다.",
}


def _error(code: str) -> Stop:
    return Stop(code, _ERRORS[code])


def _model_files() -> list[str]:
    try:
        if is_link(MODELS):
            return []
        return sorted(
            path.name for path in MODELS.iterdir()
            if path.suffix.lower() == ".gguf" and not is_link(path) and path.is_file()
        )
    except OSError:
        return []


def _default_model() -> str:
    names = _model_files()
    return _PREFERRED if not names or _PREFERRED in names else names[0]


DEFAULT_MODEL = _default_model()


def _valid_header(path: Path) -> bool:
    try:
        with path.open("rb") as file:
            return file.read(4) == b"GGUF"
    except OSError:
        return False


def installed_models() -> list[str]:
    names = [name for name in _model_files() if _valid_header(MODELS / name)]
    if not names:
        raise _error("LLM_MODEL")
    return sorted(names, key=lambda name: (name != DEFAULT_MODEL, name))


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("duplicate field")
    return result


def _load(name: str):
    if name not in installed_models():
        raise _error("LLM_MODEL")
    try:
        from llama_cpp import GGML_TYPE_Q8_0, Llama
    except (ImportError, OSError, RuntimeError):
        raise _error("LLM_DEPENDENCY") from None

    threads = min(4, os.cpu_count() or 2)
    # Windows CPU weight repacking can leave both the mapping and the working
    # copy resident. Read directly and use an 8-bit KV cache on 8 GB desktops.
    llm = Llama(
        model_path=str(MODELS / name), n_ctx=4096, n_batch=128, n_threads=threads,
        n_threads_batch=threads, n_gpu_layers=0, use_mmap=False, seed=42, verbose=False,
        flash_attn=True, type_k=GGML_TYPE_Q8_0, type_v=GGML_TYPE_Q8_0,
    )
    if llm.metadata.get("general.architecture") != "qwen3":
        llm.close()
        raise _error("LLM_LOAD")
    return llm


def _predict(llm, rows: dict[str, str], context: str) -> dict[str, str]:
    from llama_cpp import LlamaGrammar

    schema = {
        "type": "object",
        "properties": {key: {"type": "string", "enum": list(ROLES)} for key in rows},
        "required": list(rows), "additionalProperties": False,
    }
    grammar = LlamaGrammar.from_json_schema(json.dumps(schema, ensure_ascii=False), verbose=False)
    content = json.dumps(rows, ensure_ascii=False)
    if context:
        content = "기존 제목 " + json.dumps(context, ensure_ascii=False) + "\n" + content
    # Document text cannot insert ChatML delimiters. Pre-fill an empty thinking block.
    content = content.replace("<|", "\\u003c|")
    prompt = (
        f"<|im_start|>system\n{SYSTEM}<|im_end|>\n<|im_start|>user\n{content}<|im_end|>\n"
        "<|im_start|>assistant\n<think>\n\n</think>\n\n"
    )
    choice = llm.create_completion(
        prompt=prompt, grammar=grammar, temperature=0, max_tokens=512, stop=["<|im_end|>"], seed=42,
    )["choices"][0]
    if choice["finish_reason"] != "stop":
        raise _error("LLM_RESPONSE")
    roles = json.loads(choice["text"], object_pairs_hook=_unique)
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
        if self.name not in installed_models():
            raise _error("LLM_MODEL")
        args = [sys.executable, "-B"]
        if (VENDOR / "llama_cpp").is_dir():
            args.append("-S")
        try:
            self._process = subprocess.Popen(
                [*args, str(ROOT / "run.py"), "--llm-worker"], cwd=ROOT,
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
