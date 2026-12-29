"""Offline Ollama client. No URLs from documents, HTTP proxies, redirects or model pulls."""

from __future__ import annotations

import http.client
import json
import os
import re
import socket
import subprocess
import threading
import time
from contextlib import ExitStack, contextmanager, suppress
from pathlib import Path

from .model import Stop
from .organize import ROLES, SYSTEM, check_stop

BUNDLE = Path(__file__).resolve().parents[1] / "llm"
_HOST = "127.0.0.1"
_PORT = 11434
_MAX_REPLY = 2 * 1024 * 1024
_MODEL = re.compile(r"[\w.-]+(?:/[\w.-]+)*(?::[\w.-]+)?", re.ASCII)


def _default_model():
    try:
        name = (BUNDLE / "model.txt").read_text(encoding="utf-8").strip()
        if _MODEL.fullmatch(name) and "cloud" not in name.casefold():
            return name
    except (OSError, UnicodeError):
        pass
    return "qwen3:4b"


DEFAULT_MODEL = _default_model()


def _error() -> Stop:
    return Stop("LLM_RESPONSE", "로컬 모델 응답을 확인할 수 없습니다. 모델과 실행 환경을 확인하세요.")


def _unique(items):
    result = dict(items)
    if len(items) != len(result):
        raise ValueError("duplicate field")
    return result


@contextmanager
def _interruptible(sock, stop):
    """Interrupt a slow CPU generation without waiting for the full read timeout."""
    if stop is None:
        yield
        return
    done = threading.Event()

    def watch():
        while not done.wait(0.15):
            if stop.is_set():
                with suppress(OSError):
                    sock.shutdown(socket.SHUT_RDWR)
                return

    thread = threading.Thread(target=watch, daemon=True)
    thread.start()
    try:
        yield
    finally:
        done.set()
        thread.join()
        check_stop(stop)


def _request(port, path, body=None, *, timeout=5, stop=None):
    check_stop(stop)
    connection = http.client.HTTPConnection(_HOST, port, timeout=timeout)
    try:
        data = json.dumps(body, ensure_ascii=False).encode("utf-8") if body is not None else None
        connection.connect()
        with _interruptible(connection.sock, stop):
            connection.request("POST" if data else "GET", path, data, {"Content-Type": "application/json"})
            with connection.getresponse() as response:
                if response.status != 200:
                    raise Stop("LLM_REQUEST", "로컬 모델 요청에 실패했습니다. 모델과 사용 가능한 메모리를 확인하세요.")
                payload = response.read(_MAX_REPLY + 1)
        if len(payload) > _MAX_REPLY:
            raise _error()
        value = json.loads(payload)
        if not isinstance(value, dict) or value.get("error"):
            raise _error()
        return value
    except TimeoutError:
        raise Stop("LLM_TIMEOUT", "로컬 모델 응답 시간이 초과됐습니다. 더 작은 모델로 다시 시도하세요.") from None
    except (OSError, http.client.HTTPException):
        raise Stop("LLM_OFFLINE", "이 PC의 Ollama에 연결할 수 없습니다. 로컬 모델 확인을 실행하세요.") from None
    except (ValueError, RecursionError):
        raise _error() from None
    finally:
        connection.close()


def _local(name, info):
    if not isinstance(name, str) or not _MODEL.fullmatch(name) or "cloud" in name.casefold():
        return False
    if info.get("remote_host") or info.get("remote_model"):
        return False
    details = info.get("details") or {}
    capabilities = info.get("capabilities")
    return (
        isinstance(details, dict) and details.get("format") in ("gguf", "safetensors")
        and (capabilities is None or (isinstance(capabilities, list) and "completion" in capabilities))
    )


def _models(port):
    models = _request(port, "/api/tags").get("models")
    if not isinstance(models, list):
        raise _error()
    names = []
    for item in models:
        if not isinstance(item, dict):
            continue
        name = item.get("name") or item.get("model")
        if _local(name, item) and isinstance(item.get("size"), int) and item["size"] > 0:
            names.append(name)
    if not names:
        raise Stop("LLM_MODEL", "설치된 로컬 생성 모델이 없습니다. 승인된 모델 파일을 준비하세요.")
    return sorted(set(names), key=lambda name: (name != DEFAULT_MODEL, name))


