import logging
import threading
import time
from typing import Any

import requests

from .config import RATE_LIMIT

log = logging.getLogger(__name__)


class RateLimiter:
    def __init__(self, rps: float) -> None:
        self._min_interval = 1.0 / rps
        self._lock = threading.Lock()
        self._last = 0.0

    def wait(self) -> None:
        with self._lock:
            now = time.monotonic()
            delta = now - self._last
            if delta < self._min_interval:
                time.sleep(self._min_interval - delta)
            self._last = time.monotonic()


class HttpClient:
    def __init__(self, rps: float | None = None, max_retries: int | None = None) -> None:
        self._session = requests.Session()
        self._limiter = RateLimiter(rps or RATE_LIMIT.requests_per_second)
        self._max_retries = max_retries or RATE_LIMIT.max_retries

    def get_json(self, url: str, params: dict[str, Any] | None = None) -> Any:
        attempt = 0
        while True:
            self._limiter.wait()
            try:
                resp = self._session.get(url, params=params, timeout=30)
            except requests.RequestException as exc:
                if attempt >= self._max_retries:
                    raise
                self._sleep_backoff(attempt, reason=f"network error: {exc}")
                attempt += 1
                continue

            if resp.status_code == 429 or resp.status_code >= 500:
                if attempt >= self._max_retries:
                    resp.raise_for_status()
                self._sleep_backoff(attempt, reason=f"status {resp.status_code}")
                attempt += 1
                continue

            resp.raise_for_status()
            return resp.json()

    def _sleep_backoff(self, attempt: int, reason: str) -> None:
        delay = RATE_LIMIT.backoff_base_seconds * (2 ** attempt)
        log.warning("retrying after %.1fs (%s)", delay, reason)
        time.sleep(delay)
