import sqlite3
from contextlib import contextmanager
from typing import Iterable, Iterator

from .config import DEFAULT_DB_PATH

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS markets (
        condition_id TEXT PRIMARY KEY,
        question TEXT,
        slug TEXT,
        category TEXT,
        created_ts INTEGER,
        end_ts INTEGER,
        resolved_outcome INTEGER,
        raw_json TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS trades (
        trade_id TEXT PRIMARY KEY,
        wallet TEXT NOT NULL,
        condition_id TEXT NOT NULL,
        outcome_index INTEGER NOT NULL,
        side TEXT NOT NULL,
        size REAL NOT NULL,
        price REAL NOT NULL,
        ts INTEGER NOT NULL,
        tx_hash TEXT,
        raw_json TEXT
    )
    """,
    "CREATE INDEX IF NOT EXISTS idx_trades_wallet_ts ON trades (wallet, ts)",
    "CREATE INDEX IF NOT EXISTS idx_trades_condition_ts ON trades (condition_id, ts)",
    """
    CREATE TABLE IF NOT EXISTS wallet_cursor (
        wallet TEXT PRIMARY KEY,
        last_ts INTEGER NOT NULL,
        last_updated INTEGER NOT NULL
    )
    """,
]


@contextmanager
def connect(path: str = DEFAULT_DB_PATH) -> Iterator[sqlite3.Connection]:
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.execute("PRAGMA synchronous=NORMAL")
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db(path: str = DEFAULT_DB_PATH) -> None:
    with connect(path) as conn:
        for stmt in SCHEMA:
            conn.execute(stmt)


def upsert_market(conn: sqlite3.Connection, market: dict) -> None:
    conn.execute(
        """
        INSERT INTO markets (condition_id, question, slug, category, created_ts, end_ts, resolved_outcome, raw_json)
        VALUES (:condition_id, :question, :slug, :category, :created_ts, :end_ts, :resolved_outcome, :raw_json)
        ON CONFLICT(condition_id) DO UPDATE SET
            question=excluded.question,
            slug=excluded.slug,
            category=excluded.category,
            end_ts=excluded.end_ts,
            resolved_outcome=excluded.resolved_outcome,
            raw_json=excluded.raw_json
        """,
        market,
    )


def insert_trades(conn: sqlite3.Connection, trades: Iterable[dict]) -> int:
    rows = list(trades)
    if not rows:
        return 0
    conn.executemany(
        """
        INSERT OR IGNORE INTO trades
        (trade_id, wallet, condition_id, outcome_index, side, size, price, ts, tx_hash, raw_json)
        VALUES
        (:trade_id, :wallet, :condition_id, :outcome_index, :side, :size, :price, :ts, :tx_hash, :raw_json)
        """,
        rows,
    )
    return conn.total_changes


def set_cursor(conn: sqlite3.Connection, wallet: str, last_ts: int, updated_ts: int) -> None:
    conn.execute(
        """
        INSERT INTO wallet_cursor (wallet, last_ts, last_updated)
        VALUES (?, ?, ?)
        ON CONFLICT(wallet) DO UPDATE SET
            last_ts = MAX(wallet_cursor.last_ts, excluded.last_ts),
            last_updated = excluded.last_updated
        """,
        (wallet, last_ts, updated_ts),
    )


def get_cursor(conn: sqlite3.Connection, wallet: str) -> int | None:
    row = conn.execute(
        "SELECT last_ts FROM wallet_cursor WHERE wallet = ?", (wallet,)
    ).fetchone()
    return row[0] if row else None
