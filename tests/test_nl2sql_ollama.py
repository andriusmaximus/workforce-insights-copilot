"""OllamaLLM against a local fake Ollama server (no model needed)."""
import json
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer

import pytest

from nl2sql.config import NL2SQLConfig
from nl2sql.llm import RESPONSE_SCHEMA, LLMError, OllamaLLM
from pipeline.config import Config

SEEN: list[tuple[str, dict]] = []
MODE = {"chat": "ok", "embed": "ok"}


class Fake(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        SEEN.append((self.path, body))
        if self.path == "/api/chat":
            if MODE["chat"] == "no_structured" and "format" in body:
                self.send_response(501)
                self.end_headers()
                self.wfile.write(b'{"error":"structured output is unavailable"}')
                return
            if MODE["chat"] == "500":
                self.send_response(500)
                self.end_headers()
                self.wfile.write(b'{"error":"model not found"}')
                return
            out = {"message": {"content": "<think>hmm</think>\n" + json.dumps(
                {"sql": "SELECT 1", "metrics_used": [], "assumptions": [], "refusal": None})},
                "prompt_eval_count": 120, "eval_count": 30}
        else:
            n = len(body["input"])
            out = {"embeddings": [[1.0, 0.0]] * (n - 1 if MODE["embed"] == "short" else n)}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


@pytest.fixture()
def llm():
    srv = HTTPServer(("127.0.0.1", 0), Fake)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    SEEN.clear()
    MODE.update(chat="ok", embed="ok")
    cfg = NL2SQLConfig(cfg=Config(project="p"), ollama_host=f"http://127.0.0.1:{srv.server_port}",
                       request_timeout=5)
    yield OllamaLLM(cfg), cfg
    srv.shutdown()


def test_generate_sends_schema_options_and_strips_thinking(llm):
    o, cfg = llm
    r = o.generate("SYS", "USER", RESPONSE_SCHEMA)
    path, body = SEEN[0]
    assert path == "/api/chat" and body["model"] == "qwen3.6:35b" and body["think"] is False
    assert body["stream"] is False and body["format"] == RESPONSE_SCHEMA
    assert body["options"] == {"temperature": 0.0, "seed": cfg.seed, "num_ctx": 16384, "num_predict": 2048}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]
    assert json.loads(r.text)["sql"] == "SELECT 1" and "<think>" not in r.text
    assert (r.in_tokens, r.out_tokens) == (120, 30)


def test_embedder_batches_and_validates_count(llm):
    o, cfg = llm
    v = o.embedder()(["a", "b", "c"])
    assert v.shape == (3, 2) and SEEN[0][1]["model"] == cfg.embed_model
    MODE["embed"] = "short"
    with pytest.raises(LLMError, match="returned 2 vectors"):
        o.embedder()(["a", "b", "c"])


def test_http_error_and_unreachable_server_raise_clear_errors(llm):
    o, cfg = llm
    MODE["chat"] = "500"
    with pytest.raises(LLMError, match="HTTP 500.*model not found"):
        o.generate("s", "u")
    dead = OllamaLLM(NL2SQLConfig(cfg=Config(project="p"), ollama_host="http://127.0.0.1:9",
                                  request_timeout=2))
    with pytest.raises(LLMError, match="ollama serve"):
        dead.generate("s", "u")


def test_falls_back_to_plain_prompting_when_structured_output_unavailable(llm):
    o, _ = llm
    MODE["chat"] = "no_structured"
    r = o.generate("s", "u", RESPONSE_SCHEMA)
    assert json.loads(r.text)["sql"] == "SELECT 1"
    assert "format" in SEEN[0][1] and "format" not in SEEN[1][1]        # tried, then retried without
    n = len(SEEN)
    o.generate("s", "u", RESPONSE_SCHEMA)
    assert len(SEEN) == n + 1 and "format" not in SEEN[-1][1]            # remembered: no more probing
import pytest

from nl2sql.config import NL2SQLConfig
from nl2sql.executor import reader_client
from pipeline.config import Config


def test_require_reader_sa_refuses_to_run_as_caller():
    cfg = NL2SQLConfig(cfg=Config(project="p"), require_reader_sa=True)
    with pytest.raises(RuntimeError, match="NL2SQL_IMPERSONATE_SA"):
        reader_client(cfg)
