"""Persist taken-buy notes next to the parameter file.

The notes are user records. They are not orders, and they are not recomputed
from the market the way pool spells are.
"""

from __future__ import annotations

import json
import logging
from pathlib import Path

from app.domain.models import TakenBuy

logger = logging.getLogger(__name__)


def taken_buys_path(state_path: Path) -> Path:
    return state_path.with_name("taken_buys.json")


def load_taken_buys(path: Path) -> list[TakenBuy]:
    if not path.exists():
        return []
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, list):
            raise ValueError("taken buy file must be a list")
        return [TakenBuy.model_validate(item) for item in payload]
    except (OSError, json.JSONDecodeError, ValueError) as exc:
        logger.warning("Ignoring unreadable taken-buy file %s: %s", path, exc)
        return []


def save_taken_buys(path: Path, positions: list[TakenBuy]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [item.model_dump(mode="json") for item in positions]
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
