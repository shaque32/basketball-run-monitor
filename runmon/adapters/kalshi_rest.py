"""Read-only Kalshi REST client (public market-data endpoints only).

There is deliberately no order, portfolio or account method in this module,
and `ALLOWED_PREFIXES` is enforced on every request so a caller cannot reach
a trading endpoint through it. Only GET is implemented.
"""
from __future__ import annotations

import json
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Iterator

DEFAULT_BASE = "https://external-api.kalshi.com/trade-api/v2"

# Public, unauthenticated, read-only resources. Anything else is refused.
ALLOWED_PREFIXES = (
    "/series",
    "/events",
    "/markets",
    "/milestones",
    "/live_data",
    "/structured_targets",
    "/historical/cutoff",
    "/historical/markets",
    "/historical/trades",
    "/exchange/status",
    "/exchange/schedule",
)
FORBIDDEN_FRAGMENTS = ("/portfolio", "/orders", "/order_groups", "/api_keys", "/account", "/communications", "/fcm")


class ReadOnlyViolation(RuntimeError):
    """Raised when code tries to reach a non market-data path."""


class RateLimiter:
    """Simple token bucket shared by all threads of one client."""

    def __init__(self, per_second: float, burst: float | None = None):
        self.rate = float(per_second)
        self.capacity = float(burst if burst is not None else max(1.0, per_second))
        self.tokens = self.capacity
        self.t = time.monotonic()
        self.lock = threading.Lock()

    def acquire(self) -> None:
        while True:
            with self.lock:
                now = time.monotonic()
                self.tokens = min(self.capacity, self.tokens + (now - self.t) * self.rate)
                self.t = now
                if self.tokens >= 1.0:
                    self.tokens -= 1.0
                    return
                wait = (1.0 - self.tokens) / self.rate
            time.sleep(wait)


class KalshiRest:
    def __init__(self, base: str = DEFAULT_BASE, per_second: float = 4.0, timeout: float = 20.0,
                 user_agent: str = "run-monitor-research/0.1 (read-only)"):
        self.base = base.rstrip("/")
        self.limiter = RateLimiter(per_second, burst=per_second)
        self.timeout = timeout
        self.user_agent = user_agent
        self.n_requests = 0
        self.n_429 = 0
        self.last_date_header: str | None = None  # HTTP Date of the latest successful response (clock-skew estimate)
        # Timing of the latest successful request, final attempt only (rate-limiter waits and retries excluded):
        # {send_mono_ns, recv_mono_ns, send_wall_ns, recv_wall_ns, date}. send is taken just before urlopen,
        # receipt after the body is fully read and parsed.
        self.last_timing: dict | None = None

    @staticmethod
    def check_path(path: str) -> None:
        if not path.startswith("/"):
            raise ReadOnlyViolation(f"path must start with '/': {path!r}")
        if any(f in path for f in FORBIDDEN_FRAGMENTS):
            raise ReadOnlyViolation(f"refused non market-data path: {path}")
        if not any(path == p or path.startswith(p + "/") or path.startswith(p + "?") for p in ALLOWED_PREFIXES):
            raise ReadOnlyViolation(f"path is not on the read-only allow list: {path}")

    def get(self, path: str, retries: int = 7, **params: Any) -> dict:
        """GET a public resource. Returns parsed JSON. Raises on persistent failure."""
        self.check_path(path)
        q = {k: v for k, v in params.items() if v is not None}
        url = self.base + path + ("?" + urllib.parse.urlencode(q) if q else "")
        last: Exception | None = None
        for attempt in range(retries):
            self.limiter.acquire()
            self.n_requests += 1
            try:
                req = urllib.request.Request(url, headers={"User-Agent": self.user_agent, "Accept": "application/json"}, method="GET")
                send_mono, send_wall = time.monotonic_ns(), time.time_ns()
                with urllib.request.urlopen(req, timeout=self.timeout) as r:
                    date = r.headers.get("Date")
                    body = json.load(r)
                    recv_mono, recv_wall = time.monotonic_ns(), time.time_ns()
                    self.last_date_header = date
                    self.last_timing = {"send_mono_ns": send_mono, "recv_mono_ns": recv_mono, "send_wall_ns": send_wall,
                                        "recv_wall_ns": recv_wall, "date": date}
                    return body
            except urllib.error.HTTPError as e:
                last = e
                if e.code == 429:
                    self.n_429 += 1
                    time.sleep(min(60.0, 1.0 * (2 ** attempt)))   # exponential backoff, as the API terms require
                    continue
                if e.code >= 500:
                    time.sleep(min(30.0, 1.0 + 2.0 * attempt))
                    continue
                raise
            except (urllib.error.URLError, TimeoutError, ConnectionError, json.JSONDecodeError) as e:
                last = e
                time.sleep(min(30.0, 1.0 + 2.0 * attempt))
        raise RuntimeError(f"GET {path} failed after {retries} attempts: {last}")

    def paginate(self, path: str, key: str, max_pages: int = 10_000, **params: Any) -> Iterator[dict]:
        cursor = None
        for _ in range(max_pages):
            d = self.get(path, cursor=cursor, **params)
            items = d.get(key) or []
            yield from items
            cursor = d.get("cursor")
            if not cursor or not items:
                return
