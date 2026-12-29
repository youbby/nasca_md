import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from threading import Event
from unittest.mock import MagicMock, patch

from nasca_md import local_llm
from nasca_md.__main__ import main
from nasca_md.local_llm import DEFAULT_MODEL, LocalModel, installed_models
from nasca_md.model import Stop
from nasca_md.organize import organize

MODEL = {
    "name": DEFAULT_MODEL, "size": 2000, "capabilities": ["completion"],
    "details": {"format": "gguf", "family": "qwen3"},
}
INFO = {**MODEL, "model_info": {"general.architecture": "qwen3"}}


def _reply(data, code=200):
    reply = MagicMock()
    reply.__enter__.return_value = reply
    reply.status = code
    reply.read.return_value = data if isinstance(data, bytes) else json.dumps(data).encode()
    return reply


def _answer(content, reason="stop"):
    return _reply({"done": True, "done_reason": reason, "message": {"content": content}})


class LocalClientTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        bundle = patch.object(local_llm, "BUNDLE", Path(tmp.name) / "llm")
        bundle.start()
        self.addCleanup(bundle.stop)
        connection = patch("nasca_md.local_llm.http.client.HTTPConnection")
        self.http = connection.start()
        self.addCleanup(connection.stop)
        self.server = self.http.return_value
        self.tags = _reply({"models": [MODEL]})

    def test_loopback_only_no_proxy_redirect_tools_or_download(self):
        self.server.getresponse.side_effect = [self.tags, _reply(INFO), _answer('{"1":"제목"}')]
        with (
            patch.dict(os.environ, {"HTTP_PROXY": "http://example.invalid", "OLLAMA_HOST": "example.invalid"}),
            LocalModel(DEFAULT_MODEL) as client,
        ):
            text = organize("검수 지침\n", client.classify)
        self.assertEqual(text.markdown, "# 검수 지침\n")
        for call in self.http.call_args_list:
            self.assertEqual(call.args[:2], ("127.0.0.1", 11434))
        calls = self.server.request.call_args_list
        self.assertEqual([c.args[1] for c in calls], ["/api/tags", "/api/show", "/api/chat"])
        self.assertNotIn("검수", str(calls[:2]))
        request = json.loads(calls[2].args[2])
        self.assertNotIn("tools", request)
        self.assertFalse(request["think"])
        self.assertFalse(request["stream"])
        self.assertEqual(request["options"]["num_gpu"], 0)
        self.assertEqual(request["options"]["num_ctx"], 4096)
        self.assertEqual(request["format"]["required"], ["1"])
        self.assertFalse(request["format"]["additionalProperties"])
        self.assertEqual(self.server.close.call_count, 3)

    def test_filter_unavailable_embedders_and_cloud_models(self):
        self.server.getresponse.return_value = _reply({"models": [
            MODEL, {**MODEL, "name": "other:1b"}, {**MODEL, "name": "other:cloud"},
            {**MODEL, "name": "remote", "remote_host": "elsewhere"},
            {**MODEL, "name": "other", "remote_model": "llm"},
            {**MODEL, "name": "embed", "capabilities": ["embedding"]},
            {**MODEL, "name": "bad", "size": 0}, {**MODEL, "name": "x", "details": None},
        ]})
        self.assertEqual(installed_models(), [DEFAULT_MODEL, "other:1b"])
        with LocalModel("missing") as client, self.assertRaises(Stop) as error:
            client.classify({"1": "원문"}, "")
        self.assertEqual(error.exception.code, "LLM_MODEL")
        self.assertTrue(all(c.args[1] == "/api/tags" for c in self.server.request.call_args_list))

    def test_cloud_alias_or_unspecified_model_info_never_receives_text(self):
        for info in ({**INFO, "remote_host": "proxy"}, {**INFO, "remote_model": "alias"}, MODEL):
            self.server.reset_mock()
            self.server.getresponse.side_effect = [self.tags, _reply(info)]
            with LocalModel(DEFAULT_MODEL) as client, self.assertRaises(Stop) as error:
                client.classify({"1": "회사 기밀"}, "")
            self.assertEqual(error.exception.code, "LLM_REMOTE")
            self.assertEqual(self.server.request.call_count, 2)
            self.assertNotIn("회사 기밀", repr(self.server.request.call_args_list))

    def test_bad_redirect_partial_and_duplicate_key_responses_are_rejected(self):
        for answer in (
            _reply({"error": "private content"}, 307), _reply(b"\xff"), _reply({"done": False}),
            _answer('{"1":"제목"}', reason="length"), _answer('{"1":"제목","1":"본문"}'),
            _answer("private content"), _answer('{"1":"private content"}'),
        ):
            self.server.getresponse.side_effect = [self.tags, _reply(INFO), answer]
            with LocalModel(DEFAULT_MODEL) as model, self.assertRaises(Stop) as error:
                organize("비공개", model.classify)
            self.assertNotIn("private content", str(error.exception))

    def test_offline_and_timeout_messages_hide_native_details(self):
        for exc, code in ((TimeoutError("private"), "LLM_TIMEOUT"), (OSError("private"), "LLM_OFFLINE")):
            self.server.connect.side_effect = exc
            with self.assertRaises(Stop) as error:
                installed_models()
            self.assertEqual(error.exception.code, code)
            self.assertNotIn("private", str(error.exception))

    def test_pre_cancelled_and_incomplete_bundle_never_connect(self):
        stop = Event()
        stop.set()
        with LocalModel(DEFAULT_MODEL, stop) as client, self.assertRaises(Stop) as error:
            client.check()
        self.assertEqual(error.exception.code, "CANCELLED")
        local_llm.BUNDLE.mkdir()
        with self.assertRaises(Stop) as error:
            installed_models()
        self.assertEqual(error.exception.code, "LLM_BUNDLE")
        self.http.assert_not_called()

    def test_diagnostic_uses_only_a_synthetic_test(self):
        self.server.getresponse.side_effect = [self.tags, _reply(INFO), _answer('{"1":"제목","2":"본문"}')]
        with redirect_stdout(io.StringIO()) as output:
            self.assertEqual(main(["models", "--test", DEFAULT_MODEL]), 0)
        self.assertIn("시험 문장", output.getvalue())


@unittest.skipUnless(os.environ.get("NASCA_MD_LLM_LIVE") == "1", "requires an installed local Ollama model")
class LocalModelLiveTests(unittest.TestCase):
    def test_real_model_does_not_change_source_facts_or_tables(self):
        header = "입고 점검표"
        facts = ["발주 번호 확인", "파손 여부 점검", "최종 기한은 2026년 12월 31일입니다."]
        table = "| 품번 | 보관 |\n| --- | --- |\n| X_14 | 2~8℃ |"
        source = "\n\n".join([header, *facts, table]) + "\n"
        with LocalModel(os.environ.get("NASCA_MD_MODEL", DEFAULT_MODEL)) as model:
            result = organize(source, model.classify)
        self.assertGreater(result.chunks, 0)
        for part in [header, *facts, table]:
            self.assertEqual(result.markdown.count(part), 1)
        self.assertEqual(sorted(facts, key=result.markdown.index), facts)
