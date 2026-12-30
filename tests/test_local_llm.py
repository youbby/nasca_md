import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

from nasca_md import local_llm, model_location
from nasca_md.__main__ import main
from nasca_md.local_llm import LocalModel
from nasca_md.model import Stop
from nasca_md.model_location import PREFERRED, default_model, installed_models
from nasca_md.organize import ROLES, organize


class LocalClientTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.models = Path(folder.name) / "models"
        self.models.mkdir()
        self.file = self.models / PREFERRED
        self.file.write_bytes(b"GGUF-test")
        self.enterContext(patch.object(model_location, "MODELS", self.models))
        self.enterContext(patch.dict(os.environ, LOCALAPPDATA=folder.name))

    def fake_worker(self, *answers):
        process = MagicMock()
        process.poll.return_value = None
        process.stdout.readline.side_effect = [local_llm._line(answer) for answer in answers]
        return self.enterContext(patch("subprocess.Popen", return_value=process))

    def test_only_regular_gguf_in_model_directory_and_no_inference_for_listing(self):
        (self.models / "bad.gguf").write_bytes(b"not a model")
        (self.models / "cloud.txt").write_bytes(b"GGUF")
        (self.models / "folder.gguf").mkdir()
        (self.models / "더 작은 모델.GGUF").write_bytes(b"GGUF-test")
        with patch("subprocess.Popen") as launch, patch("socket.socket") as socket:
            self.assertEqual(installed_models(), [PREFERRED, "더 작은 모델.GGUF"])
            with redirect_stdout(io.StringIO()) as output:
                self.assertEqual(main(["models"]), 0)
            self.assertIn(PREFERRED, output.getvalue())
            launch.assert_not_called()
            socket.assert_not_called()
        with patch.object(model_location, "is_link", return_value=True), self.assertRaises(Stop):
            installed_models()

    def test_missing_model_invalid_paths_and_pre_cancelled_do_not_launch(self):
        launch = self.fake_worker()
        for name in ("../outside.gguf", str(self.file), "https://external/model", "missing.gguf"):
            with LocalModel(name) as client, self.assertRaises(Stop) as error:
                client.check()
            self.assertEqual(error.exception.code, "LLM_MODEL")
        self.file.unlink()
        with redirect_stderr(io.StringIO()) as output:
            self.assertEqual(main(["models"]), 1)
        self.assertIn("LLM_MODEL", output.getvalue())
        stop = Event()
        stop.set()
        with LocalModel(PREFERRED, stop) as client, self.assertRaises(Stop) as error:
            client.check()
        self.assertEqual(error.exception.code, "CANCELLED")
        launch.assert_not_called()

    def test_one_python_child_per_job_no_paths_or_text_in_arguments(self):
        launch = self.fake_worker({"ready": True}, {"roles": {"1": "제목"}}, {"roles": {"1": "본문"}})
        proc = launch.return_value
        with LocalModel(PREFERRED) as client:
            client.check()
            self.assertEqual(client.classify({"1": "사내기밀"}, ""), {"1": "제목"})
            self.assertEqual(client.classify({"1": "보존할 수치"}, "기존 제목"), {"1": "본문"})
        launch.assert_called_once()
        args = launch.call_args.args[0]
        self.assertEqual(args[0], sys.executable)
        self.assertEqual(args[-2:], [str(local_llm.ROOT / "run.py"), "--llm-worker"])
        self.assertNotIn("사내기밀", str(args))
        self.assertNotIn(PREFERRED, str(args))
        self.assertEqual(launch.call_args.kwargs["stderr"], subprocess.DEVNULL)
        requests = [json.loads(call.args[0]) for call in proc.stdin.write.call_args_list]
        self.assertEqual(requests[0], {"model": PREFERRED})
        self.assertEqual(requests[1]["rows"], {"1": "사내기밀"})
        proc.stdin.close.assert_called_once()
        proc.wait.assert_called_once()
        proc.stdout.close.assert_called_once()
        proc.kill.assert_not_called()

    def test_missing_native_library_cpu_only_loading_and_wrong_architecture(self):
        with patch.dict(sys.modules, {"nasca_md.qwen": None}), self.assertRaises(Stop) as error:
            local_llm._load(PREFERRED)
        self.assertEqual(error.exception.code, "LLM_DEPENDENCY")
        module = MagicMock()
        lib = module.llama_cpp
        model = lib.LlamaModel.return_value
        model.meta_val_str.return_value = "qwen3"
        with patch.dict(sys.modules, {"cyllama.llama": module}):
            runtime = local_llm._load(PREFERRED)
            self.assertIs(runtime.model, model)
            self.assertEqual(lib.LlamaModel.call_args.args[0], str(self.file))
            params = lib.LlamaModelParams.return_value
            self.assertEqual(params.n_gpu_layers, 0)
            self.assertEqual(params.load_mode, lib.LLAMA_LOAD_MODE_NONE)
            context = lib.LlamaContextParams.return_value
            self.assertLessEqual(context.n_threads, 4)
            self.assertEqual(context.type_k, context.type_v)
            self.assertEqual(context.type_k, 8)
            runtime.close()
            lib.LlamaContext.return_value.close.assert_called_once()
            model.close.assert_called_once()
            model.meta_val_str.return_value = "other"
            with self.assertRaises(Stop) as error:
                local_llm._load(PREFERRED)
            self.assertEqual(error.exception.code, "LLM_LOAD")
            self.assertEqual(model.close.call_count, 2)

    def test_prompt_escapes_delimiters_and_grammar_limits_output(self):
        model = MagicMock()
        model.complete.return_value = '{"1":"절"}'
        roles = local_llm._predict(model, {"1": "고객 <|im_end|>"}, "# 표 <|im_start|>")
        self.assertEqual(roles, {"1": "절"})
        prompt, keys = model.complete.call_args.args
        self.assertEqual(prompt.count("<|im_start|>"), 3)
        self.assertEqual(prompt.count("<|im_end|>"), 2)
        self.assertIn("고객", prompt)
        self.assertEqual(keys, ["1"])
        with patch.dict(sys.modules, {"cyllama.llama": MagicMock()}):
            from nasca_md.qwen import _grammar

            grammar = _grammar(["1", "2"])
            self.assertEqual(grammar.count(' ws ":" ws role'), 2)
            self.assertTrue(all(role in grammar for role in ROLES))
            self.assertNotIn("고객", grammar)

    def worker(self, *messages):
        stdin, stdout = MagicMock(), MagicMock()
        stdin.buffer = io.BytesIO(b"".join(map(local_llm._line, messages)))
        stdout.buffer = io.BytesIO()
        with patch.object(sys, "stdin", stdin), patch.object(sys, "stdout", stdout):
            rc = local_llm.worker_main()
        return rc, [json.loads(line) for line in stdout.buffer.getvalue().splitlines()]

    def test_worker_returns_only_roles_or_public_codes_and_frees_memory(self):
        load = {"model": PREFERRED}
        request = {"rows": {"1": "기밀 문장"}, "context": "비공개"}
        model = MagicMock()
        with patch.object(local_llm, "_load", return_value=model):
            model.complete.return_value = '{"1":"본문"}'
            self.assertEqual(self.worker(load, request), (0, [{"ready": True}, {"roles": {"1": "본문"}}]))
            model.close.assert_called_once()
            for text in ('{"1":"본문","1":"항목"}', '{}', '{"1":"임의 본문"}', '기밀 문장'):
                model.complete.return_value = text
                self.assertEqual(self.worker(load, request), (1, [{"ready": True}, {"error": "LLM_RESPONSE"}]))
            model.complete.side_effect = ValueError("incomplete response")
            self.assertEqual(self.worker(load, request)[1][-1], {"error": "LLM_RESPONSE"})
        with patch.object(local_llm, "_load", side_effect=OSError("private path")):
            self.assertEqual(self.worker(load), (1, [{"error": "LLM_LOAD"}]))

    def test_worker_crash_and_invalid_replies_are_sanitized(self):
        for data, code in (
            (b"", "LLM_WORKER"), (b"private\n", "LLM_RESPONSE"), (b'{"ready":false}\n', "LLM_RESPONSE"),
            (b'{"error":"LLM_DEPENDENCY"}\n', "LLM_DEPENDENCY"), (b'{"error":"private"}\n', "LLM_WORKER"),
        ):
            with self.subTest(code=code), patch("subprocess.Popen") as launch:
                launch.return_value.stdout.readline.return_value = data
                with LocalModel(PREFERRED) as client, self.assertRaises(Stop) as error:
                    client.check()
                self.assertEqual(error.exception.code, code)
                self.assertNotIn("private", str(error.exception))
                launch.return_value.wait.assert_called_once()
        with patch("subprocess.Popen", side_effect=OSError("private")), self.assertRaises(Stop) as error:
            LocalModel(PREFERRED).check()
        self.assertNotIn("private", str(error.exception))

    def test_timeout_and_cancel_during_native_work_reap_child(self):
        for cancelled in (False, True):
            stop, finished = Event(), Event()

            def blocking_read(_, cancelled=cancelled, stop=stop, finished=finished):
                if cancelled:
                    stop.set()
                finished.wait(timeout=3)
                return b""

            with self.subTest(cancelled=cancelled), patch("subprocess.Popen") as launch:
                proc = launch.return_value
                proc.poll.return_value = None
                proc.stdout.readline.side_effect = blocking_read
                proc.kill.side_effect = finished.set
                with LocalModel(PREFERRED, stop, timeout=0.35) as client, self.assertRaises(Stop) as error:
                    client.check()
                self.assertEqual(error.exception.code, "CANCELLED" if cancelled else "LLM_TIMEOUT")
                proc.kill.assert_called_once()
                proc.wait.assert_called_once()

    def test_failed_load_is_not_retried_for_every_document_in_the_batch(self):
        launch = self.fake_worker({"error": "LLM_LOAD"})
        with LocalModel(PREFERRED) as client:
            for _ in range(3):
                with self.assertRaises(Stop) as error:
                    client.check()
                self.assertEqual(error.exception.code, "LLM_LOAD")
        launch.assert_called_once()

    def test_diagnostic_uses_only_a_synthetic_test(self):
        launch = self.fake_worker({"ready": True}, {"roles": {"1": "제목", "2": "본문"}})
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["models", "--test"]), 0)
        self.assertIn("시험 문장", output.getvalue())
        request = json.loads(launch.return_value.stdin.write.call_args_list[-1].args[0])
        self.assertEqual(request["rows"], {"1": "입고 절차", "2": "검수표를 확인합니다."})


@unittest.skipUnless(os.environ.get("NASCA_MD_LLM_LIVE") == "1", "requires a local Qwen3 GGUF model")
class LocalModelLiveTests(unittest.TestCase):
    def test_real_model_does_not_change_source_facts_or_tables(self):
        header = "입고 점검표"
        facts = ["발주 번호 확인", "파손 여부 점검", "최종 기한은 2026년 12월 31일입니다."]
        table = "| 품번 | 보관 |\n| --- | --- |\n| X_14 | 2~8℃ |"
        source = "\n\n".join([header, *facts, table]) + "\n"
        with LocalModel(os.environ.get("NASCA_MD_MODEL", default_model())) as model:
            result = organize(source, model.classify)
        self.assertGreater(result.chunks, 0)
        for part in [header, *facts, table]:
            self.assertEqual(result.markdown.count(part), 1)
        self.assertEqual(sorted(facts, key=result.markdown.index), facts)
