"""LLM + embedding adapters. The agent only sees the `LLM` protocol, so providers stay swappable
for the model A/B. The local Ollama adapter uses only the standard library (plain HTTP)."""
from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from typing import Callable, Protocol

import numpy as np

from nl2sql.config import NL2SQLConfig
from nl2sql.models import LLMResult

# JSON Schema for the agent's output contract; Ollama constrains decoding to it (`format`).
RESPONSE_SCHEMA = {
    "type": "object",
    "properties": {
        "sql": {"type": ["string", "null"]},
        "metrics_used": {"type": "array", "items": {"type": "string"}},
        "assumptions": {"type": "array", "items": {"type": "string"}},
        "refusal": {"type": ["string", "null"]},
    },
    "required": ["sql", "metrics_used", "assumptions", "refusal"],
}
_THINK = re.compile(r"<think>.*?</think>", re.S)


class LLM(Protocol):
    def generate(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult: ...


class LLMError(RuntimeError):
    pass


class OllamaLLM:
    def __init__(self, cfg: NL2SQLConfig):
        self.cfg = cfg
        self.host = cfg.ollama_host.rstrip("/")
        self._structured = cfg.structured_output

    def _post(self, path: str, body: dict) -> dict:
        req = urllib.request.Request(self.host + path, data=json.dumps(body).encode(),
                                     headers={"Content-Type": "application/json"})
        try:
            with urllib.request.urlopen(req, timeout=self.cfg.request_timeout) as r:
                return json.loads(r.read())
        except urllib.error.HTTPError as ex:
            detail = ex.read().decode(errors="replace")[:300]
            raise LLMError(f"ollama {path} HTTP {ex.code}: {detail}") from ex
        except (urllib.error.URLError, TimeoutError, ConnectionError) as ex:
            raise LLMError(f"cannot reach Ollama at {self.host} ({ex}); is `ollama serve` running?") from ex

    def generate(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        body = {
            "model": self.cfg.model, "stream": False, "think": False,   # no reasoning text in the output
            "keep_alive": self.cfg.keep_alive,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "options": {"temperature": 0.0, "seed": self.cfg.seed, "num_ctx": self.cfg.num_ctx,
                        "num_predict": self.cfg.num_predict},
        }
        t0 = time.monotonic()
        if json_schema and self._structured:
            body["format"] = json_schema
            try:
                r = self._post("/api/chat", body)
            except LLMError as ex:
                if "structured output is unavailable" not in str(ex):
                    raise
                self._structured = False            # this model/build cannot constrain decoding
                del body["format"]
                r = self._post("/api/chat", body)
        else:
            r = self._post("/api/chat", body)
        text = _THINK.sub("", (r.get("message") or {}).get("content") or "").strip()
        return LLMResult(text=text, in_tokens=int(r.get("prompt_eval_count") or 0),
                         out_tokens=int(r.get("eval_count") or 0), latency_s=time.monotonic() - t0)

    def embedder(self) -> Callable[[list[str]], np.ndarray]:
        def embed(texts: list[str]) -> np.ndarray:
            r = self._post("/api/embed", {"model": self.cfg.embed_model, "input": texts,
                                          "keep_alive": self.cfg.keep_alive})
            vecs = r.get("embeddings") or []
            if len(vecs) != len(texts):
                raise LLMError(f"embedding model {self.cfg.embed_model!r} returned {len(vecs)} vectors "
                               f"for {len(texts)} texts")
            return np.array(vecs, dtype=float)
        return embed


class FakeLLM:
    """Scripted responses for tests: each generate() pops the next item (str or LLMResult)."""

    def __init__(self, responses: list[str | LLMResult]):
        self.responses = list(responses)
        self.calls: list[tuple[str, str]] = []

    def generate(self, system: str, user: str, json_schema: dict | None = None) -> LLMResult:
        self.calls.append((system, user))
        if not self.responses:
            raise AssertionError("FakeLLM: no scripted response left")
        r = self.responses.pop(0)
        return r if isinstance(r, LLMResult) else LLMResult(text=r, in_tokens=10, out_tokens=5)
