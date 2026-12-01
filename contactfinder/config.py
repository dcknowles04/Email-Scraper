"""Run settings. Override any of these from the command line where a flag exists."""
from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/131.0 Safari/537.36 TheCoachReportContactFinder/1.0 "
    "(+https://thecoachreport.net)"
)


@dataclass
class Settings:
    workdir: Path = Path("output")
    cache_dir: Path = Path("cache")
    # Polite pacing, in seconds between requests to the same host.
    default_delay: float = 1.0
    host_delays: dict = field(default_factory=lambda: {
        "opendorse.com": 2.0,
        "www.opendorse.com": 2.0,
        "app.opendorse.com": 2.0,
        "opndr.se": 2.0,
        "linktr.ee": 2.0,
        "beacons.ai": 2.0,
    })
    timeout: float = 20.0
    # Parallel hosts: requests to *different* hosts may overlap; one host is never hit concurrently.
    workers: int = 8
    chunk_size: int = 500
    # Kill switch: stop the run after this many consecutive failed requests (any host).
    max_consecutive_errors: int = 25
    # A single school site is skipped (not the whole run) after this many consecutive errors.
    max_host_errors: int = 5
    respect_robots: bool = True
    # When the whole internet connection drops (Wi-Fi / power), wait this long for it before stopping.
    max_offline_wait: float = 3 * 3600
    # Stage 4 (Instagram / X public pages).
    social_daily_cap: int = 300
    social_delay_range: tuple = (20.0, 60.0)
    # Stage 5 (LinkedIn).
    linkedin_daily_cap: int = 50
    linkedin_delay_range: tuple = (45.0, 120.0)

    def ensure_dirs(self) -> None:
        self.workdir.mkdir(parents=True, exist_ok=True)
        self.cache_dir.mkdir(parents=True, exist_ok=True)

    @property
    def state_db(self) -> Path:
        return self.workdir / "state.db"

    @property
    def run_log(self) -> Path:
        return self.workdir / "run_log.csv"


def env_flag(name: str, default: bool = False) -> bool:
    v = os.environ.get(name)
    if v is None:
        return default
    return v.strip().lower() in {"1", "true", "yes", "on"}
