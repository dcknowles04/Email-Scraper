"""Polite HTTP fetching: disk cache, robots.txt, per-host pacing, request log, kill switch.

Every network request is written to run_log.csv. Every successful response is cached
on disk, so re-running the pipeline never fetches the same URL twice.
"""
from __future__ import annotations

import csv
import gzip
import hashlib
import json
import os
import random
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

import requests

from .config import USER_AGENT, Settings

CHALLENGE_MARKERS = (
    "cf-chl-", "challenge-platform", "just a moment...", "attention required! | cloudflare",
    "px-captcha", "g-recaptcha", "h-captcha", "hcaptcha.com", "are you a robot",
    "verify you are human", "unusual traffic", "suspicious activity", "access denied</title>",
    "request unsuccessful. incapsula", "_incapsula_resource",
)


class KillSwitch(RuntimeError):
    """Raised when the whole run must stop (too many consecutive errors)."""


class ChallengeError(RuntimeError):
    """Raised when a host serves a bot check / CAPTCHA / rate-limit page. Never bypassed."""

    def __init__(self, host: str, url: str, reason: str):
        super().__init__(f"{host}: {reason} ({url})")
        self.host, self.url, self.reason = host, url, reason


@dataclass
class FetchResult:
    url: str
    final_url: str = ""
    status: int = 0
    text: str = ""
    error: str = ""
    from_cache: bool = False
    history: list = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return 200 <= self.status < 300 and not self.error


def host_of(url: str) -> str:
    return (urlsplit(url).hostname or "").lower()


def looks_like_challenge(status: int, text: str) -> str:
    low = (text or "")[:20000].lower()
    for m in CHALLENGE_MARKERS:
        if m in low:
            return f"bot check page ({m})"
    if status == 429:
        return "HTTP 429 rate limited"
    return ""


class RunLog:
    FIELDS = ["time", "row_id", "stage", "url", "status", "cached", "result"]

    def __init__(self, path: Path):
        self.path = path
        self.lock = threading.Lock()
        new = not path.exists()
        path.parent.mkdir(parents=True, exist_ok=True)
        self.fh = open(path, "a", newline="", encoding="utf-8")
        self.w = csv.writer(self.fh)
        if new:
            self.w.writerow(self.FIELDS)
            self.fh.flush()

    def write(self, row_id, stage, url, status, cached, result):
        with self.lock:
            self.w.writerow([datetime.now(timezone.utc).isoformat(timespec="seconds"),
                             row_id, stage, url, status, int(bool(cached)), result])
            self.fh.flush()

    def close(self):
        self.fh.close()


