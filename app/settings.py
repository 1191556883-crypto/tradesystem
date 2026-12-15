"""Process settings. Rule thresholds live in ``RuleParams``, not here."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]


def _optional_bool(value: str | None) -> bool | None:
    if value is None or value.strip() == "":
        return None
    return value.strip().lower() in {"1", "true", "yes", "on"}


@dataclass(frozen=True)
class Settings:
    data_source: str = "sample"
    host: str = "0.0.0.0"
    port: int = 8741
    state_path: Path = REPO_ROOT / "data" / "state.json"
    cache_dir: Path = REPO_ROOT / "data" / "cache"
    scan_on_startup: bool | None = None
    max_symbols: int = 80
    history_calendar_days: int = 360
    akshare_adjust: str = "qfq"
    akshare_pause_seconds: float = 0.2
    akshare_retries: int = 2
    akshare_rate_limit_cooldown_seconds: float = 300.0
    akshare_spot_max_pages: int = 4
    # Write login. Empty means writes fail closed. Kept out of repr so a log of Settings is not the secret.
    auth_username: str = field(default="", repr=False)
    auth_password: str = field(default="", repr=False)

    @classmethod
    def from_env(cls) -> Settings:
        source = os.environ.get("DATA_SOURCE", "sample").strip().lower()
        if source not in {"sample", "akshare"}:
            raise ValueError("DATA_SOURCE must be sample or akshare")
        adjust = os.environ.get("AKSHARE_ADJUST", "qfq").strip().lower()
        if adjust not in {"", "qfq", "hfq"}:
            raise ValueError("AKSHARE_ADJUST must be qfq, hfq, or empty")
        spot_pages = int(os.environ.get("AKSHARE_SPOT_MAX_PAGES", "4"))
        if spot_pages < 1:
            raise ValueError("AKSHARE_SPOT_MAX_PAGES must be at least 1")
        cooldown = float(os.environ.get("AKSHARE_RATE_LIMIT_COOLDOWN_SECONDS", "300"))
        if cooldown < 0:
            raise ValueError("AKSHARE_RATE_LIMIT_COOLDOWN_SECONDS must be zero or greater")
        return cls(
            data_source=source,
            host=os.environ.get("HOST", "0.0.0.0"),
            port=int(os.environ.get("PORT", "8741")),
            state_path=Path(os.environ.get("STATE_PATH", str(REPO_ROOT / "data" / "state.json"))),
            cache_dir=Path(os.environ.get("CACHE_DIR", str(REPO_ROOT / "data" / "cache"))),
            scan_on_startup=_optional_bool(os.environ.get("SCAN_ON_STARTUP")),
            max_symbols=int(os.environ.get("MAX_SYMBOLS", "80")),
            history_calendar_days=int(os.environ.get("HISTORY_CALENDAR_DAYS", "360")),
            akshare_adjust=adjust,
            akshare_pause_seconds=float(os.environ.get("AKSHARE_PAUSE_SECONDS", "0.2")),
            akshare_retries=int(os.environ.get("AKSHARE_RETRIES", "2")),
            akshare_rate_limit_cooldown_seconds=cooldown,
            akshare_spot_max_pages=spot_pages,
            auth_username=os.environ.get("AUTH_USERNAME", "").strip(),
            auth_password=os.environ.get("AUTH_PASSWORD", "").strip(),
        )

    @property
    def auth_configured(self) -> bool:
        """True only when both login values are non-empty. Writes fail closed otherwise."""
        return bool(self.auth_username) and bool(self.auth_password)

    @property
    def startup_scan(self) -> bool:
        if self.scan_on_startup is not None:
            return self.scan_on_startup
        return self.data_source == "sample"
