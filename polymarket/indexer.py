import json
import logging
import time
from typing import Iterator

from .client import HttpClient
from .config import DEFAULT_DB_PATH, ENDPOINTS
from .storage import connect, get_cursor, init_db, insert_trades, set_cursor, upsert_market

log = logging.getLogger(__name__)

# The data-api `/trades` endpoint returns one row per fill. Fields used below
# (user, market / conditionId, outcomeIndex, side, size, price, timestamp,
# transactionHash) match Polymarket's public schema as of early 2026. If the
# schema drifts, adjust `_normalize_trade` — the rest of the pipeline is
# agnostic to the wire format.
TRADES_PATH = "/trades"
MARKETS_PATH = "/markets"
PAGE_LIMIT = 500


def _normalize_trade(raw: dict) -> dict | None:
    trade_id = raw.get("id") or raw.get("transactionHash") or raw.get("tradeId")
    wallet = (raw.get("user") or raw.get("proxyWallet") or "").lower()
    condition_id = raw.get("conditionId") or raw.get("market")
    if not (trade_id and wallet and condition_id):
        return None
    try:
        size = float(raw.get("size", raw.get("shares", 0)) or 0)
        price = float(raw.get("price", 0) or 0)
        ts = int(raw.get("timestamp") or raw.get("ts") or 0)
    except (TypeError, ValueError):
        return None
    if size <= 0 or price <= 0 or ts <= 0:
        return None
    side = (raw.get("side") or "").upper()
    if side not in {"BUY", "SELL"}:
        return None
    return {
        "trade_id": str(trade_id),
        "wallet": wallet,
        "condition_id": condition_id,
        "outcome_index": int(raw.get("outcomeIndex", raw.get("outcome", 0)) or 0),
        "side": side,
        "size": size,
        "price": price,
        "ts": ts,
        "tx_hash": raw.get("transactionHash"),
        "raw_json": json.dumps(raw, separators=(",", ":")),
    }


def fetch_wallet_trades(client: HttpClient, wallet: str, since_ts: int = 0) -> Iterator[dict]:
    wallet = wallet.lower()
    offset = 0
    while True:
        params = {
            "user": wallet,
            "limit": PAGE_LIMIT,
            "offset": offset,
        }
        payload = client.get_json(f"{ENDPOINTS.data}{TRADES_PATH}", params=params)
        batch = payload if isinstance(payload, list) else payload.get("data", [])
        if not batch:
            return
        stop = False
        for raw in batch:
            norm = _normalize_trade(raw)
            if norm is None:
                continue
            if norm["ts"] <= since_ts:
                stop = True
                continue
            yield norm
        if stop or len(batch) < PAGE_LIMIT:
            return
        offset += len(batch)


def index_wallet(wallet: str, db_path: str = DEFAULT_DB_PATH, client: HttpClient | None = None) -> int:
    client = client or HttpClient()
    init_db(db_path)
    inserted = 0
    max_ts = 0
    with connect(db_path) as conn:
        cursor_ts = get_cursor(conn, wallet.lower()) or 0
        buf: list[dict] = []
        for trade in fetch_wallet_trades(client, wallet, since_ts=cursor_ts):
            buf.append(trade)
            max_ts = max(max_ts, trade["ts"])
            if len(buf) >= 500:
                inserted += insert_trades(conn, buf)
                buf.clear()
        if buf:
            inserted += insert_trades(conn, buf)
        if max_ts:
            set_cursor(conn, wallet.lower(), max_ts, int(time.time()))
    log.info("indexed wallet %s: %d new trades", wallet, inserted)
    return inserted


def fetch_markets(client: HttpClient, limit: int = 1000, offset: int = 0) -> list[dict]:
    params = {"limit": limit, "offset": offset, "closed": "true"}
    payload = client.get_json(f"{ENDPOINTS.gamma}{MARKETS_PATH}", params=params)
    return payload if isinstance(payload, list) else payload.get("data", [])


def _normalize_market(raw: dict) -> dict | None:
    condition_id = raw.get("conditionId")
    if not condition_id:
        return None
    resolved = raw.get("resolvedOutcome")
    return {
        "condition_id": condition_id,
        "question": raw.get("question"),
        "slug": raw.get("slug"),
        "category": raw.get("category"),
        "created_ts": _parse_ts(raw.get("createdAt")),
        "end_ts": _parse_ts(raw.get("endDate") or raw.get("endTime")),
        "resolved_outcome": int(resolved) if isinstance(resolved, int) else None,
        "raw_json": json.dumps(raw, separators=(",", ":")),
    }


def _parse_ts(value) -> int | None:
    if value is None:
        return None
    if isinstance(value, (int, float)):
        return int(value)
    try:
        from datetime import datetime

        return int(datetime.fromisoformat(str(value).replace("Z", "+00:00")).timestamp())
    except (TypeError, ValueError):
        return None


def index_markets(db_path: str = DEFAULT_DB_PATH, max_pages: int = 20, client: HttpClient | None = None) -> int:
    client = client or HttpClient()
    init_db(db_path)
    total = 0
    with connect(db_path) as conn:
        for page in range(max_pages):
            raw_batch = fetch_markets(client, limit=500, offset=page * 500)
            if not raw_batch:
                break
            for raw in raw_batch:
                norm = _normalize_market(raw)
                if norm is None:
                    continue
                upsert_market(conn, norm)
                total += 1
            if len(raw_batch) < 500:
                break
    log.info("indexed %d markets", total)
    return total
