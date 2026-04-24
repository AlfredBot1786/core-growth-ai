from dataclasses import dataclass


@dataclass(frozen=True)
class Endpoints:
    clob: str = "https://clob.polymarket.com"
    gamma: str = "https://gamma-api.polymarket.com"
    data: str = "https://data-api.polymarket.com"


@dataclass(frozen=True)
class RateLimit:
    requests_per_second: float = 5.0
    max_retries: int = 5
    backoff_base_seconds: float = 1.0


ENDPOINTS = Endpoints()
RATE_LIMIT = RateLimit()

DEFAULT_DB_PATH = "polymarket.db"