@contextmanager
def _owned_processes(process):
    """Reap only the private Windows server and the model runners it starts."""
    if os.name != "nt":
        yield
        return
    try:
        import win32api
        import win32con
        import win32event
        import win32job
    except ImportError:
        yield
        return
    job = win32job.CreateJobObject(None, "")
    try:
        limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
        limits["BasicLimitInformation"]["LimitFlags"] |= win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
        access = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
        handle = win32api.OpenProcess(access, False, process.pid)
        try:
            win32job.AssignProcessToJobObject(job, handle)
        finally:
            handle.Close()
    except win32api.error:
        job.Close()
        # Some managed desktops already run Python in a restrictive Windows job.
        yield
        return
    try:
        yield
    finally:
        with ExitStack() as handles:
            handles.callback(job.Close)
            runners = []
            for pid in win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList):
                with suppress(win32api.error):
                    runner = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
                    handles.callback(runner.Close)
                    runners.append(runner)
            win32job.TerminateJobObject(job, 0)
            for runner in runners:
                win32event.WaitForSingleObject(runner, 5000)


@contextmanager
def server(stop=None):
    """Use an approved private CPU bundle if present, otherwise the local installation."""
    if not BUNDLE.exists():
        yield _PORT
        return
    exe = BUNDLE / "ollama.exe"
    models = BUNDLE / "models"
    if not exe.is_file() or not models.is_dir():
        raise Stop("LLM_BUNDLE", "llm 폴더의 ollama.exe, lib, models 구성을 확인하세요.")
    with socket.socket() as listener:
        listener.bind((_HOST, 0))
        port = listener.getsockname()[1]
    env = {
        **os.environ, "OLLAMA_HOST": f"{_HOST}:{port}", "OLLAMA_MODELS": str(models), "OLLAMA_NO_CLOUD": "1",
        "OLLAMA_NUM_PARALLEL": "1", "OLLAMA_MAX_LOADED_MODELS": "1", "OLLAMA_CONTEXT_LENGTH": "4096",
        "OLLAMA_DEBUG": "0",
    }
    check_stop(stop)
    try:
        process = subprocess.Popen(
            [str(exe), "serve"], cwd=BUNDLE, env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
    except OSError:
        raise Stop("LLM_BUNDLE", "로컬 Ollama 실행 파일의 경로와 사내 실행 권한을 확인하세요.") from None
    try:
        with _owned_processes(process):
            deadline = time.monotonic() + 20
            while process.poll() is None and time.monotonic() < deadline:
                check_stop(stop)
                try:
                    _request(port, "/api/version", timeout=1)
                    break
                except Stop:
                    time.sleep(0.15)
            else:
                raise Stop("LLM_BUNDLE", "오프라인 Ollama를 시작할 수 없습니다. 실행 환경을 확인하세요.")
            yield port
    finally:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()


def installed_models() -> list[str]:
    with server() as port:
        return _models(port)


class LocalModel:
    """One server per job. Start it only after the first raw file is safe."""

    def __init__(self, model: str, stop: threading.Event | None = None, timeout: int = 180):
        self.name = model
        self.stop = stop
        self.timeout = timeout
        self._stack = ExitStack()
        self._port = None
        self._ready = False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self._stack.close()
        self._port = None
        self._ready = False

    def check(self):
        check_stop(self.stop)
        if self._ready:
            return
        if self._port is None:
            self._port = self._stack.enter_context(server(self.stop))
        if self.name not in _models(self._port):
            raise Stop("LLM_MODEL", "선택한 모델이 이 PC에 없습니다. 모델 확인 후 설치된 모델을 선택하세요.")
        info = _request(self._port, "/api/show", {"model": self.name}, stop=self.stop)
        if not _local(self.name, info) or not info.get("model_info"):
            raise Stop("LLM_REMOTE", "이 PC에 가중치가 있는 로컬 생성 모델만 사용할 수 있습니다.")
        self._ready = True

    def classify(self, rows: dict[str, str], context: str) -> dict[str, str]:
        self.check()
        schema = {
            "type": "object",
            "properties": {key: {"type": "string", "enum": list(ROLES)} for key in rows},
            "required": list(rows), "additionalProperties": False,
        }
        content = json.dumps(rows, ensure_ascii=False)
        if context:
            content = "기존 제목 " + json.dumps(context, ensure_ascii=False) + "\n" + content
        body = {
            "model": self.name, "stream": False, "think": False, "format": schema, "keep_alive": "1m",
            "messages": [{"role": "system", "content": SYSTEM}, {"role": "user", "content": content}],
            "options": {
                "temperature": 0, "seed": 42, "num_ctx": 4096, "num_predict": 512,
                "num_thread": min(4, os.cpu_count() or 2), "num_gpu": 0,
            },
        }
        reply = _request(self._port, "/api/chat", body, timeout=self.timeout, stop=self.stop)
        if reply.get("done") is not True or reply.get("done_reason") != "stop":
            raise _error()
        try:
            return json.loads(reply["message"]["content"], object_pairs_hook=_unique)
        except (ValueError, KeyError, TypeError, RecursionError):
            raise _error() from None
