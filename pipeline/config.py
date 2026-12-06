"""Runtime configuration, read from environment variables so the same code runs
locally (python -m pipeline.run_local) and inside the Airflow container."""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent


@dataclass(frozen=True)
class Config:
    project: str
    location: str = "US"
    prefix: str = "wf_"          # keeps our datasets apart from anything else in the project
    data_dir: Path = ROOT / "data" / "raw"
    sql_dir: Path = ROOT / "sql"

    @property
    def raw(self) -> str:
        return f"{self.project}.{self.prefix}raw"

    @property
    def staging(self) -> str:
        return f"{self.project}.{self.prefix}staging"

    @property
    def curated(self) -> str:
        return f"{self.project}.{self.prefix}curated"

    @property
    def ops(self) -> str:
        return f"{self.project}.{self.prefix}ops"

    def tokens(self) -> dict[str, str]:
        return {"project": self.project, "raw": self.raw, "staging": self.staging,
                "curated": self.curated, "ops": self.ops}


def load_config() -> Config:
    project = os.environ.get("GCP_PROJECT") or os.environ.get("GOOGLE_CLOUD_PROJECT")
    if not project:
        raise RuntimeError("Set GCP_PROJECT (or GOOGLE_CLOUD_PROJECT) to your GCP project id.")
    kwargs: dict = {"project": project}
    if os.environ.get("BQ_LOCATION"):
        kwargs["location"] = os.environ["BQ_LOCATION"]
    if "BQ_DATASET_PREFIX" in os.environ:
        kwargs["prefix"] = os.environ["BQ_DATASET_PREFIX"]
    if os.environ.get("WF_DATA_DIR"):
        kwargs["data_dir"] = Path(os.environ["WF_DATA_DIR"])
    if os.environ.get("WF_SQL_DIR"):
        kwargs["sql_dir"] = Path(os.environ["WF_SQL_DIR"])
    return Config(**kwargs)
