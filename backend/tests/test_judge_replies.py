"""A judge reply that cannot be understood must never be stored as a pass."""

import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from uuid import uuid4

import pytest

from app.config import Settings
from app.services import judge_llm


@pytest.fixture
def judge(monkeypatch):
    """Run the judge against a local model server that answers with the given text. It needs no key."""
    reply = {}

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self):
            self.rfile.read(int(self.headers["Content-Length"]))
            body = json.dumps({
                "choices": [{"index": 0, "message": {"role": "assistant", "content": reply["text"]}, "finish_reason": "stop"}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 5, "total_tokens": 15},
            }).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
    settings = Settings(JUDGE_LLM_API_KEY=None, OPENAI_BASE_URL=f"http://127.0.0.1:{server.server_port}/v1")
    monkeypatch.setattr(judge_llm, "get_settings", lambda: settings)

    async def ask(text):
        reply["text"] = text
        return await judge_llm.evaluate_with_llm(uuid4(), "send", "tool_call", {"to": "a"}, {"ok": True})

    yield ask
    server.shutdown()
    server.server_close()


@pytest.mark.parametrize(
    "said, stored",
    [("pass", "pass"), ("PASSED", "pass"), ("warn", "warning"), ("fail", "failure"), ("Failed", "failure"), ("failure", "failure")],
)
async def test_common_spellings_are_understood(judge, said, stored):
    assert (await judge(json.dumps({"verdict": said, "score": 0.5}))).verdict == stored


@pytest.mark.parametrize("text", ['{"verdict": "maybe"}', '{"score": 0.9}', '{"verdict": null}', "[]", "not json"])
async def test_unclear_reply_is_an_error_not_a_pass(judge, text):
    result = await judge(text)
    assert result.verdict == "error"
    assert result.score is None


async def test_missing_score_is_left_empty(judge):
    assert (await judge('{"verdict": "pass"}')).score is None


async def test_unusable_score_does_not_discard_the_verdict(judge):
    result = await judge('{"verdict": "fail", "score": "low"}')
    assert (result.verdict, result.score) == ("failure", None)


async def test_without_a_judge_model_nothing_claims_to_be_one(monkeypatch):
    monkeypatch.setattr(judge_llm, "get_settings", lambda: Settings(JUDGE_LLM_API_KEY=None))
    result = await judge_llm.evaluate_with_llm(uuid4(), "send", "tool_call", {"to": "a"}, {"ok": True})
    assert result.evaluator_model == "built-in rules"
    assert result.score is None
    assert not [key for key in result.details if "token" in key]
