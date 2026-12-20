"""Typed view of the environment, validated once at startup.

Modules keep reading `os.getenv` at call time on purpose — it is what makes
them monkeypatchable in tests, and a knob like `BRD_MAX_USD_PER_DAY` must be
re-readable without a restart. What was missing was a single place that says
what exists, what it defaults to, and whether the process is actually able to
do what the operator thinks it can.

`describe()` answers that: run it at startup and the log line tells you which
backends are live and which credentials are half-configured — instead of
discovering a missing `BRD_CUSTOMER` in the middle of a scrape.
"""
from __future__ import annotations

import os
from pathlib import Path
from typing import Optional

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from . import paths


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore",
        case_sensitive=False,
    )

    # --- BrightData Web Unlocker -------------------------------------
    brd_token: Optional[str] = None
    brd_zone: str = "lbcscraper"

    # --- BrightData rotating proxy -----------------------------------
    brd_customer: Optional[str] = None
    brd_proxy_host: str = "brd.superproxy.io"
    brd_proxy_port: int = 44445
    brd_proxy_country: str = "fr"
    brd_residential_zone: Optional[str] = None
    brd_residential_password: Optional[str] = None
    brd_datacenter_zone: Optional[str] = None
    brd_datacenter_password: Optional[str] = None
    brd_proxy_ca_bundle: Optional[Path] = None
    brd_proxy_insecure: bool = False

    # --- spend guard --------------------------------------------------
    brd_max_usd_per_day: Optional[float] = None
    brd_unlocker_usd_per_req: float = 0.0015
    brd_proxy_usd_per_gb: float = 8.40

    # --- storage ------------------------------------------------------
    arpent_cache_db: Path = Field(default_factory=lambda: paths.data_home() / "listings.db")
    dvf_db_path: Path = Field(default_factory=lambda: paths.dvf_home() / "dvf.duckdb")

    # --- caching ------------------------------------------------------
    cache_ttl_seconds: int = 600
    cache_disk_ttl_seconds: int = 3600

    # --- browser ------------------------------------------------------
    display: Optional[str] = None
    headless: bool = False

    # --- open data ----------------------------------------------------
    dpe_dataset_id: Optional[str] = None
    overpass_url: str = "https://overpass-api.de/api/interpreter"

    @field_validator("arpent_cache_db", "dvf_db_path", mode="before")
    @classmethod
    def expand_home(cls, value: str | Path) -> Path:
        return Path(value).expanduser()

    @property
    def unlocker_ready(self) -> bool:
        return bool(self.brd_token)

    @property
    def residential_ready(self) -> bool:
        return bool(self.brd_customer and self.brd_residential_zone
                    and self.brd_residential_password)

    @property
    def browser_ready(self) -> bool:
        return self.headless or bool(self.display)

    def problems(self) -> list[str]:
        """Half-configured things — set, but not usable as set."""
        out: list[str] = []
        if self.brd_proxy_insecure:
            out.append("BRD_PROXY_INSECURE disables HTTPS certificate verification")
        if self.brd_proxy_ca_bundle and not self.brd_proxy_ca_bundle.is_file():
            out.append(f"BRD_PROXY_CA_BUNDLE does not exist: {self.brd_proxy_ca_bundle}")
        if self.brd_customer and not self.residential_ready:
            out.append(
                "BRD_CUSTOMER is set but the residential zone is not "
                "(needs BRD_RESIDENTIAL_ZONE + BRD_RESIDENTIAL_PASSWORD)"
            )
        if self.brd_residential_zone and not self.brd_customer:
            out.append("BRD_RESIDENTIAL_ZONE is set but BRD_CUSTOMER is missing")
        if not self.dvf_db_path.exists():
            out.append(
                f"no local DVF database at {self.dvf_db_path} — neighbourhood "
                f"pricing falls back to commune medians "
                f"(the worker builds it, or run arpent-init)"
            )
        if not (self.unlocker_ready or self.residential_ready or self.browser_ready):
            out.append("no usable scrape backend: set BRD_TOKEN, a proxy zone, or DISPLAY")
        return out

    def describe(self) -> str:
        backends = [
            name for name, ok in (
                ("unlocker", self.unlocker_ready),
                ("proxy", self.residential_ready),
                ("browser", self.browser_ready),
            ) if ok
        ]
        cap = (f"${self.brd_max_usd_per_day:.2f}/day"
               if self.brd_max_usd_per_day else "no cap")
        return (
            f"backends={backends or ['none']} spend_cap={cap} "
            f"cache={self.arpent_cache_db} dvf={'yes' if self.dvf_db_path.exists() else 'no'}"
        )


def load() -> Settings:
    """Read the environment. Never raises: a missing optional credential is a
    degraded mode, not a crash, and the MCP server must still start so its
    open-data tools stay available."""
    # `.env` is already loaded into os.environ by server._load_dotenv before
    # this module is imported; BaseSettings re-reads the file as a fallback.
    # Credentials typed on the site fill what the environment leaves unset
    # (the environment wins, as in `brd_secrets.get`).
    from . import brd_secrets

    site = {k.lower(): v for k, v in brd_secrets.stored()[0].items() if not os.getenv(k)}
    # Without pydantic's mypy plugin, mypy reads the fields' declared types as
    # the __init__ signature: it knows neither BaseSettings' `_env_file`
    # keyword nor that pydantic coerces the stored strings ("12.5", "true").
    env_file = os.getenv("ARPENT_ENV_FILE", ".env")
    return Settings(_env_file=env_file, **site)  # type: ignore[call-arg, arg-type]
