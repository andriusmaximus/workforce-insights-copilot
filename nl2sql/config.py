"""Runtime settings for the NL2SQL agent. Limits come from env so eval runs can tighten them."""
from __future__ import annotations

import os
from dataclasses import dataclass, field

from pipeline.config import Config


def _int(name: str, default: int) -> int:
    return int(os.environ.get(name, default))


@dataclass(frozen=True)
class NL2SQLConfig:
    cfg: Config                                   # project/datasets; carries tokens() for table names
    max_bytes_billed: int = 1_000_000_000         # hard server-side cap (matches semantic.validate_bq)
    dryrun_max_bytes: int = 100_000_000           # earlier, stricter reject on the dry-run estimate.
    # BigQuery bills >= 10 MB per referenced table, so keep this well above tables x 10 MB.
    row_limit: int = 1000                         # rows returned to the caller
    summary_rows: int = 20                        # rows shown in the answer text / narration
    max_retries: int = 2                          # repair attempts after the first try
    top_k: int = 4                                # retrieved metric docs
    model: str = "qwen3.6:35b"                    # Ollama model tag (override with NL2SQL_MODEL)
    embed_model: str = "nomic-embed-text"         # Ollama embedding model (`ollama pull` it first)
    ollama_host: str = "http://localhost:11434"
    num_ctx: int = 16384                          # context window; Ollama's default would truncate the prompt
    num_predict: int = 2048                       # max generated tokens
    keep_alive: str = "30m"
    structured_output: bool = True                # send a JSON-schema `format`; auto-disabled if the model rejects it
    request_timeout: float = 600.0                # seconds; local 35B models are slow on first load
    seed: int = 7
    reader_sa: str | None = None                  # service account to impersonate for BigQuery (read-only)
    require_reader_sa: bool = False               # refuse to run as the caller's own identity
    per_role_identities: bool = False             # run each role (and vendor scope) as its own service account
    scope_param: str = "wf_scope"                 # query parameter carrying the row-scope value
    extra: dict = field(default_factory=dict)

    @property
    def tokens(self) -> dict[str, str]:
        return self.cfg.tokens()

    @property
    def curated_dataset(self) -> str:
        return self.cfg.curated.split(".")[-1]


def from_env(cfg: Config) -> NL2SQLConfig:
    e = os.environ
    return NL2SQLConfig(
        cfg=cfg,
        max_bytes_billed=_int("NL2SQL_MAX_BYTES_BILLED", 1_000_000_000),
        dryrun_max_bytes=_int("NL2SQL_DRYRUN_MAX_BYTES", 100_000_000),
        row_limit=_int("NL2SQL_ROW_LIMIT", 1000),
        summary_rows=_int("NL2SQL_SUMMARY_ROWS", 20),
        max_retries=_int("NL2SQL_MAX_RETRIES", 2),
        top_k=_int("NL2SQL_TOP_K", 4),
        model=e.get("NL2SQL_MODEL", "qwen3.6:35b"),
        embed_model=e.get("NL2SQL_EMBED_MODEL", "nomic-embed-text"),
        ollama_host=e.get("OLLAMA_HOST", "http://localhost:11434"),
        num_ctx=_int("NL2SQL_NUM_CTX", 16384),
        num_predict=_int("NL2SQL_NUM_PREDICT", 2048),
        structured_output=e.get("NL2SQL_STRUCTURED", "1") not in ("0", "false", "no"),
        request_timeout=float(e.get("NL2SQL_REQUEST_TIMEOUT", 600)),
        seed=_int("NL2SQL_SEED", 7),
        reader_sa=e.get("NL2SQL_IMPERSONATE_SA") or None,
        require_reader_sa=e.get("NL2SQL_REQUIRE_READER_SA", "0") in ("1", "true", "yes"),
        per_role_identities=e.get("NL2SQL_PER_ROLE_IDENTITIES", "1") in ("1", "true", "yes"))   # on unless "0"
