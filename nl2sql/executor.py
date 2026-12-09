"""Query execution with cost controls. A dry run comes first (cheap repair signal + bytes estimate),
then the real run with `maximum_bytes_billed`, a row cap and job labels.

Identity: `client_for_role(role)` lets component 4 run each role under its own read-only principal
(dataViewer on the curated dataset only + jobUser). Set NL2SQL_IMPERSONATE_SA to run every query as
that read-only service account (see nl2sql/setup_reader_sa.sh); without it the caller's ADC is used,
which in development is the developer's own identity and is NOT read-only.
"""
from __future__ import annotations

import datetime as dt
import decimal
import re
from dataclasses import dataclass, field
from typing import Any, Callable, Protocol

from nl2sql.config import NL2SQLConfig
from nl2sql.models import E_ACCESS, E_BQ, E_INFRA


def reader_client(cfg: NL2SQLConfig):
    """BigQuery client for query execution. With `reader_sa` set, impersonates that read-only
    service account (no key files; the caller needs serviceAccountTokenCreator on it)."""
    from google.cloud import bigquery
    if not cfg.reader_sa:
        if cfg.require_reader_sa:
            raise RuntimeError("NL2SQL_REQUIRE_READER_SA is set but NL2SQL_IMPERSONATE_SA is not")
        from pipeline import bq
        return bq.client(cfg.cfg)
    import google.auth
    from google.auth import impersonated_credentials
    scopes = ["https://www.googleapis.com/auth/bigquery"]
    source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds = impersonated_credentials.Credentials(source_credentials=source, target_principal=cfg.reader_sa,
                                                 target_scopes=scopes, lifetime=3600)
    return bigquery.Client(project=cfg.cfg.project, credentials=creds, location=cfg.cfg.location)


def principal_client(cfg: NL2SQLConfig, principal: str):
    """BigQuery client impersonating one per-role (or per-vendor) service account. No key files."""
    from google.cloud import bigquery
    import google.auth
    from google.auth import impersonated_credentials
    sa = f"{principal}@{cfg.cfg.project}.iam.gserviceaccount.com"
    source, _ = google.auth.default(scopes=["https://www.googleapis.com/auth/cloud-platform"])
    creds = impersonated_credentials.Credentials(source_credentials=source, target_principal=sa,
                                                 target_scopes=["https://www.googleapis.com/auth/bigquery"],
                                                 lifetime=3600)
    return bigquery.Client(project=cfg.cfg.project, credentials=creds, location=cfg.cfg.location)


class ExecError(Exception):
    """`message` is safe to show the model and the user. `raw` is the unsanitised backend text and may
    name hidden columns or policy tags: it goes only to the restricted audit record."""

    def __init__(self, code: str, message: str, repairable: bool, raw: str = ""):
        super().__init__(message)
        self.code, self.message, self.repairable, self.raw = code, message, repairable, raw

    def text(self) -> str:
        return f"{self.code}: {self.message}"


@dataclass
class ExecResult:
    columns: list[str]
    rows: list[dict]
    bytes_processed: int = 0
    job_id: str = ""
    types: list[str] = field(default_factory=list)   # BigQuery field types, parallel to columns


class Executor(Protocol):
    def dry_run(self, sql: str, params: dict[str, Any], role: str, scope: str | None = None) -> int: ...
    def run(self, sql: str, params: dict[str, Any], role: str, request_id: str,
            scope: str | None = None) -> ExecResult: ...


def jsonable(v: Any) -> Any:
    if isinstance(v, (dt.date, dt.datetime)):
        return v.isoformat()
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, (list, tuple)):
        return [jsonable(x) for x in v]
    if isinstance(v, dict):
        return {k: jsonable(x) for k, x in v.items()}
    return v


def _label(s: str) -> str:
    return re.sub(r"[^a-z0-9_-]", "-", s.lower())[:60]


