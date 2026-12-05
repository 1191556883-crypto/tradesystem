"""Persist rule parameters. Pool and alerts are recomputed, not hand-edited."""

from __future__ import annotations

import json
import logging
from pathlib import Path

from app.domain.models import RuleParams

logger = logging.getLogger(__name__)


def load_params(path: Path) -> RuleParams:
    if not path.exists():
        return RuleParams()
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        return RuleParams.model_validate(payload)
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("Ignoring unreadable parameter file %s: %s", path, exc)
        return RuleParams()


def save_params(path: Path, params: RuleParams) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(params.model_dump_json(indent=2), encoding="utf-8")
