from collections import defaultdict, deque
from dataclasses import dataclass, field
from statistics import median
from typing import Iterable

from .config import DEFAULT_DB_PATH
from .storage import connect

# Beta(5, 5) prior on win rate — equivalent to 10 pseudo-trades at 50%.
# Shrinks sparse-history wallets toward the population mean so we don't
# crown a wallet with 3 wins and 0 losses as a genius.
PRIOR_WINS = 5.0
PRIOR_LOSSES = 5.0


@dataclass
class Lot:
    size: float
    price: float
    ts: int


@dataclass
class ClosedPosition:
    wallet: str
    condition_id: str
    outcome_index: int
    open_ts: int
    close_ts: int
    size: float
    entry_price: float
    exit_price: float

    @property
    def pnl(self) -> float:
        return (self.exit_price - self.entry_price) * self.size

    @property
    def hold_seconds(self) -> int:
        return self.close_ts - self.open_ts


@dataclass
class WalletMetrics:
    wallet: str
    trade_count: int = 0
    closed_positions: int = 0
    wins: int = 0
    realized_pnl: float = 0.0
    gross_notional: float = 0.0
    hold_seconds: list[int] = field(default_factory=list)
    markets: set[str] = field(default_factory=set)
    first_ts: int = 0
    last_ts: int = 0

    @property
    def raw_win_rate(self) -> float:
        return self.wins / self.closed_positions if self.closed_positions else 0.0

    @property
    def shrunk_win_rate(self) -> float:
        return (self.wins + PRIOR_WINS) / (self.closed_positions + PRIOR_WINS + PRIOR_LOSSES)

    @property
    def median_hold_seconds(self) -> int:
        return int(median(self.hold_seconds)) if self.hold_seconds else 0

    @property
    def market_count(self) -> int:
        return len(self.markets)

    def as_row(self) -> dict:
        return {
            "wallet": self.wallet,
            "trade_count": self.trade_count,
            "closed_positions": self.closed_positions,
            "wins": self.wins,
            "realized_pnl": round(self.realized_pnl, 4),
            "gross_notional": round(self.gross_notional, 4),
            "raw_win_rate": round(self.raw_win_rate, 4),
            "shrunk_win_rate": round(self.shrunk_win_rate, 4),
            "median_hold_seconds": self.median_hold_seconds,
            "market_count": self.market_count,
            "first_ts": self.first_ts,
            "last_ts": self.last_ts,
        }


def _fifo_match(trades: list[dict]) -> list[ClosedPosition]:
    trades_sorted = sorted(trades, key=lambda t: t["ts"])
    books: dict[tuple[str, int], deque[Lot]] = defaultdict(deque)
    closed: list[ClosedPosition] = []
    for t in trades_sorted:
        key = (t["condition_id"], t["outcome_index"])
        book = books[key]
        if t["side"] == "BUY":
            book.append(Lot(size=t["size"], price=t["price"], ts=t["ts"]))
            continue
        remaining = t["size"]
        while remaining > 1e-9 and book:
            lot = book[0]
            take = min(lot.size, remaining)
            closed.append(
                ClosedPosition(
                    wallet=t["wallet"],
                    condition_id=t["condition_id"],
                    outcome_index=t["outcome_index"],
                    open_ts=lot.ts,
                    close_ts=t["ts"],
                    size=take,
                    entry_price=lot.price,
                    exit_price=t["price"],
                )
            )
            lot.size -= take
            remaining -= take
            if lot.size <= 1e-9:
                book.popleft()
    return closed


def compute_wallet_metrics(
    db_path: str = DEFAULT_DB_PATH,
    start_ts: int | None = None,
    end_ts: int | None = None,
    min_trades: int = 20,
) -> list[WalletMetrics]:
    clauses = []
    params: list = []
    if start_ts is not None:
        clauses.append("ts >= ?")
        params.append(start_ts)
    if end_ts is not None:
        clauses.append("ts <= ?")
        params.append(end_ts)
    where = f"WHERE {' AND '.join(clauses)}" if clauses else ""
    query = f"""
        SELECT wallet, condition_id, outcome_index, side, size, price, ts
        FROM trades
        {where}
        ORDER BY wallet, ts
    """
    per_wallet: dict[str, list[dict]] = defaultdict(list)
    with connect(db_path) as conn:
        for row in conn.execute(query, params):
            per_wallet[row["wallet"]].append(dict(row))

    results: list[WalletMetrics] = []
    for wallet, trades in per_wallet.items():
        if len(trades) < min_trades:
            continue
        m = WalletMetrics(wallet=wallet)
        m.trade_count = len(trades)
        m.first_ts = min(t["ts"] for t in trades)
        m.last_ts = max(t["ts"] for t in trades)
        m.gross_notional = sum(t["size"] * t["price"] for t in trades)
        m.markets = {t["condition_id"] for t in trades}
        for position in _fifo_match(trades):
            m.closed_positions += 1
            m.realized_pnl += position.pnl
            m.hold_seconds.append(position.hold_seconds)
            if position.pnl > 0:
                m.wins += 1
        results.append(m)
    return results


def rank_wallets(
    metrics: Iterable[WalletMetrics],
    *,
    min_closed: int = 20,
    min_markets: int = 5,
) -> list[WalletMetrics]:
    eligible = [
        m for m in metrics
        if m.closed_positions >= min_closed and m.market_count >= min_markets
    ]
    eligible.sort(
        key=lambda m: (m.shrunk_win_rate, m.realized_pnl),
        reverse=True,
    )
    return eligible
