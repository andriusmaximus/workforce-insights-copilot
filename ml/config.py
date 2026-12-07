from __future__ import annotations

from functools import lru_cache
from pathlib import Path

import yaml

ASSUMPTIONS_PATH = Path(__file__).with_name("assumptions.yaml")
MODEL_VERSION = "ml-v1"


@lru_cache(maxsize=1)
def assumptions() -> dict:
    return yaml.safe_load(ASSUMPTIONS_PATH.read_text())