class Fetcher:
    def __init__(self, settings: Settings, log: RunLog, offline: bool = False):
        self.s = settings
        self.log = log
        self.offline = offline  # cache only: never touch the network
        self.session = requests.Session()
        self.session.headers.update({
            "User-Agent": USER_AGENT,
            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
            "Accept-Language": "en-US,en;q=0.9",
        })
        self._host_locks: dict[str, threading.Lock] = {}
        self._host_last: dict[str, float] = {}
        self._meta_lock = threading.Lock()
        self._net_lock = threading.Lock()
        self._robots: dict[str, RobotFileParser | None] = {}
        self.consecutive_errors = 0
        self.host_errors: dict[str, int] = {}
        self.blocked_hosts: dict[str, str] = {}  # host -> reason (challenge or repeated errors)
        self.network_requests = 0

    # ---------- cache ----------
    def _cache_path(self, url: str) -> Path:
        h = hashlib.sha1(url.encode("utf-8")).hexdigest()
        return self.s.cache_dir / h[:2] / f"{h}.json.gz"

    def cached(self, url: str) -> FetchResult | None:
        p = self._cache_path(url)
        if not p.exists():
            return None
        try:
            with gzip.open(p, "rt", encoding="utf-8") as fh:
                d = json.load(fh)
        except Exception:
            return None
        return FetchResult(url=url, final_url=d.get("final_url", url), status=d.get("status", 0),
                           text=d.get("text", ""), error=d.get("error", ""), from_cache=True,
                           history=d.get("history", []))

    def _store(self, r: FetchResult) -> None:
        p = self._cache_path(r.url)
        p.parent.mkdir(parents=True, exist_ok=True)
        # Unique temp name per writer: two threads may cache the same URL at the same moment.
        tmp = p.with_name(f"{p.name}.{os.getpid()}.{threading.get_ident()}.{uuid.uuid4().hex[:8]}.tmp")
        with gzip.open(tmp, "wt", encoding="utf-8") as fh:
            json.dump({"url": r.url, "final_url": r.final_url, "status": r.status, "text": r.text,
                       "error": r.error, "history": r.history,
                       "fetched_at": datetime.now(timezone.utc).isoformat()}, fh)
        tmp.replace(p)

    # ---------- pacing ----------
    def _lock_for(self, host: str) -> threading.Lock:
        with self._meta_lock:
            if host not in self._host_locks:
                self._host_locks[host] = threading.Lock()
            return self._host_locks[host]

    def _delay_for(self, host: str) -> float:
        for h, d in self.s.host_delays.items():
            if host == h or host.endswith("." + h):
                return d
        return self.s.default_delay

    def _wait_turn(self, host: str) -> None:
        delay = self._delay_for(host)
        last = self._host_last.get(host, 0.0)
        wait = last + delay * random.uniform(1.0, 1.3) - time.monotonic()
        if wait > 0:
            time.sleep(wait)

    # ---------- robots ----------
    def allowed(self, url: str) -> bool:
        if not self.s.respect_robots:
            return True
        parts = urlsplit(url)
        base = f"{parts.scheme}://{parts.netloc}"
        with self._lock_for("robots:" + base):  # one robots.txt fetch per site, even with many threads
            self._load_robots(base)
        rp = self._robots.get(base)
        return True if rp is None else rp.can_fetch(USER_AGENT, url)

    def _load_robots(self, base: str) -> None:
        with self._meta_lock:
            known = base in self._robots
        if not known:
            rp: RobotFileParser | None = RobotFileParser()
            robots_url = base + "/robots.txt"
            cached = self.cached(robots_url)
            text, status = (cached.text, cached.status) if cached else (None, None)
            if cached is None and not self.offline:
                try:
                    resp = self.session.get(robots_url, timeout=self.s.timeout)
                    text, status = resp.text, resp.status_code
                    self._store(FetchResult(url=robots_url, final_url=resp.url, status=status,
                                            text=text if status == 200 else ""))
                    self.log.write("", "robots", robots_url, status, False, "robots")
                except requests.RequestException as e:
                    text, status = None, 0
                    self.log.write("", "robots", robots_url, 0, False, f"error: {e.__class__.__name__}")
            if status == 200 and text is not None:
                rp.parse(text.splitlines())
            else:
                rp = None  # no robots.txt (or unreachable) -> allowed
            with self._meta_lock:
                self._robots[base] = rp

    # ---------- connection drops ----------
    NET_CHECK_URLS = ("https://www.apple.com/library/test/success.html", "https://www.google.com/generate_204")

    def internet_up(self) -> bool:
        for u in self.NET_CHECK_URLS:
            try:
                self.session.head(u, timeout=8)
                return True
            except requests.RequestException:
                continue
        return False

    def wait_for_internet(self) -> bool:
        """If the whole connection is down, pause (up to max_offline_wait) instead of failing every request.
        Returns True if the connection was down and came back (worth retrying), False otherwise."""
        if self.offline:
            return False
        with self._net_lock:
            if self.internet_up():
                return self._was_down_recently()
            print(f"[{time.strftime('%H:%M:%S')}] Internet connection looks down; pausing until it is back "
                  f"(up to {int(self.s.max_offline_wait / 60)} minutes)...", flush=True)
            self.log.write("", "network", "", 0, False, "connection down: waiting")
            waited = 0.0
            while waited < self.s.max_offline_wait:
                time.sleep(30)
                waited += 30
                if self.internet_up():
                    print(f"[{time.strftime('%H:%M:%S')}] Connection is back after {int(waited / 60)} min; continuing.",
                          flush=True)
                    self.log.write("", "network", "", 0, False, f"connection back after {int(waited)}s")
                    self._last_recovery = time.monotonic()
                    return True
            raise KillSwitch(f"no internet connection for {int(waited / 60)} minutes; progress is saved, "
                             f"run the same command again when you are back online")

    def _was_down_recently(self) -> bool:
        # Another thread just waited out the outage: this request should be retried too.
        return time.monotonic() - getattr(self, "_last_recovery", -1e9) < 120

    # ---------- fetch ----------
    def get(self, url: str, row_id: str = "", stage: str = "", allow_redirects: bool = True,
            raise_on_challenge: bool = True) -> FetchResult:
        url = url.strip()
        hit = self.cached(url)
        if hit is not None:
            self.log.write(row_id, stage, url, hit.status, True, "cache")
            return hit
        if self.offline:
            return FetchResult(url=url, error="offline: not in cache")
        host = host_of(url)
        if host in self.blocked_hosts:
            return FetchResult(url=url, error=f"host skipped: {self.blocked_hosts[host]}")
        if not self.allowed(url):
            self.log.write(row_id, stage, url, 0, False, "disallowed by robots.txt")
            return FetchResult(url=url, error="robots.txt disallows")

        lock = self._lock_for(host)
        with lock:
            self._wait_turn(host)
            try:
                resp = self.session.get(url, timeout=self.s.timeout, allow_redirects=allow_redirects)
                self.network_requests += 1
                r = FetchResult(url=url, final_url=resp.url, status=resp.status_code,
                                history=[h.url for h in resp.history])
                ctype = resp.headers.get("Content-Type", "")
                if "html" in ctype or "json" in ctype or "text" in ctype or not ctype:
                    r.text = resp.text
                if not allow_redirects and resp.is_redirect:
                    r.final_url = requests.compat.urljoin(url, resp.headers.get("Location", ""))
            except requests.RequestException as e:
                r = FetchResult(url=url, error=f"{e.__class__.__name__}")
                if isinstance(e, (requests.ConnectionError, requests.Timeout)) and self.wait_for_internet():
                    # The connection dropped (Wi-Fi / power) and is back: try this page once more.
                    try:
                        resp = self.session.get(url, timeout=self.s.timeout, allow_redirects=allow_redirects)
                        self.network_requests += 1
                        r = FetchResult(url=url, final_url=resp.url, status=resp.status_code,
                                        history=[h.url for h in resp.history], text=resp.text)
                    except requests.RequestException as e2:
                        r = FetchResult(url=url, error=f"{e2.__class__.__name__}")
            finally:
                self._host_last[host] = time.monotonic()

        challenge = looks_like_challenge(r.status, r.text) if not r.error else ""
        if challenge:
            self.blocked_hosts[host] = challenge
            self.log.write(row_id, stage, url, r.status, False, f"STOP challenge: {challenge}")
            if raise_on_challenge:
                raise ChallengeError(host, url, challenge)
            r.error = f"challenge: {challenge}"
            return r

        failed = bool(r.error) or r.status >= 500
        with self._meta_lock:
            if failed:
                self.consecutive_errors += 1
                self.host_errors[host] = self.host_errors.get(host, 0) + 1
                if self.host_errors[host] >= self.s.max_host_errors:
                    self.blocked_hosts[host] = f"{self.host_errors[host]} consecutive errors"
            else:
                self.consecutive_errors = 0
                self.host_errors[host] = 0
        self.log.write(row_id, stage, url, r.status, False, r.error or "ok")
        if not r.error and r.status < 500:
            self._store(r)  # 404s are cached too, so missing pages are not re-requested
        if self.consecutive_errors >= self.s.max_consecutive_errors:
            raise KillSwitch(f"{self.consecutive_errors} consecutive request errors; last: {url} {r.error or r.status}")
        return r