class BigQueryExecutor:
    def __init__(self, cfg: NL2SQLConfig, client_for_role: Callable[[str], Any] | None = None, model=None):
        self.cfg = cfg
        self._client_for_role = client_for_role
        self._model = model
        self._default = None
        self._by_principal: dict[str, Any] = {}

    def principal_for(self, role: str, scope: str | None) -> str | None:
        """Service account id this request runs as, or None when per-role identities are off."""
        if not self.cfg.per_role_identities:
            return None
        if self._model is None:
            from semantic import load
            self._model = load()
        return self._model.roles[role].principal_for(scope)          # ValueError on a bad scope

    def _client(self, role: str, scope: str | None = None):
        if self._client_for_role:
            return self._client_for_role(role)
        pid = self.principal_for(role, scope)
        if pid:                                       # one identity per role (and per vendor scope)
            if pid not in self._by_principal:
                self._by_principal[pid] = principal_client(self.cfg, pid)
            return self._by_principal[pid]
        if self._default is None:
            self._default = reader_client(self.cfg)
        return self._default

    def _config(self, params: dict[str, Any], dry: bool, labels: dict[str, str] | None = None):
        from google.cloud import bigquery
        return bigquery.QueryJobConfig(
            dry_run=dry, use_query_cache=not dry, labels=labels or {},
            maximum_bytes_billed=self.cfg.max_bytes_billed,
            query_parameters=[bigquery.ScalarQueryParameter(k, "STRING", str(v)) for k, v in params.items()])

    @staticmethod
    def _wrap(ex: Exception) -> ExecError:
        from google.api_core import exceptions as gex
        raw = (getattr(ex, "message", None) or str(ex)).splitlines()[0][:300]
        if isinstance(ex, gex.Forbidden) and re.search(r"policy tag|row access polic|fine-grained|full access", str(ex), re.I):
            # The backend text names the protected column or tag; never let it reach the model or the user.
            return ExecError(E_ACCESS, "the data layer denied access to data this role may not read",
                             repairable=False, raw=raw)
        if isinstance(ex, gex.BadRequest) and re.search(r"row access polic", str(ex), re.I):
            return ExecError(E_ACCESS, "the data layer denied access to data this role may not read",
                             repairable=False, raw=raw)
        if isinstance(ex, gex.BadRequest):
            return ExecError(E_BQ, raw, repairable=True, raw=raw)  # syntax / unknown column / bytes cap
        return ExecError(E_INFRA, raw, repairable=False, raw=raw)

    def dry_run(self, sql: str, params: dict[str, Any], role: str, scope: str | None = None) -> int:
        try:
            job = self._client(role, scope).query(sql, job_config=self._config(params, dry=True))
            return int(job.total_bytes_processed or 0)
        except Exception as ex:                                  # noqa: BLE001
            raise self._wrap(ex) from ex

    def run(self, sql: str, params: dict[str, Any], role: str, request_id: str,
            scope: str | None = None) -> ExecResult:
        labels = {"app": "nl2sql", "role": _label(role), "request_id": _label(request_id)}
        try:
            job = self._client(role, scope).query(sql, job_config=self._config(params, False, labels))
            it = job.result(max_results=self.cfg.row_limit, timeout=120)
            cols = [f.name for f in it.schema]
            rows = [{c: jsonable(r[c]) for c in cols} for r in it]
            return ExecResult(columns=cols, rows=rows, bytes_processed=int(job.total_bytes_processed or 0),
                              job_id=str(job.job_id or ""), types=[str(f.field_type) for f in it.schema])
        except Exception as ex:                                  # noqa: BLE001
            raise self._wrap(ex) from ex


@dataclass
class FakeExecutor:
    """Scripted executor for tests. `dry_bytes` is returned by every dry run; `results` are consumed
    by run() in order (an ExecError instance is raised instead of returned)."""
    results: list[Any] = field(default_factory=list)
    dry_bytes: int = 1_000
    dry_errors: list[ExecError | None] = field(default_factory=list)
    dry_calls: list[tuple] = field(default_factory=list)
    run_calls: list[tuple] = field(default_factory=list)

    def dry_run(self, sql, params, role, scope=None):
        self.dry_calls.append((sql, params, role, scope))
        if self.dry_errors:
            err = self.dry_errors.pop(0)
            if err:
                raise err
        return self.dry_bytes

    def run(self, sql, params, role, request_id, scope=None):
        self.run_calls.append((sql, params, role, request_id, scope))
        r = self.results.pop(0) if self.results else ExecResult(["n"], [{"n": 1}], self.dry_bytes)
        if isinstance(r, Exception):
            raise r
        return r
